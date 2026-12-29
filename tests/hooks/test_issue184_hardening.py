# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic regression tests for Issue #184 hook/verifier hardening and #183 LiteRT multimodal flags."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from harness.crosstalk.crosstalk import handoff_conversation
from harness.crosstalk.crosstalk_baton import parse_crosstalk_envelope, serialize_crosstalk_envelope
from harness.hooks.anti_loop_hook import check_anti_loop
from harness.hooks.command_safety_hook import _dispatch_non_shell_tool, validate_swarm_add_args
from harness.hooks.compaction_advisory import load_role_prompt_state
from harness.hooks.drift_auditor import (
    _is_exempt_redir_norm,
    _is_exempt_scratch_dir_norm,
    _is_mutating_shell_command,
    check_auditor_write_block,
)
from harness.hooks.inline_script_guard import (
    INLINE_EXEC_MAX_FILES,
    _prune_inline_exec_dir,
    promote_inline_script_to_scratch,
)
from harness.hooks.output_compactor_hook import compact_output, process_payload
from harness.hooks.post_invocation_hook import evaluate_post_invocation
from harness.hooks.pre_invocation_steps import _maybe_emit_horizon_advisory
from harness.hooks.role_prompts import build_compaction_advisory
from harness.hooks.session_start_hook import evaluate_session_start
from harness.llm.litert import run_local_gemma_json
from harness.test_smells.rust_smell_scanner import RustTestSmellScanner
from harness.test_smells.test_smells import audit_file_smells, audit_workspace_test_smells
from harness.trajectory import ROLE_DEEP_EXECUTION, ROLE_FLIGHT_DIRECTOR


class TestIssue184InlineScriptGuard(unittest.TestCase):
    def test_20_probes_leave_zero_files_in_repo_scratch_and_lru_ttl_prune(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            ws = root / "repo"
            (ws / "scratch").mkdir(parents=True)
            state_dir = root / "state"
            with mock.patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                for i in range(20):
                    cmd = f"python3 -c \"x = {i}\nprint(x)\""
                    dec, mod_cmd, _ = promote_inline_script_to_scratch(cmd, workspace_dir=ws)
                    self.assertEqual(dec, "allow")
                    self.assertIsNotNone(mod_cmd)
                    self.assertIn(str(state_dir / "inline_exec"), mod_cmd or "")
                self.assertEqual(list((ws / "scratch").iterdir()), [])
                inline_dir = state_dir / "inline_exec"
                self.assertEqual(len(list(inline_dir.glob("exec_*.py"))), 20)

                # Seed 105 files (2 expired beyond TTL) and verify bounded pruning
                old_ts = time.time() - (25 * 3600)
                for j in range(105):
                    fp = inline_dir / f"exec_seed_{j:03d}.py"
                    fp.write_text("# seed\n", encoding="utf-8")
                    ts = old_ts if j < 2 else (time.time() - (105 - j))
                    os.utime(fp, (ts, ts))
                _prune_inline_exec_dir(inline_dir, max_files=INLINE_EXEC_MAX_FILES)
                remaining = list(inline_dir.glob("exec_*.py"))
                self.assertLessEqual(len(remaining), INLINE_EXEC_MAX_FILES)
                self.assertFalse((inline_dir / "exec_seed_000.py").exists())
                self.assertFalse((inline_dir / "exec_seed_001.py").exists())

    def test_ast_parse_skips_broken_python_without_syntax_error_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td) / "state"
            bad_cmd = 'python3 -c "x = 1\\nprint(x) \\ y"'
            with mock.patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(state_dir)}):
                dec, mod_cmd, hint = promote_inline_script_to_scratch(bad_cmd)
                self.assertEqual(dec, "allow")
                self.assertIsNone(mod_cmd)
                self.assertIn("SyntaxError", hint or "")
                inline_dir = state_dir / "inline_exec"
                self.assertFalse(inline_dir.exists() and any(inline_dir.iterdir()))


class TestIssue184TestSmellsDiscoveryAndRust(unittest.TestCase):
    def test_manifest_agents_scripts_and_rust_discovery_plus_low_coverage_warn(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "Cargo.toml").write_text("[workspace]\nmembers = ['crates/core']\n", encoding="utf-8")
            (ws / ".agyis").mkdir(parents=True)
            (ws / ".agyis" / "test_manifest.json").write_text(
                json.dumps({"test_roots": ["custom_tests"]}), encoding="utf-8"
            )
            (ws / "custom_tests").mkdir()
            (ws / "custom_tests" / "test_manifest_root.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n", encoding="utf-8")
            (ws / ".agents" / "commands" / "tests").mkdir(parents=True)
            (ws / ".agents" / "commands" / "tests" / "test_cmd.py").write_text("def test_cmd():\n    val = 3\n    assert val == 3\n", encoding="utf-8")
            (ws / ".agents" / "artifacts").mkdir(parents=True)
            (ws / ".agents" / "artifacts" / "test_ignored.py").write_text("def test_bad():\n    assert True\n", encoding="utf-8")
            (ws / "scripts" / "tools" / "tests").mkdir(parents=True)
            (ws / "scripts" / "tools" / "tests" / "test_tool.py").write_text("def test_tool():\n    res = len('abc')\n    assert res == 3\n", encoding="utf-8")
            (ws / "crates" / "core" / "src").mkdir(parents=True)
            (ws / "crates" / "core" / "src" / "lib.rs").write_text(
                "#[cfg(test)]\nmod tests {\n  fn check_val(v: i32) { assert_eq!(v, 4); }\n"
                "  #[test]\n  fn uses_helper() { let x = 2 + 2; check_val(x); }\n}\n",
                encoding="utf-8",
            )
            (ws / "crates" / "core" / "src" / "helpers.rs").write_text("pub fn add(a: i32, b: i32) -> i32 { a + b }\n", encoding="utf-8")
            (ws / "crates" / "core" / "tests").mkdir(parents=True)
            (ws / "crates" / "core" / "tests" / "integration.rs").write_text(
                "#[tokio::test]\nasync fn empty_one() {}\n"
                "#[test]\nfn no_asserts() { let _x = 1 + 2; println!(\"hi\"); }\n"
                "#[test]\nfn tautology() { assert!(true); }\n",
                encoding="utf-8",
            )

            report = audit_workspace_test_smells(workspace_root=ws, include_assertion_evasion=False)
            self.assertEqual(report.by_language["python"]["files"], 3)
            self.assertEqual(report.by_language["rust"]["files"], 2)
            rules = {str(s.rule_id) for s in report.issues}
            self.assertIn("RS-SM001", rules)
            self.assertIn("RS-SM002", rules)
            self.assertIn("RS-SM003", rules)
            # uses_helper called check_val (file-local asserting helper) -> no RS-SM002 for uses_helper
            no_assert_names = {s.test_name for s in report.issues if s.rule_id == "RS-SM002"}
            self.assertNotIn("uses_helper", no_assert_names)
            self.assertIn("no_asserts", no_assert_names)

            # Single-file Cargo workspace emits SM000 low-discovery warning
            sparse = Path(td) / "sparse"
            (sparse / "tests").mkdir(parents=True)
            (sparse / "Cargo.toml").write_text("[package]\nname = 'solo'\n", encoding="utf-8")
            (sparse / "tests" / "test_only.py").write_text("def test_one():\n    x = 2\n    assert x == 2\n", encoding="utf-8")
            sparse_rep = audit_workspace_test_smells(workspace_root=sparse, include_assertion_evasion=False)
            self.assertTrue(any(w.rule_id == "SM000" for w in sparse_rep.warnings))

    def test_rust_existence_only_and_pil_image_buffer_vrt(self) -> None:
        rs_code = (
            "#[test]\nfn fake_vrt() { assert!(std::path::Path::new(\"shot.png\").exists()); }\n"
            "#[test]\n#[should_panic]\nfn panics_ok() { panic!(\"boom\"); }\n"
            "#[test]\nfn real_bytes() { let b = std::fs::read(\"shot.png\").unwrap(); assert!(!b.is_empty()); }\n"
            "#[test]\nfn match_panic_ok() {\n"
            "    match decode() {\n"
            "        Err(DecodeError::InvalidMagic(0x55AA)) => {}\n"
            "        other => panic!(\"Expected InvalidMagic, got {:?}\", other),\n"
            "    }\n"
            "}\n"
            "#[test]\nfn if_unreachable_ok() { if false { unreachable!(\"impossible\"); } }\n"
            "#[test]\nfn bare_panic_warns() { panic!(\"unconditional\"); }\n"
        )
        smells, count = RustTestSmellScanner("vrt.rs", rs_code).scan()
        self.assertEqual(count, 6)
        self.assertEqual(
            [(s.test_name, str(s.rule_id)) for s in smells],
            [("fake_vrt", "RS-SM003"), ("bare_panic_warns", "RS-SM002")],
        )

        with tempfile.TemporaryDirectory() as td:
            rs_file = Path(td) / "sample.rs"
            rs_file.write_text("#[test]\nfn bad_empty() {}\n", encoding="utf-8")
            rs_direct = audit_file_smells(rs_file)
            self.assertEqual([str(s.rule_id) for s in rs_direct], ["RS-SM001"])

            py_test = Path(td) / "test_pil.py"
            py_test.write_text(
                "from pathlib import Path\nfrom PIL import Image\nimport PIL.Image\n"
                "def test_img_bytes():\n"
                "    p = Path('shot.png')\n"
                "    assert p.exists()\n"
                "    assert Image.open(p).tobytes() == b'px'\n"
                "def test_img_size():\n"
                "    p = Path('shot.png')\n"
                "    assert p.exists()\n"
                "    assert Image.open(p).size == (10, 10)\n"
                "def test_pil_with_alias_size():\n"
                "    out_jpg = Path('out.jpg')\n"
                "    assert out_jpg.is_file()\n"
                "    with Image.open(out_jpg) as saved:\n"
                "        assert saved.size == (320, 180)\n"
                "def test_pil_with_qualified_and_getpixel():\n"
                "    out_png = Path('out.png')\n"
                "    assert out_png.is_file()\n"
                "    with PIL.Image.open(out_png) as alias:\n"
                "        rgb = alias.convert('RGB')\n"
                "        assert rgb.getpixel((0, 0)) == (0, 0, 0)\n",
                encoding="utf-8",
            )
            self.assertEqual(audit_file_smells(py_test), [])

            # Non-image .size (direct or assigned from non-call expression) must NOT suppress SM003 fake-VRT detection
            py_df = Path(td) / "test_df_size.py"
            py_df.write_text(
                "from pathlib import Path\n"
                "def test_fake_with_df_size():\n"
                "    other = df\n"
                "    p = Path('shot.png')\n"
                "    assert p.exists()\n"
                "    assert other.size > 0\n",
                encoding="utf-8",
            )
            self.assertTrue(any(str(s.rule_id) == "SM003" for s in audit_file_smells(py_df)))

        # Rust char literal '"', raw string, string fixture containing assert!(true), tuple helper, and nested fn inside #[test]
        rs_edge = (
            "fn tuple_helper((a, b): (i32, i32)) { assert_eq!(a, b); }\n"
            "#[test]\nfn uses_tuple_helper() { let c = '\"'; let _s = r#\"assert!(true); // not comment\"#; let _ = c; tuple_helper((1, 1)); }\n"
            "#[test]\nfn string_not_tautology() { let s = \"assert!(true)\"; assert!(!s.is_empty()); }\n"
            "#[test]\nfn outer_with_nested() {\n    fn noop() {}\n    noop();\n    assert_eq!(1 + 1, 2);\n}\n"
        )
        edge_smells, edge_count = RustTestSmellScanner("edge.rs", rs_edge).scan()
        self.assertEqual(edge_count, 3)
        self.assertEqual(edge_smells, [])

        # Repo inside an ancestor named `tests/` must not misclassify non-test src/lib.rs
        with tempfile.TemporaryDirectory() as td:
            nested = Path(td) / "tests" / "repo"
            (nested / "src").mkdir(parents=True)
            (nested / "Cargo.toml").write_text("[package]\nname = 'solo'\n", encoding="utf-8")
            (nested / "src" / "lib.rs").write_text("pub fn add(a: i32, b: i32) -> i32 { a + b }\n", encoding="utf-8")
            nested_rep = audit_workspace_test_smells(workspace_root=nested, include_assertion_evasion=False)
            self.assertEqual(nested_rep.by_language.get("rust", {}).get("files", 0), 0)


class TestIssue184AntiLoopAndCompactionAndCompactor(unittest.TestCase):
    def test_swarm_parallel_mutations_and_crosstalk_same_subcmd_threshold(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sd = Path(td)
            with mock.patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(sd)}):
                for i in range(5):
                    self.assertEqual(
                        check_anti_loop("swarm", {"action": "add", "name": f"worker-{i}", "brief": "go"}, conv_id="sw", state_dir=sd, step_count=i)["decision"],
                        "allow",
                    )
                for i in range(5):
                    self.assertEqual(
                        check_anti_loop("swarm", {"action": "kill", "name": f"worker-{i}"}, conv_id="sw", state_dir=sd, step_count=5 + i)["decision"],
                        "allow",
                    )

                # Single-shot status + list -> 0 advisories
                r1 = check_anti_loop("run_command", {"CommandLine": "agyis crosstalk status"}, conv_id="xt", state_dir=sd, step_count=1)
                r2 = check_anti_loop("run_command", {"CommandLine": "agyis crosstalk list"}, conv_id="xt", state_dir=sd, step_count=2)
                self.assertNotIn("reason", r1)
                self.assertNotIn("reason", r2)
                # 2nd status -> still 0 advisories; 3rd status -> advisory (still allow)
                r3 = check_anti_loop("run_command", {"CommandLine": "agyis crosstalk status"}, conv_id="xt", state_dir=sd, step_count=3)
                self.assertNotIn("reason", r3)
                r4 = check_anti_loop("run_command", {"CommandLine": "agyis crosstalk status"}, conv_id="xt", state_dir=sd, step_count=4)
                self.assertEqual(r4["decision"], "allow")
                self.assertIn("[AGYIS:LOOP", r4.get("reason", ""))

                # Named add/kill with same (tool, action, name) match even when brief differs
                for b_idx in range(3):
                    self.assertEqual(
                        check_anti_loop("swarm", {"action": "add", "name": "same-w", "brief": f"b-{b_idx}"}, conv_id="sw-same", state_dir=sd, step_count=b_idx)["decision"],
                        "allow",
                    )
                    check_anti_loop("run_command", {"CommandLine": f"echo sep-{b_idx}"}, conv_id="sw-same", state_dir=sd, step_count=10 + b_idx)
                self.assertEqual(
                    check_anti_loop("swarm", {"action": "add", "name": "same-w", "brief": "b-final"}, conv_id="sw-same", state_dir=sd, step_count=20)["decision"],
                    "deny",
                )

                # swarm post/read/model/title with distinct args must remain distinct
                for idx in range(5):
                    self.assertEqual(
                        check_anti_loop("swarm", {"action": "post", "message": f"msg-{idx}"}, conv_id="sw2", state_dir=sd, step_count=idx)["decision"],
                        "allow",
                    )
                    self.assertEqual(
                        check_anti_loop("swarm", {"action": "read", "since": idx}, conv_id="sw3", state_dir=sd, step_count=idx)["decision"],
                        "allow",
                    )
                    self.assertEqual(
                        check_anti_loop("swarm", {"action": "title", "name": "w1", "title": f"t-{idx}"}, conv_id="sw4", state_dir=sd, step_count=idx)["decision"],
                        "allow",
                    )

    def test_role_state_preserved_and_monotonic_max_step_seen(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sd = Path(td)
            cid = "11111111-2222-3333-4444-555555555555"
            (sd / f"role_state_{cid}.json").write_text(
                json.dumps({
                    "conversation_id": cid,
                    "role": ROLE_FLIGHT_DIRECTOR,
                    "pinned_role": ROLE_FLIGHT_DIRECTOR,
                    "crosstalk_role": "coordinator",
                    "is_fallback": False,
                }),
                encoding="utf-8",
            )
            adv = build_compaction_advisory("builder", 235_000, state_dir=sd, conv_id=cid)
            self.assertIn("role=coordinator", adv)
            self.assertIn("persist=roster_steering_decisions", adv)
            self.assertNotIn("role=deep_execution", adv)
            adv_no_state = build_compaction_advisory("deep_execution", 235_000, state_dir=sd, conv_id="no-state-cid")
            self.assertIn("role=deep_execution", adv_no_state)

            ps = load_role_prompt_state(sd, cid, cp_idx=0)
            steps: list[dict] = []
            _maybe_emit_horizon_advisory(
                inject_steps=steps, prompt_state=ps, role=ROLE_DEEP_EXECUTION,
                conv_id=cid, cp_idx=0, max_ctx=256_000, step_count=180, state_dir=sd,
            )
            self.assertEqual(len(steps), 1)
            self.assertIn("[AGYIS:HORIZON step=180/80", steps[0]["systemMessage"]["systemMessage"])
            # Checkpoint transitions preserve monotonic max_step_seen and block 180->60/125 regression
            ps_next = load_role_prompt_state(sd, cid, cp_idx=1)
            self.assertEqual(ps_next["max_step_seen"], 180)
            steps_reg: list[dict] = []
            _maybe_emit_horizon_advisory(
                inject_steps=steps_reg, prompt_state=ps_next, role=ROLE_DEEP_EXECUTION,
                conv_id=cid, cp_idx=1, max_ctx=256_000, step_count=60, state_dir=sd,
            )
            self.assertEqual(steps_reg, [])
            self.assertEqual(load_role_prompt_state(sd, cid, cp_idx=1)["max_step_seen"], 180)

    def test_compactor_8192_readonly_agyis_and_preserves_headings_verdicts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sd = Path(td)
            body_4k = "line\n" * 800  # ~4000 chars (>2048, <8192)
            for cmd in (
                "agyis status",
                "agyis doctor",
                "agyis audit aff --tests",
                "agyis rules --lint",
                "agyis crosstalk list",
                "agyis ext list",
                'agyis doctor --json && echo "use --heal"',
            ):
                rec = process_payload(
                    {
                        "conversationId": "root-or-child",
                        "isSubagent": True,
                        "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                        "output": body_4k,
                        "exitCode": 0,
                    },
                    state_dir=sd,
                )
                self.assertFalse(rec["wasCompacted"], f"Expected unmodified <=8192 for {cmd}")

            large = (
                "intro\n" * 120
                + "## Findings Summary\n"
                + "filler detail line\n" * 450
                + "Verdict: PASS (42/42 checks)\n"
                + "tail\n" * 120
            )
            compacted = compact_output(large, exit_code=0, max_chars=2048)
            self.assertIn("## Findings Summary", compacted)
            self.assertIn("Verdict: PASS (42/42 checks)", compacted)


class TestIssue184PostInvocationScratchCrosstalkSwarmAndLitert(unittest.TestCase):
    def test_t4_ctx_gate_and_investigator_scratch_mkdir_redir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "ws"
            art = root / "art"
            (ws / ".dirtyroom" / "ghidra").mkdir(parents=True)
            (ws / ".dirtyroom" / "ghidra" / "cache.gpr").write_text("", encoding="utf-8")
            sd = root / "state"
            res = evaluate_post_invocation(
                {
                    "conversationId": "inv-low-ctx",
                    "role": "investigator",
                    "workspacePaths": [str(ws)],
                    "initialNumSteps": 52,
                    "totalTokens": 48_000,
                    "maxContextTokens": 200_000,
                },
                state_dir=sd,
            )
            self.assertEqual(res["injectSteps"], [])

            # mkdir -p and redirection inside artifact/repo/./scratch allowed; control-flow bypass, empty roots & sibling scratch denied
            art_p = art.as_posix()
            ws_p = ws.as_posix()
            root_p = root.as_posix()
            ok_cmd = f"mkdir -p {art_p}/scratch && echo probe > {art_p}/scratch/out.txt"
            self.assertFalse(_is_mutating_shell_command("mkdir -p scratch/sub", allow_scratch=True))
            self.assertFalse(_is_mutating_shell_command("mkdir -p ./scratch/sub && echo hi > ./scratch/out.txt", allow_scratch=True, scratch_roots=[f"{art_p}/scratch", "scratch"]))
            self.assertFalse(_is_mutating_shell_command(ok_cmd, allow_scratch=True, scratch_roots=[f"{art_p}/scratch", "scratch"]))
            self.assertTrue(_is_mutating_shell_command("if mkdir /etc/evil; then echo ok; fi", allow_scratch=True, scratch_roots=[f"{art_p}/scratch", "scratch"]))
            self.assertTrue(_is_mutating_shell_command("mkdir -p /etc/scratch/pwn", allow_scratch=True, scratch_roots=[]))
            self.assertTrue(_is_mutating_shell_command(f"mkdir -p {root_p}/other/scratch/sub", allow_scratch=True, scratch_roots=[f"{art_p}/scratch", "scratch"]))
            self.assertTrue(_is_mutating_shell_command(f"mkdir -p {ws_p}/src/newdir", allow_scratch=True, scratch_roots=[f"{art_p}/scratch", "scratch"]))
            self.assertTrue(_is_mutating_shell_command(f"mkdir -p {art_p}/scratch/../../escape", allow_scratch=True, scratch_roots=[f"{art_p}/scratch", "scratch"]))
            allow_blk = check_auditor_write_block({
                "role": "investigator",
                "artifactDirectoryPath": str(art),
                "workspacePaths": [str(ws)],
                "toolCall": {"name": "run_command", "args": {"CommandLine": ok_cmd}},
            })
            self.assertIsNone(allow_blk)
            self.assertFalse(_is_exempt_redir_norm("/tmp/foo/../etc/passwd", True))
            self.assertFalse(_is_exempt_scratch_dir_norm("scratch/../escape"))
            self.assertIsNone(check_auditor_write_block({
                "role": "investigator",
                "toolCall": {"name": "run_command", "args": {"CommandLine": "mkdir -p scratch/sub"}},
            }))
            deny_no_ws_abs = check_auditor_write_block({
                "role": "investigator",
                "toolCall": {"name": "run_command", "args": {"CommandLine": "mkdir -p /etc/scratch/pwn"}},
            })
            self.assertIsNotNone(deny_no_ws_abs)
            self.assertEqual(deny_no_ws_abs["decision"], "deny")

    def test_crosstalk_model_tier_advisory_and_swarm_name_prevalidation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "proj"
            (ws / ".agents" / "artifacts" / "crosstalk").mkdir(parents=True)
            cfg = root / "cfg"
            (cfg / "projects").mkdir(parents=True)
            (cfg / "projects" / "p1.json").write_text(
                json.dumps({"id": "p1", "name": "demo-proj", "workspace_path": str(ws)}),
                encoding="utf-8",
            )
            dry = handoff_conversation(
                "demo-proj", "Check hooks", origin_model="pro", model="flash",
                caller_cid="origin-1", source_ws=ws, config_dir=cfg, dry_run=True,
            )
            self.assertTrue(dry["success"])
            self.assertEqual(dry["envelope"]["origin_model"], "pro")
            self.assertEqual(dry["envelope"]["target_model"], "flash")
            parsed = parse_crosstalk_envelope(serialize_crosstalk_envelope(dry["envelope"]))
            self.assertEqual(parsed["origin_model"], "pro")

            baton = {
                "from_cid": "origin-1",
                "from_project": "proj-a",
                "to_project": "demo-proj",
                "origin_model": "pro",
                "hop": 1,
                "max_hops": 2,
                "consumed": False,
            }
            (ws / ".agents" / "artifacts" / "crosstalk" / "inbound_c-unset.json").write_text(
                json.dumps(baton), encoding="utf-8"
            )
            res_unset = evaluate_session_start(
                {"event": "SessionStart", "conversationId": "c-unset", "workspacePaths": [str(ws)]}
            )
            self.assertIn("Model Advisory:", res_unset["injectSteps"][0]["systemMessage"]["systemMessage"])

            (ws / ".agents" / "artifacts" / "crosstalk" / "inbound_c-down.json").write_text(
                json.dumps(baton), encoding="utf-8"
            )
            res_down = evaluate_session_start(
                {"event": "SessionStart", "conversationId": "c-down", "workspacePaths": [str(ws)], "model": "flash"}
            )
            self.assertIn("downgraded", res_down["injectSteps"][0]["systemMessage"]["systemMessage"])

            # Baton with only target_model (no origin_model) must NOT emit a false origin advisory
            (ws / ".agents" / "artifacts" / "crosstalk" / "inbound_c-no-orig.json").write_text(
                json.dumps({"from_cid": "origin-2", "from_project": "proj-a", "to_project": "demo-proj", "target_model": "flash", "hop": 1, "max_hops": 2, "consumed": False}),
                encoding="utf-8",
            )
            res_no_orig = evaluate_session_start(
                {"event": "SessionStart", "conversationId": "c-no-orig", "workspacePaths": [str(ws)]}
            )
            self.assertNotIn("Model Advisory:", res_no_orig["injectSteps"][0]["systemMessage"]["systemMessage"])

            # Swarm name pre-validation
            err_long = validate_swarm_add_args({"action": "add", "name": "this_worker_name_is_way_too_long_123"})
            self.assertIsNotNone(err_long)
            self.assertEqual(err_long["decision"], "deny")
            self.assertIn("Try '", err_long["reason"])
            self.assertIsNone(validate_swarm_add_args({"action": "add", "name": "worker-1"}))
            self.assertEqual(validate_swarm_add_args({"action": "add", "name": "worker-1\n"})["decision"], "deny")
            err_disp = _dispatch_non_shell_tool("swarm", {"action": "add", "name": "BadName!"}, {}, ws, "cid-1")
            self.assertEqual(err_disp["decision"], "deny")

    def test_litert_multimodal_attachments_and_backends(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            model_dir = home / ".litert-lm" / "models" / "gemma4-26b"
            model_dir.mkdir(parents=True)
            (model_dir / "model.litertlm").write_bytes(b"stub")
            img = root / "frame.png"
            aud = root / "clip.wav"
            img.write_bytes(b"png")
            aud.write_bytes(b"wav")

            seen_cmds: list[list[str]] = []

            def _fake_run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
                seen_cmds.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, stdout='{"ok": true}', stderr="")

            with mock.patch("harness.llm.litert.shutil.which", return_value="/usr/bin/litert-lm"), \
                 mock.patch("harness.llm.litert.subprocess.run", side_effect=_fake_run):
                res = run_local_gemma_json(
                    "Describe media",
                    home_dir=home,
                    prefer_backend="auto",
                    probe_http=False,
                    attachments=[img, aud],
                    vision_backend="gpu",
                    audio_backend="cpu",
                )
            self.assertTrue(res.ok)
            self.assertEqual(res.backend, "litert")
            self.assertEqual(len(seen_cmds), 1)
            cmd = seen_cmds[0]
            self.assertIn("--vision-backend", cmd)
            self.assertIn("gpu", cmd)
            self.assertIn("--audio-backend", cmd)
            self.assertIn("cpu", cmd)
            self.assertEqual(cmd.count("--attachment"), 2)

            with self.assertRaises(ValueError):
                run_local_gemma_json("x", home_dir=home, vision_backend="tpu", probe_http=False)

            # Attachments in auto mode with explicit llm_client route to ready LiteRT (never calling llm_client)
            fake_llm = mock.MagicMock()
            with mock.patch("harness.llm.litert.shutil.which", return_value="/usr/bin/litert-lm"), \
                 mock.patch("harness.llm.litert.subprocess.run", side_effect=_fake_run):
                res_auto_att = run_local_gemma_json(
                    "Describe media",
                    home_dir=home,
                    prefer_backend="auto",
                    probe_http=False,
                    llm_client=fake_llm,
                    attachments=[img],
                )
            self.assertTrue(res_auto_att.ok)
            self.assertEqual(res_auto_att.backend, "litert")
            fake_llm.chat_completion.assert_not_called()

            # Missing LiteRT with attachments must NOT silently fall back to text-only local_openai/gemini_api
            with mock.patch.dict(os.environ, {"AGYIS_LITERT_MODEL_PATH": ""}), \
                 mock.patch("harness.llm.litert.shutil.which", return_value=None):
                res_no_fb = run_local_gemma_json(
                    "Describe media",
                    home_dir=root / "empty_home",
                    prefer_backend="auto",
                    probe_http=False,
                    llm_client=fake_llm,
                    attachments=[img],
                )
            self.assertFalse(res_no_fb.ok)
            self.assertEqual(res_no_fb.backend, "heuristic")
            self.assertIn("LiteRT runtime is not installed", res_no_fb.error)
            fake_llm.chat_completion.assert_not_called()

            # Missing probe_http defaults to False when attachments are provided (no unnecessary HTTP probe)
            with mock.patch(
                "harness.llm.litert.detect_local_gemma_runtime",
                return_value={"litert_ready": False, "litert_cli": False, "local_openai_ready": False},
            ) as mock_detect:
                res_probe_check = run_local_gemma_json(
                    "Describe media",
                    home_dir=root / "empty_home",
                    prefer_backend="auto",
                    attachments=[img],
                )
            self.assertFalse(res_probe_check.ok)
            self.assertEqual(mock_detect.call_args.kwargs.get("probe_http"), False)

            res_bad_be = run_local_gemma_json(
                "Describe media",
                home_dir=home,
                prefer_backend="local_openai",
                probe_http=False,
                attachments=[img],
            )
            self.assertFalse(res_bad_be.ok)
            self.assertIn("does not support", res_bad_be.error)


if __name__ == "__main__":
    unittest.main()
