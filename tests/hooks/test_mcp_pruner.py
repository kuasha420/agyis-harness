# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Wave 2.1 universal PostToolUse MCP pruner and REA sanitizer."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit

from harness.hooks.mcp_pruner import prune_mcp_payload
from harness.hooks.mcp_pruner_rea import (
    STATIC_LIMITATION_PREFIXES,
    neutralize_safety_triggers,
    resolve_prune_profile,
)


def _make_rea_envelope(operation: str, normalized_result, *, parameters=None, limitations=None, raw_result=None, **extra):
    env = {
        "evidence_id": "ev_" + "a1b2c3d4e5f6" * 5 + "abcd",
        "subject": {
            "name": "app_target.exe",
            "digest": {"sha256": "deadbeef1234567890" * 3 + "1234567890"},
            "local_path": "/home/user/.dirtyroom/binaries/app_target.exe",
            "format": "pe",
            "architecture": "x86_64",
        },
        "provider": {"id": "ghidra", "name": "ghidra", "version": "11.3"},
        "analysis_profile": {
            "provider": {"id": "ghidra", "name": "ghidra", "version": "11.3"},
            "parameters": {"target_kind": "executable", "padding": "x" * 600},
            "digest": "0" * 64,
        },
        "predicate_type": "native-query",
        "operation": operation,
        "parameters": parameters or {},
        "raw_result": raw_result,
        "normalized_result": normalized_result,
        "confidence": "observed",
        "authority": "shipped-artifact",
        "environment": None,
        "limitations": limitations if limitations is not None else [
            "Default-space addresses use lowercase 0x-prefixed hexadecimal strings.",
            "This session opens a caller-selected existing Ghidra project.",
            "Pseudocode is Ghidra decompiler output and may omit casts.",
        ],
        "relationship_coverage": None,
        "locations": [],
        "evidence_links": [],
    }
    env.update(extra)
    return env


def _mcp_payload(server: str, tool: str, *, cid: str = "conv-test-1", step: int = 7, ws: Path | None = None, artifact_dir: Path | None = None):
    p = {
        "conversationId": cid,
        "stepIdx": step,
        "toolCall": {
            "name": "call_mcp_tool",
            "args": {"ServerName": server, "ToolName": tool},
        },
    }
    if ws is not None:
        p["workspaceDir"] = str(ws)
    if artifact_dir is not None:
        p["artifactDirectoryPath"] = str(artifact_dir)
    return p


class TestMcpPrunerReaShapes(unittest.TestCase):
    """Verifies lossless-default structural compaction across all 10 REA tool shapes."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmp.name) / "state"
        self.ws_dir = Path(self.tmp.name) / "ws"
        self.state_dir.mkdir(parents=True)
        self.ws_dir.mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_procedure_pseudo_code_lossless_and_safety_neutralization(self) -> None:
        code = (
            "\nvoid FUN_140042a10(longlong param_1,int param_2)\n\n"
            "{\n"
            "  undefined8 uVar1;\n"
            "  undefined8 *puVar2;\n"
            "  \n"
            "  /* WARNING: Function: __security_check_cookie replaced with injection: security_cookie */\n"
            "  /* note: bare replaced with injection check */\n"
            "  if (param_2 != 0) {\n"
            "    puVar2 = (undefined8 *)(param_1 + 0x18);\n"
            "    uVar1 = *puVar2;\n"
            "    FUN_140042b00(uVar1,(ulonglong)(uint)param_2);\n"
            "  }\n"
            "  return;\n"
            "}\n"
        )
        dyn_caveat = "Ghidra marked callee 0x140042b00 as non-returning; loaded from C:\\build\\out\\app_target.pdb."
        env = _make_rea_envelope(
            "procedure_pseudo_code",
            code,
            parameters={"procedure": "0x140042a10"},
            limitations=list(STATIC_LIMITATION_PREFIXES) + [dyn_caveat],
            relationship_coverage={"status": "partial", "reason": "indirect_calls", "limited_directions": ["outgoing"]},
            locations=[{"path": "/home/user/tmp/sample.exe", "line": 1}],
        )
        raw = json.dumps(env)
        p = _mcp_payload("rea", "procedure_pseudo_code", ws=self.ws_dir)
        res = prune_mcp_payload(p, raw_output=raw, state_dir=self.state_dir)
        self.assertTrue(res["was_pruned"])
        out = res["output"]
        self.assertTrue(out.startswith("[rea:procedure_pseudo_code procedure=0x140042a10 ev=ev_a1b2c3d4e5f6"))
        self.assertIn("subj=app_target.exe:deadbeef1234:pe:x86_64", out)
        self.assertNotIn("/home/user/.dirtyroom/binaries/app_target.exe", out)
        self.assertNotIn("replaced with injection", out.lower())
        self.assertIn("/* ghidra-note: intrinsic_substituted (__security_check_cookie -> security_cookie) */", out)
        self.assertIn("intrinsic_substituted", out)
        self.assertIn(" undefined8 uVar1;", out)
        self.assertIn("  puVar2 = (undefined8 *)(param_1 + 0x18);", out)
        self.assertIn("FUN_140042b00(uVar1,(ulonglong)(uint)param_2);", out)
        self.assertIn("Ghidra marked callee 0x140042b00 as non-returning", out)
        self.assertIn("<binary>/app_target.pdb", out)
        self.assertIn("<binary>/sample.exe", out)
        self.assertIn('"limited_directions":["outgoing"]', out)
        for prefix in STATIC_LIMITATION_PREFIXES:
            self.assertNotIn(prefix, out)

        # Second call with same subject digest omits subj= header
        res2 = prune_mcp_payload(p, raw_output=raw, state_dir=self.state_dir)
        self.assertNotIn("subj=", res2["output"].splitlines()[0])

        # Verify metrics JSONL recorded safety neutralization
        metrics = (self.state_dir / "mcp_pruner_metrics.jsonl").read_text(encoding="utf-8").splitlines()
        rec = json.loads(metrics[0])
        self.assertEqual(rec["safety_neutralized"], 2)
        self.assertEqual(rec["profile"], "lossless")

    def test_profile_compact_and_policy_toml_and_off(self) -> None:
        code = (
            "void FUN_1(longlong param_1,int param_2)\n{\n"
            "  undefined8 uVar1;\n"
            "  int local_18;\n"
            "  uVar1 = (undefined8)(param_1 + 8);\n"
            "  FUN_2(uVar1,(ulonglong)(uint)param_2);\n}\n"
        )
        raw = json.dumps(_make_rea_envelope("procedure_pseudo_code", code, parameters={"procedure": "0x1000"}))
        policy_dir = self.ws_dir / ".agyis"
        policy_dir.mkdir()
        (policy_dir / "policy.toml").write_text('[mcp_pruner]\nprofile = "compact"\n', encoding="utf-8")

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGYIS_MCP_PRUNE_PROFILE", None)
            self.assertEqual(resolve_prune_profile(self.ws_dir), "compact")
            res = prune_mcp_payload(_mcp_payload("rea", "procedure_pseudo_code", ws=self.ws_dir), raw_output=raw, state_dir=self.state_dir)
            self.assertIn("mode=compact", res["output"].splitlines()[0])
            self.assertNotIn("undefined8 uVar1;", res["output"])
            self.assertNotIn("int local_18;", res["output"])
            self.assertIn("uVar1 = (param_1 + 8);", res["output"])
            self.assertIn("FUN_2(uVar1,param_2);", res["output"])

        with patch.dict(os.environ, {"AGYIS_MCP_PRUNE_PROFILE": "off"}):
            res_off = prune_mcp_payload(_mcp_payload("rea", "procedure_pseudo_code", ws=self.ws_dir), raw_output=raw, state_dir=self.state_dir)
            self.assertFalse(res_off["was_pruned"])
            self.assertEqual(res_off["output"], raw)

        with patch.dict(os.environ, {"AGYIS_RE_FULL_EVIDENCE_ID": "1", "AGYIS_MCP_PRUNE_PROFILE": "lossless"}):
            res_full = prune_mcp_payload(_mcp_payload("rea", "procedure_pseudo_code", ws=self.ws_dir), raw_output=raw, state_dir=self.state_dir)
            full_ev = json.loads(raw)["evidence_id"]
            self.assertIn(f"ev={full_ev}", res_full["output"].splitlines()[0])

    def test_binary_session_xrefs_read_bytes_search_and_resolve(self) -> None:
        # 1. binary_session (also updates rea_session_<cid>.json)
        sess_env = _make_rea_envelope(
            "binary_session",
            {
                "open": True,
                "path": "/mnt/data/dirtyroom/binaries/app_target.exe",
                "format": "pe",
                "architecture": "x86_64",
                "investigation": {"evidence_records": 14, "unknown_heads": 0, "persistence": "memory"},
                "activity": "idle",
                "cleanup_pending": False,
                "tool_availability": ["x" * 2000],
                "capabilities": ["y" * 2000],
            },
        )
        res_sess = prune_mcp_payload(_mcp_payload("rea", "binary_session", cid="sess-1"), raw_output=json.dumps(sess_env), state_dir=self.state_dir)
        sess_body = json.loads(res_sess["output"].splitlines()[1])
        self.assertEqual(sess_body["path"], "app_target.exe")
        self.assertEqual(sess_body["provider"], "ghidra:11.3")
        self.assertEqual(sess_body["providers"], 1)
        self.assertNotIn("capabilities", sess_body)
        self.assertNotIn("tool_availability", sess_body)
        sess_state = json.loads((self.state_dir / "rea_session_sess-1.json").read_text(encoding="utf-8"))
        self.assertEqual(sess_state["last_open_binary"], "/mnt/data/dirtyroom/binaries/app_target.exe")

        # 1b. Live rea:binary_session {"result": {...}} wrapper (~17 KiB) compacts inline & avoids spill
        live_caps = [{"provider": f"prov_{i}", "detail": "x" * 1000} for i in range(16)]
        live_wrapped = {
            "result": {
                "open": False,
                "investigation": {"evidence_records": 0, "unknown_heads": 0, "persistence": "memory"},
                "cleanup_pending": False,
                "capabilities": live_caps,
            }
        }
        raw_live = json.dumps(live_wrapped)
        self.assertGreater(len(raw_live), 15_000)
        res_live = prune_mcp_payload(_mcp_payload("rea", "binary_session", cid="sess-live"), raw_output=raw_live, state_dir=self.state_dir)
        self.assertTrue(res_live["was_pruned"])
        self.assertLess(len(res_live["output"]), 500)
        live_body = json.loads(res_live["output"].splitlines()[1])
        self.assertIs(live_body["open"], False)
        self.assertIs(live_body["cleanup_pending"], False)
        self.assertEqual(live_body["providers"], 16)
        self.assertNotIn("capabilities", live_body)

        # 1c. Nested {"result": {"normalized_result": ...}} unwraps cleanly
        nested_wrapped = {"result": _make_rea_envelope("xrefs", ["0x140001000"], parameters={"address": "0x140002000"})}
        res_nested = prune_mcp_payload(_mcp_payload("rea", "xrefs"), raw_output=json.dumps(nested_wrapped), state_dir=self.state_dir)
        self.assertTrue(res_nested["was_pruned"])
        self.assertEqual(json.loads(res_nested["output"].splitlines()[1]), ["0x140001000"])

        # 1d. Unrecognized large non-error REA JSON falls back to generic compaction; wrapped errors stay immutable
        unrec_rea = json.dumps(
            {
                "custom_blob": "v" * 200,
                "empty_a": "",
                "empty_b": None,
                "empty_obj": {},
                "empty_list": [],
                "rows": [{"id": i, "blank": "", "none": None} for i in range(40)],
            },
            indent=2,
        )
        res_unrec = prune_mcp_payload(_mcp_payload("rea", "future_unrecognized_tool"), raw_output=unrec_rea, state_dir=self.state_dir)
        self.assertTrue(res_unrec["was_pruned"])
        self.assertNotIn("empty_a", json.loads(res_unrec["output"]))
        wrapped_err = json.dumps({"result": {"error": "boom", "open": False, "capabilities": live_caps}})
        res_werr = prune_mcp_payload(_mcp_payload("rea", "binary_session"), raw_output=wrapped_err, state_dir=self.state_dir)
        self.assertFalse(res_werr["was_pruned"])
        self.assertEqual(res_werr["output"], wrapped_err)
        status_err = json.dumps({"status": "ERROR", "detail": "x" * 1500, "empty": ""}, indent=2)
        res_serr = prune_mcp_payload(_mcp_payload("rea", "future_unrecognized_tool"), raw_output=status_err, state_dir=self.state_dir)
        self.assertFalse(res_serr["was_pruned"])
        self.assertEqual(res_serr["output"], status_err)

        # 2. xrefs (small + paginated >100)
        small_xr = ["0x140042a10", "0x140048c20"]
        res_xr = prune_mcp_payload(
            _mcp_payload("rea", "xrefs"),
            raw_output=json.dumps(_make_rea_envelope("xrefs", small_xr, parameters={"address": "0x142597ae8"})),
            state_dir=self.state_dir,
        )
        self.assertEqual(json.loads(res_xr["output"].splitlines()[1]), small_xr)

        big_xr = [f"0x{0x140000000 + i:x}" for i in range(145)]
        res_bxr = prune_mcp_payload(
            _mcp_payload("rea", "xrefs"),
            raw_output=json.dumps(_make_rea_envelope("xrefs", big_xr, parameters={"address": "0x142597ae8"})),
            state_dir=self.state_dir,
        )
        bxr_body = json.loads(res_bxr["output"].splitlines()[1])
        self.assertEqual(bxr_body["total"], 145)
        self.assertEqual(bxr_body["shown"], 100)
        self.assertEqual(len(bxr_body["items"]), 100)
        self.assertEqual(len(json.loads(Path(bxr_body["full_cache"]).read_text(encoding="utf-8"))), 145)

        # 3. read_bytes
        rb = {"address": "0x140042a10", "requested_bytes": 16, "returned_bytes": 16, "bytes_hex": "48895c2408574883ec20488bd933ff85", "complete": True}
        res_rb = prune_mcp_payload(
            _mcp_payload("rea", "read_bytes"),
            raw_output=json.dumps(_make_rea_envelope("read_bytes", rb, parameters={"address": "0x140042a10", "length": 16})),
            state_dir=self.state_dir,
        )
        self.assertEqual(json.loads(res_rb["output"].splitlines()[1]), rb)

        # 4. search_strings (drops raw_result duplication)
        ss = [
            {"address": "0x142597ae8", "value": "bNetOwner", "string": {"encoding": "utf-16le", "termination": "null", "byte_length": 20}},
            {"address": "0x142597b40", "value": "bNetOwnerDirty", "string": {"encoding": "utf-16le", "termination": "null", "byte_length": 30}},
        ]
        res_ss = prune_mcp_payload(
            _mcp_payload("rea", "search_strings"),
            raw_output=json.dumps(_make_rea_envelope("search_strings", ss, raw_result=ss * 5, parameters={"pattern": "bNetOwner", "mode": "literal", "case_sensitive": False})),
            state_dir=self.state_dir,
        )
        ss_body = json.loads(res_ss["output"].splitlines()[1])
        self.assertEqual(ss_body["cols"], ["addr", "val", "enc", "len"])
        self.assertEqual(ss_body["rows"][0], ["0x142597ae8", "bNetOwner", "utf-16le", 20])
        self.assertNotIn("raw_result", res_ss["output"])

        # 5. search_procedures
        sp = [{"address": "0x140042a10", "value": "UObject::ProcessEvent", "symbol": {"primary": True, "source": "IMPORTED"}}]
        res_sp = prune_mcp_payload(
            _mcp_payload("rea", "search_procedures"),
            raw_output=json.dumps(_make_rea_envelope("search_procedures", sp, parameters={"pattern": "ProcessEvent"})),
            state_dir=self.state_dir,
        )
        sp_body = json.loads(res_sp["output"].splitlines()[1])
        self.assertEqual(sp_body, {"cols": ["addr", "name", "src"], "rows": [["0x140042a10", "UObject::ProcessEvent", "IMPORTED"]]})

        # 6. resolve_containing_procedure (found + not found)
        rcp = {
            "query": "0x140042a48",
            "procedure": {
                "address": "0x140042a10",
                "name": "FUN_140042a10",
                "symbol": {"source": "DEFAULT"},
                "classification": {"external": False, "thunk": False},
                "body": {"ranges": [["0x140042a10", "0x140042b8f"]], "byte_length": 384},
            },
        }
        res_rcp = prune_mcp_payload(
            _mcp_payload("rea", "resolve_containing_procedure"),
            raw_output=json.dumps(_make_rea_envelope("resolve_containing_procedure", rcp, parameters={"address": "0x140042a48"})),
            state_dir=self.state_dir,
        )
        rcp_body = json.loads(res_rcp["output"].splitlines()[1])
        self.assertTrue(rcp_body["found"])
        self.assertEqual(rcp_body["addr"], "0x140042a10")
        self.assertEqual(rcp_body["bytes"], 384)

        res_nf = prune_mcp_payload(
            _mcp_payload("rea", "resolve_containing_procedure"),
            raw_output=json.dumps(_make_rea_envelope("resolve_containing_procedure", {"query": "0x1", "procedure": None})),
            state_dir=self.state_dir,
        )
        self.assertEqual(json.loads(res_nf["output"].splitlines()[1]), {"query": "0x1", "found": False})

    def test_proc_refs_inspect_instruction_search_bytes_and_raw_fallback(self) -> None:
        # 8. procedure_references with dedup + >100 pagination
        src_p = {"address": "0x140042a10", "name": "FUN_140042a10", "body": {"byte_length": 384}, "symbol": {"source": "DEFAULT"}}
        tgt_p = {"address": "0x140042b00", "name": "FUN_140042b00", "body": {"byte_length": 96}}
        refs = [
            {
                "source_address": f"0x{0x140042a20 + i:x}",
                "target_address": "0x140042b00",
                "source_procedure": src_p,
                "target_procedure": tgt_p,
                "kind": "UNCONDITIONAL_CALL",
            }
            for i in range(130)
        ]
        pr_env = _make_rea_envelope(
            "procedure_references",
            {"procedure": src_p, "direction": "outgoing", "references": refs, "unresolved_calls": [{"address": "0x140042a88", "reason": "indirect_call"}]},
            parameters={"procedure": "0x140042a10", "direction": "outgoing"},
        )
        res_pr = prune_mcp_payload(
            {"conversationId": "c1", "stepIdx": 2, "toolCall": {"name": "mcp_rea_procedure_references", "args": {}}},
            raw_output=json.dumps(pr_env),
            state_dir=self.state_dir,
        )
        pr_body = json.loads(res_pr["output"].splitlines()[1])
        self.assertEqual(pr_body["total_refs"], 130)
        self.assertEqual(len(pr_body["refs"]), 100)
        self.assertEqual(len(pr_body["procs"]), 2)
        self.assertTrue(Path(pr_body["full_cache"]).is_file())

        # 9. inspect_native_instruction with bitflags + >50 in_refs pagination
        in_refs = [
            {"source_address": f"0x{0x140050000 + i:x}", "target_address": "0x1401d3f40", "type": "UNCONDITIONAL_CALL", "operand_index": 0, "is_primary": i == 0}
            for i in range(65)
        ]
        ins_env = _make_rea_envelope(
            "inspect_native_instruction",
            {
                "address": "0x1401d3f40",
                "status": "defined",
                "procedure": "0x1401d3f40",
                "architecture": "x86:LE:64:default",
                "bytes": "48895c24",
                "length": 4,
                "mnemonic": "MOV",
                "raw_disassembly": "MOV qword ptr [RSP + 0x8],RBX",
                "flow": {"kind": "fallthrough", "conditional": False, "computed": False},
                "references": [{"source_address": "0x1401d3f40", "target_address": "0x140200000", "type": "DATA_WRITE", "operand_index": 1}],
                "incoming_references": in_refs,
            },
            parameters={"address": "0x1401d3f40"},
        )
        res_ins = prune_mcp_payload(_mcp_payload("rea", "inspect_native_instruction"), raw_output=json.dumps(ins_env), state_dir=self.state_dir)
        ins_body = json.loads(res_ins["output"].splitlines()[1])
        self.assertEqual(ins_body["in_refs"]["total"], 65)
        self.assertEqual(ins_body["in_refs"]["shown"], 50)
        self.assertEqual(ins_body["in_refs"]["rows"][0][4], "CP")
        self.assertEqual(ins_body["refs"]["rows"][0][4], "DW")

        # 10. search_bytes (drops searched.blocks)
        sb_env = _make_rea_envelope(
            "search_bytes",
            {
                "matches": [{"address": "0x142597ae8", "segment": ".rdata", "file_offset": 39418600, "procedure": None}],
                "searched": {"bytes": 48234496, "complete": True, "blocks": [{"name": f".s{i}", "size": 100} for i in range(12)]},
                "next_cursor": "cur_2",
            },
            parameters={"pattern": "410054006700"},
        )
        res_sb = prune_mcp_payload(_mcp_payload("rea", "search_bytes"), raw_output=json.dumps(sb_env), state_dir=self.state_dir)
        sb_body = json.loads(res_sb["output"].splitlines()[1])
        self.assertEqual(sb_body["searched_bytes"], 48234496)
        self.assertEqual(sb_body["next_cursor"], "cur_2")
        self.assertNotIn("blocks", res_sb["output"])

        # raw_result preserved when normalized_result is None
        rr_env = _make_rea_envelope("custom_op", None, raw_result={"keep_me": True, "value": 42})
        res_rr = prune_mcp_payload(_mcp_payload("rea", "custom_op"), raw_output=json.dumps(rr_env), state_dir=self.state_dir)
        self.assertEqual(json.loads(res_rr["output"].splitlines()[1]), {"keep_me": True, "value": 42})


class TestMcpPrunerSpillGenericErrorsMetrics(unittest.TestCase):
    """Covers spill recovery, security guards, generic pruning, ADR-008 errors, and metrics rotation."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state_dir = self.root / "state"
        self.art_dir = self.root / "artifact"
        self.steps_dir = self.art_dir / ".system_generated" / "steps" / "12"
        self.state_dir.mkdir(parents=True)
        self.steps_dir.mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_spilled_output_recovery_and_digest(self) -> None:
        small_spill = self.steps_dir / "output.txt"
        small_spill.write_text(
            "Created At: 2026-12-20T10:00:00Z\n"
            + json.dumps(_make_rea_envelope("read_bytes", {"address": "0x1000", "bytes_hex": "90" * 16})),
            encoding="utf-8",
        )
        notice = f"The output was large and was saved to: file://{small_spill}"
        res = prune_mcp_payload(
            _mcp_payload("rea", "read_bytes", step=12, artifact_dir=self.art_dir),
            raw_output=notice,
            state_dir=self.state_dir,
        )
        self.assertTrue(res["was_pruned"])
        self.assertTrue(res["spill_avoided"])
        self.assertIn("90" * 16, res["output"])

        # Truncated JSON fallback (checks stepIdx+1 too)
        step13 = self.art_dir / ".system_generated" / "steps" / "13"
        step13.mkdir(parents=True)
        (step13 / "output.txt").write_text(json.dumps(_make_rea_envelope("xrefs", ["0x140010000"])), encoding="utf-8")
        res_trunc = prune_mcp_payload(
            _mcp_payload("rea", "xrefs", step=12, artifact_dir=self.art_dir),
            raw_output="Created At: 2026\n" + '{"evidence_id":"ev_trunc',
            state_dir=self.state_dir,
        )
        # step 12 exists so it reads step 12 first
        self.assertTrue(res_trunc["was_pruned"])
        small_spill.unlink()
        res_next = prune_mcp_payload(
            _mcp_payload("rea", "xrefs", step=12, artifact_dir=self.art_dir),
            raw_output='{"evidence_id":"ev_trunc',
            state_dir=self.state_dir,
        )
        self.assertTrue(res_next["spill_avoided"])
        self.assertIn("0x140010000", res_next["output"])

        # Oversized post-prune spill produces bounded <=8192 digest with full_pruned_file
        big_code = "\n".join(f"  val_{i} = {i};" for i in range(900))
        big_spill = self.steps_dir / "big.txt"
        big_spill.write_text(json.dumps(_make_rea_envelope("procedure_pseudo_code", big_code)), encoding="utf-8")
        res_big = prune_mcp_payload(
            _mcp_payload("rea", "procedure_pseudo_code", step=12, artifact_dir=self.art_dir),
            raw_output=f"You can find the full output in a file at file://{big_spill}",
            state_dir=self.state_dir,
        )
        self.assertTrue(res_big["was_pruned"])
        self.assertFalse(res_big["spill_avoided"])
        self.assertLessEqual(len(res_big["output"]), 8192)
        self.assertIn("full_pruned_file=", res_big["output"])

    def test_spill_security_rejects_traversal_and_symlinks(self) -> None:
        outside = self.root / "secret.txt"
        outside.write_text(json.dumps(_make_rea_envelope("xrefs", ["0xdeadbeef"])), encoding="utf-8")

        trav = f"The output was large and was saved to: file://{self.steps_dir}/../../../../secret.txt"
        res_trav = prune_mcp_payload(_mcp_payload("rea", "xrefs", artifact_dir=self.art_dir), raw_output=trav, state_dir=self.state_dir)
        self.assertFalse(res_trav["was_pruned"])
        self.assertNotIn("0xdeadbeef", res_trav["output"])

        link_out = self.steps_dir / "link_out.txt"
        link_out.symlink_to(outside)
        res_sym = prune_mcp_payload(
            _mcp_payload("rea", "xrefs", artifact_dir=self.art_dir),
            raw_output=f"The output was large and was saved to: file://{link_out}",
            state_dir=self.state_dir,
        )
        self.assertFalse(res_sym["was_pruned"])
        self.assertNotIn("0xdeadbeef", res_sym["output"])

        real_in = self.steps_dir / "real.txt"
        real_in.write_text(json.dumps(_make_rea_envelope("xrefs", ["0x1234"])), encoding="utf-8")
        link_in = self.steps_dir / "link_in.txt"
        link_in.symlink_to(real_in)
        res_symin = prune_mcp_payload(
            _mcp_payload("rea", "xrefs", artifact_dir=self.art_dir),
            raw_output=f"The output was large and was saved to: file://{link_in}",
            state_dir=self.state_dir,
        )
        self.assertFalse(res_symin["was_pruned"])

    def test_generic_non_rea_pruning_base64_and_error_immutability(self) -> None:
        b64_raw = base64.b64encode(b"A" * 2400).decode("ascii")
        data_uri = "data:image/png;base64," + b64_raw
        expected_sha = hashlib.sha256(data_uri.encode("utf-8")).hexdigest()[:12]
        generic = {
            "items": [],
            "results": [],
            "unused_empty_list": [],
            "empty_str": "",
            "none_val": None,
            "empty_obj": {},
            "screenshot": data_uri,
            "nested": {"ok": True, "blank": "", "sub_empty": []},
        }
        raw = json.dumps(generic, indent=2)
        res = prune_mcp_payload(_mcp_payload("cua-driver", "snapshot"), raw_output=raw, state_dir=self.state_dir)
        self.assertTrue(res["was_pruned"])
        parsed = json.loads(res["output"])
        self.assertEqual(parsed["items"], [])
        self.assertEqual(parsed["results"], [])
        self.assertNotIn("unused_empty_list", parsed)
        self.assertNotIn("empty_str", parsed)
        self.assertNotIn("none_val", parsed)
        self.assertNotIn("empty_obj", parsed)
        self.assertEqual(parsed["screenshot"], f"[base64 omitted: {len(data_uri)} chars, sha256={expected_sha}]")

        # Non-JSON prose untouched
        prose = "Context7 docs\n" + ("hello world " * 200)
        res_prose = prune_mcp_payload(_mcp_payload("context7", "query"), raw_output=prose, state_dir=self.state_dir)
        self.assertFalse(res_prose["was_pruned"])
        self.assertEqual(res_prose["output"], prose)

        # Generic error payloads untouched
        for err_obj in (
            {"error": "boom", "padding": "x" * 1500, "empty": ""},
            {"isError": True, "padding": "x" * 1500, "empty": ""},
            {"ok": False, "padding": "x" * 1500, "empty": ""},
        ):
            raw_err = json.dumps(err_obj, indent=2)
            r_err = prune_mcp_payload(_mcp_payload("adb", "shell"), raw_output=raw_err, state_dir=self.state_dir)
            self.assertFalse(r_err["was_pruned"])
            self.assertEqual(r_err["output"], raw_err)

        # ADR-008 execution errors untouched
        step_err = "Encountered error in step execution: schema_mismatch " + ("x" * 1500)
        self.assertFalse(prune_mcp_payload(_mcp_payload("rea", "xrefs"), raw_output=step_err, state_dir=self.state_dir)["was_pruned"])
        tool_err = "Encountered error in tool execution: failed"
        self.assertFalse(prune_mcp_payload(_mcp_payload("rea", "xrefs"), raw_output=tool_err, state_dir=self.state_dir)["was_pruned"])
        self.assertFalse(prune_mcp_payload(_mcp_payload("rea", "xrefs"), raw_output=raw, exit_code=1, state_dir=self.state_dir)["was_pruned"])
        self.assertFalse(prune_mcp_payload(_mcp_payload("rea", "xrefs"), raw_output=raw, is_error=True, state_dir=self.state_dir)["was_pruned"])

    def test_metrics_rotation_and_plugin_data_precedence(self) -> None:
        plugin_data = self.root / "plugin_data"
        raw = json.dumps(_make_rea_envelope("xrefs", ["0x1"]))
        with patch.dict(os.environ, {"PLUGIN_DATA": str(plugin_data)}, clear=False):
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
            prune_mcp_payload(_mcp_payload("rea", "xrefs"), raw_output=raw)
            log_file = plugin_data / "mcp_pruner_metrics.jsonl"
            self.assertTrue(log_file.is_file())
            rec = json.loads(log_file.read_text(encoding="utf-8").splitlines()[0])
            for key in (
                "ts", "cid", "step", "server", "tool", "profile", "orig_chars",
                "pruned_chars", "saved_chars", "est_tokens_saved", "spilled_in",
                "spill_avoided", "cache_written", "safety_neutralized",
            ):
                self.assertIn(key, rec)

        # Rotation at 262_144 bytes
        metrics_path = self.state_dir / "mcp_pruner_metrics.jsonl"
        metrics_path.write_bytes(b"x" * 262_144)
        prune_mcp_payload(_mcp_payload("rea", "xrefs"), raw_output=raw, state_dir=self.state_dir)
        rotated = self.state_dir / "mcp_pruner_metrics.jsonl.1"
        self.assertTrue(rotated.is_file())
        self.assertEqual(rotated.stat().st_size, 262_144)
        self.assertLess(metrics_path.stat().st_size, 2048)

    def test_neutralize_safety_triggers_posix_paths(self) -> None:
        src = "see /home/alice/work/foo.dll and /mnt/bin/bar.exe /* WARNING: Function: __chkstk replaced with injection: stack_probe */"
        out, count = neutralize_safety_triggers(src)
        self.assertEqual(count, 1)
        self.assertIn("<binary>/foo.dll", out)
        self.assertIn("<binary>/bar.exe", out)
        self.assertIn("/* ghidra-note: intrinsic_substituted (__chkstk -> stack_probe) */", out)


if __name__ == "__main__":
    unittest.main()
