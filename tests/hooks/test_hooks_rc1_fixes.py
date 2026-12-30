# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic Regression Suite for Wave 1 RC1 Fixes (#170 #2/#3, Gate 2, and 2.39.0 Parity).
Sub-second benchmark invariant: <1.0s under complete isolation.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from harness.hooks.drift_auditor import _is_mutating_shell_command
from harness.hooks.drift_guards import check_plan_mode_lock
from harness.hooks.fence_classifiers import (
    check_has_mutable_code,
    is_code_file,
    is_commit_or_pr_command,
)
from harness.hooks.fence_dispatch import _classify_dispatched_subagents, _evaluate_orchestrator_stop
from harness.hooks.fence_gates import evaluate_commit_gate, evaluate_stop
from harness.hooks.fence_gates_steps import _check_staged_commit_mutation, is_merge_in_progress
from harness.hooks.fence_state import load_state, record_edit, record_verification, save_state
from harness.hooks.fence_tasks_sync import _collect_transcript_commands, _find_shell_mutation_target
from harness.hooks.output_compactor_hook import (
    DIFF_MAX_OUTPUT_CHARS,
    MAX_OUTPUT_CHARS,
    compact_output,
)
from harness.hooks.role_pinning import (
    check_pillar_1_intent,
    classify_agent_role_details,
    save_sticky_role_state,
)
from harness.subagents.tool_registry import (
    BUILTIN_SUBAGENT_TYPES,
    CANONICAL_PLATFORM_TOOLS,
    LAZY_MCP_TOOLS,
    MAX_AGENT_TOOLS,
)
from harness.subagents.verdict import AuditVerdict, generate_audit_verdict, validate_audit_verdict
from harness.trajectory import ROLE_DEEP_EXECUTION, ROLE_FLIGHT_DIRECTOR, ROLE_FORENSIC_AUDITOR


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_git_repo(repo: Path) -> None:
    _git(repo, "init")
    _git(repo, "config", "user.email", "rc1@example.com")
    _git(repo, "config", "user.name", "RC1 Tester")
    (repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(repo, "add", "app.py", "README.md")
    _git(repo, "commit", "-m", "init")


class TestCleanTreeGate2AndVerdictBinding(unittest.TestCase):
    """Tests commit-bound stale verdict acceptance, clean-tree Gate 2, and merge/d.ts exemptions."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.state_dir = self.root / "state"
        self.state_dir.mkdir()
        _init_git_repo(self.repo)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_verdict_commit_binding_allows_stale_pass_on_clean_matching_head(self) -> None:
        verdict = generate_audit_verdict(
            workspace_dir=self.repo,
            task_id="RC1-BIND",
            verdict="PASS",
            test_suite_result={"exit_code": 0, "total_tests": 10, "passed_tests": 10, "failed_tests": 0},
        )
        self.assertIsNotNone(verdict.head_sha)
        self.assertIsNotNone(verdict.tree_hash)
        roundtrip = AuditVerdict.from_dict(verdict.to_dict(), path=verdict.path)
        self.assertEqual(roundtrip.head_sha, verdict.head_sha)
        self.assertEqual(roundtrip.tree_hash, verdict.tree_hash)

        # Age verdict beyond 3600s; clean tree matching HEAD/tree_hash still passes
        data = verdict.to_dict()
        data["timestamp"] = (datetime.now(timezone.utc) - timedelta(hours=4)).isoformat()
        assert verdict.path is not None
        verdict.path.write_text(json.dumps(data, indent=2), encoding="utf-8")

        ok, reason, _ = validate_audit_verdict(self.repo, max_age_seconds=3600)
        self.assertTrue(ok, f"Expected clean matching commit to accept aged verdict, got: {reason}")

        # Dirty working tree rejects aged verdict
        (self.repo / "app.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
        bad_dirty, dirty_reason, _ = validate_audit_verdict(self.repo, max_age_seconds=3600)
        self.assertFalse(bad_dirty)
        self.assertIn("stale", dirty_reason or "")

        # New commit on HEAD also rejects aged verdict
        _git(self.repo, "add", "app.py")
        _git(self.repo, "commit", "-m", "second")
        bad_moved, moved_reason, _ = validate_audit_verdict(self.repo, max_age_seconds=3600)
        self.assertFalse(bad_moved)
        self.assertIn("stale", moved_reason or "")

    def test_orchestrator_stop_reconciles_stale_dirty_on_clean_git_repo(self) -> None:
        cid = "11111111-1111-4111-8111-000000000101"
        brain_dir = self.root / "brain"
        plan_dir = brain_dir / cid / ".system_generated" / "swarm"
        plan_dir.mkdir(parents=True)
        (plan_dir / "plan.json").write_text(json.dumps({"tasks": [{"id": "t1"}]}), encoding="utf-8")

        record_edit("app.py", conv_id=cid, state_dir=self.state_dir, cwd=self.repo)
        st = load_state(conv_id=cid, state_dir=self.state_dir)
        self.assertTrue(st["code_dirty"])

        payload = {
            "conversationId": cid,
            "role": "coordinator",
            "brainDirectory": str(brain_dir / cid),
        }
        # Repo is actually clean on HEAD -> evaluate_stop reconciles stale code_dirty before Gate 2
        res_stop = evaluate_stop(
            conv_id=cid,
            state_dir=self.state_dir,
            cwd=self.repo,
            brain_dir=brain_dir / cid,
            payload=payload,
        )
        self.assertEqual(res_stop, {"decision": "allow"})
        self.assertFalse(load_state(conv_id=cid, state_dir=self.state_dir)["code_dirty"])

        # Direct _evaluate_orchestrator_stop call also reconciles stale flags
        st_dirty = load_state(conv_id=cid, state_dir=self.state_dir)
        st_dirty["code_dirty"] = True
        st_dirty["spec_dirty"] = True
        save_state(st_dirty, conv_id=cid, state_dir=self.state_dir)
        res_direct = _evaluate_orchestrator_stop(
            st_dirty,
            self.repo,
            cid,
            self.state_dir,
            brain_dir / cid,
            payload,
        )
        self.assertEqual(res_direct, {"decision": "allow"})

    def test_worker_stop_still_blocks_on_clean_git_repo(self) -> None:
        cid = "11111111-1111-4111-8111-000000000103"
        record_edit("app.py", conv_id=cid, state_dir=self.state_dir, cwd=self.repo)
        res = evaluate_stop(
            conv_id=cid,
            state_dir=self.state_dir,
            cwd=self.repo,
            payload={"conversationId": cid, "role": "builder"},
        )
        self.assertEqual(res.get("decision"), "continue")
        self.assertIn("app.py", res.get("reason", ""))
        self.assertTrue(load_state(conv_id=cid, state_dir=self.state_dir)["code_dirty"])

    def test_clean_head_reconciles_session_modified_files_for_non_code_commit(self) -> None:
        cid = "11111111-1111-4111-8111-000000000102"
        record_edit("app.py", conv_id=cid, state_dir=self.state_dir, cwd=self.repo)
        # Clean pkg/full pass on clean HEAD clears session_modified_files even without mutation_verified
        record_verification(success=True, tier="full", conv_id=cid, state_dir=self.state_dir)
        self.assertEqual(load_state(conv_id=cid, state_dir=self.state_dir)["session_modified_files"], [])

        # Even if session_modified_files remained from a prior turn (before commit), clean git HEAD
        # allows a non-code README commit when code on HEAD is clean
        st = load_state(conv_id=cid, state_dir=self.state_dir)
        st["session_modified_files"] = ["app.py"]
        st["verified_tier"] = None
        save_state(st, conv_id=cid, state_dir=self.state_dir)
        (self.repo / "README.md").write_text("# Updated Docs\n", encoding="utf-8")
        _git(self.repo, "add", "README.md")

        gate = evaluate_commit_gate(
            st,
            effective_cwd=self.repo,
            cmd="git commit -m 'docs: update readme'",
            state_dir=self.state_dir,
        )
        self.assertIsNone(gate)

    def test_ambient_dts_and_merge_head_skip_mutation_blocking(self) -> None:
        (self.repo / ".agyis").mkdir(parents=True, exist_ok=True)
        (self.repo / ".agyis" / "config.json").write_text("{}\n", encoding="utf-8")
        for decl in ("types/global.d.ts", "src/env.d.mts", "lib/mod.d.cts"):
            self.assertFalse(is_code_file(decl), f"Expected ambient declaration excluded: {decl}")
        self.assertFalse(check_has_mutable_code(["types/global.d.ts", "src/env.d.mts"], cwd=self.repo))

        # Staged ambient .d.ts only skips staged mutation blocking
        dts_file = self.repo / "ambient.d.ts"
        dts_file.write_text("declare module 'x' { export const y: number; }\n", encoding="utf-8")
        _git(self.repo, "add", "ambient.d.ts")
        has_staged, deny = _check_staged_commit_mutation(self.repo, {"mutation_verified": False}, self.state_dir)
        self.assertTrue(has_staged)
        self.assertIsNone(deny)

        # MERGE_HEAD skips staged mutation blocking even for mutable .py files
        (self.repo / "app.py").write_text("def add(a, b):\n    return a * b\n", encoding="utf-8")
        _git(self.repo, "add", "app.py")
        head_sha = _git(self.repo, "rev-parse", "HEAD")
        merge_head = self.repo / ".git" / "MERGE_HEAD"
        merge_head.write_text(head_sha + "\n", encoding="utf-8")
        self.assertTrue(is_merge_in_progress(self.repo))
        has_staged_m, deny_m = _check_staged_commit_mutation(self.repo, {"mutation_verified": False}, self.state_dir)
        self.assertTrue(has_staged_m)
        self.assertIsNone(deny_m)


class TestRolePinningAndShellGuardFixes(unittest.TestCase):
    """Tests root auditor pinning prevention, quote-aware shell guard, and commit regex."""

    def test_pillar1_and_sticky_prevent_root_forensic_auditor_hijack(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brain = root / "brain"
            ws = root / "ws"
            ws.mkdir()
            cid_root = "22222222-2222-4222-8222-000000000201"
            sdir = brain / cid_root / ".agyis"
            sdir.mkdir(parents=True)

            with patch.dict(os.environ, {"ANTIGRAVITY_BRAIN_DIR": str(brain), "HOME": str(root), "USERPROFILE": str(root)}, clear=True):
                # Root prompt with review/RCA keywords must not pin ROLE_FORENSIC_AUDITOR
                p1_review = check_pillar_1_intent(
                    {"conversationId": cid_root, "prompt": "Perform code review and root cause analysis (RCA)"},
                    conversation_id=cid_root,
                )
                self.assertNotEqual(p1_review, ROLE_FORENSIC_AUDITOR)

                p1_fix = check_pillar_1_intent(
                    {"conversationId": cid_root, "prompt": "Run RCA on this bug and fix it"},
                    conversation_id=cid_root,
                )
                self.assertIsNone(p1_fix)
                p1_explicit = check_pillar_1_intent(
                    {"conversationId": cid_root, "prompt": "[AGYIS-ROLE: builder] Run RCA on this bug and fix it"},
                    conversation_id=cid_root,
                )
                self.assertEqual(p1_explicit, ROLE_DEEP_EXECUTION)

                # Stale/inherited sticky ROLE_FORENSIC_AUDITOR on root is invalidated across compaction,
                # delegation, and normal non-explicit turns
                save_sticky_role_state(
                    sdir,
                    {
                        "conversation_id": cid_root,
                        "checkpoint": 0,
                        "role": ROLE_FORENSIC_AUDITOR,
                        "source": "pillar_1",
                        "is_fallback": False,
                    },
                )
                role_norm, _ = classify_agent_role_details(
                    {"conversationId": cid_root, "prompt": "Continue working"},
                    workspace_dir=ws,
                )
                self.assertEqual(role_norm, ROLE_FLIGHT_DIRECTOR)

                save_sticky_role_state(
                    sdir,
                    {
                        "conversation_id": cid_root,
                        "checkpoint": 0,
                        "role": ROLE_FORENSIC_AUDITOR,
                        "source": "explicit",
                        "has_delegated": True,
                        "is_fallback": False,
                    },
                )
                role_comp, _ = classify_agent_role_details(
                    {"conversationId": cid_root, "prompt": "Resume after compaction"},
                    workspace_dir=ws,
                    is_post_compaction=True,
                )
                self.assertEqual(role_comp, ROLE_FLIGHT_DIRECTOR)

                # Child subagent with [AGYIS-ROLE: auditor] remains unaffected
                cid_child = "22222222-2222-4222-8222-000000000202"
                role_child, meta_child = classify_agent_role_details(
                    {
                        "conversationId": cid_child,
                        "parentConversationId": cid_root,
                        "typeName": "self",
                        "prompt": "[AGYIS-ROLE: auditor] Verify diff",
                    },
                    workspace_dir=ws,
                )
                self.assertEqual(role_child, ROLE_FORENSIC_AUDITOR)
                self.assertTrue(meta_child["is_child"])

    def test_shell_guard_handles_devnull_quotes_and_arrow_operators(self) -> None:
        safe_cmds = [
            "ls 2>/dev/null",
            "ls >/dev/null",
            "cat 0>/dev/null",
            "pytest tests/ &>/dev/null",
            "cat </dev/null",
            "{ git status 2>/dev/null; }",
            "(ls &>/dev/null | head -n 5)",
            'bash -c "git status 2>/dev/null"',
            "bash -c $'echo \\'ok\\' >/dev/null'",
            "rg 'foo->bar' harness/",
            "python3 -c 'print(a->b, x >= 1, y => z)'",
            "echo x >= 1 && echo foo->bar && echo foo=>bar",
        ]
        for cmd in safe_cmds:
            with self.subTest(cmd=cmd):
                self.assertFalse(_is_mutating_shell_command(cmd))
                self.assertIsNone(_find_shell_mutation_target(cmd))

        mutating_cmds = [
            "echo bad > harness/foo.py",
            'echo bad >> "harness/bar.py"',
            "bash -c $'echo \\'x\\' > harness/baz.py'",
        ]
        for cmd in mutating_cmds:
            with self.subTest(cmd=cmd):
                self.assertTrue(_is_mutating_shell_command(cmd))
        self.assertEqual(_find_shell_mutation_target("echo bad > harness/foo.py"), "harness/foo.py")
        self.assertIsNone(_find_shell_mutation_target("rg 'foo->bar.py' harness/ 2>/dev/null"))

    def test_commit_or_pr_command_ignores_quoted_arguments(self) -> None:
        self.assertFalse(is_commit_or_pr_command('echo "git commit -m test"'))
        self.assertFalse(is_commit_or_pr_command("gh issue comment 170 -b 'please run git push and gh pr create'"))
        self.assertFalse(is_commit_or_pr_command("printf '%s' $'git commit\\'s note'"))
        self.assertTrue(is_commit_or_pr_command("git commit -m 'fix: real commit'"))
        self.assertTrue(is_commit_or_pr_command("git push origin main"))
        self.assertTrue(is_commit_or_pr_command("gh pr create --title 'RC1'"))


class TestCompactorAnd239ParityFixes(unittest.TestCase):
    """Tests compactor line-snapping, diff threshold, static-line skip, and 2.39.0 parity."""

    def test_compactor_snaps_lines_raises_diff_threshold_and_skips_static_errors(self) -> None:
        # 1. Line-boundary snapping: '- \'!e2e/**\'' must never be cut mid-line
        lines = [f"item_{i:03d}: " + ("a" * 35) for i in range(12)]
        lines.append("- '!e2e/**'")
        lines.extend(f"tail_{i:03d}: " + ("b" * 35) for i in range(40))
        text = "\n".join(lines)
        self.assertGreater(len(text), MAX_OUTPUT_CHARS)
        compacted = compact_output(text, exit_code=0)
        head_section = compacted.split("\n\n[... AGYIS Compactor:")[0]
        tail_section = compacted.split("characters truncated ...]\n\n")[-1]
        for line in head_section.splitlines() + tail_section.splitlines():
            self.assertIn(line, lines, f"Sliced line detected: {line!r}")

        # 2. Unified diff threshold: 4KB diff is preserved verbatim; >8KB diff compacts cleanly
        diff_body = "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1,5 +1,5 @@\n"
        diff_4k = diff_body + ("+    value = 12345\n" * 240)
        self.assertGreater(len(diff_4k), MAX_OUTPUT_CHARS)
        self.assertLess(len(diff_4k), DIFF_MAX_OUTPUT_CHARS)
        self.assertEqual(compact_output(diff_4k, exit_code=0), diff_4k)

        diff_10k = (
            diff_body
            + ("+    x = 1\n" * 300)
            + "+    raise ValueError('static diff error')\n"
            + "-    logger.error('static failed line')\n"
            + "- '!e2e/**' # failed\n"
            + "## Error Handling\n"
            + "> Note: failure mode\n"
            + 'error_msg: "failed to parse"\n'
            + 'echo "::error::Version mismatch"\n'
            + ("+    y = 2\n" * 600)
        )
        self.assertGreater(len(diff_10k), DIFF_MAX_OUTPUT_CHARS)
        comp_diff = compact_output(diff_10k, exit_code=0)
        self.assertLess(len(comp_diff), len(diff_10k))
        self.assertNotIn("diagnostic lines preserved", comp_diff)
        self.assertNotIn("static diff error", comp_diff)
        self.assertNotIn("Version mismatch", comp_diff)

        # Real runtime error in non-static CLI output is still preserved
        cli_log = (
            ("header line\n" * 80)
            + "ERROR: real runtime failure detected\n"
            + "- '!e2e/**' # failed bullet\n"
            + ("footer line\n" * 160)
        )
        comp_cli = compact_output(cli_log, exit_code=0)
        self.assertIn("ERROR: real runtime failure detected", comp_cli)
        self.assertNotIn("- '!e2e/**' # failed bullet", comp_cli)

    def test_unified_diff_detection_single_marker_variants(self) -> None:
        # Headerless unified diff with ---/+++ and @@ hunk (no 'diff --git') -> 8KB threshold
        headerless_diff = (
            "--- a/src/foo.ts\n+++ b/src/foo.ts\n@@ -1,2 +1,2 @@\n"
            + ("+export const item = 42;\n" * 150)
        )
        self.assertGreater(len(headerless_diff), 3000)
        self.assertLess(len(headerless_diff), DIFF_MAX_OUTPUT_CHARS)
        self.assertEqual(compact_output(headerless_diff, exit_code=0), headerless_diff)

        # Pair-only diff header (---/+++ without @@ or 'diff --git') -> 8KB threshold
        pair_only_diff = (
            "--- a/src/bar.ts\n+++ b/src/bar.ts\n"
            + ("+export const pairOnly = true;\n" * 120)
        )
        self.assertGreater(len(pair_only_diff), 3000)
        self.assertLess(len(pair_only_diff), DIFF_MAX_OUTPUT_CHARS)
        self.assertEqual(compact_output(pair_only_diff, exit_code=0), pair_only_diff)

        # Binary git diff with 'diff --git' only (no ---/+++ pair) -> 8KB threshold
        binary_diff = (
            "diff --git a/bin.dat b/bin.dat\nGIT binary patch\nliteral 2048\n"
            + ("zcmV+b0{{R300000\n" * 200)
        )
        self.assertGreater(len(binary_diff), 3000)
        self.assertLess(len(binary_diff), DIFF_MAX_OUTPUT_CHARS)
        self.assertEqual(compact_output(binary_diff, exit_code=0), binary_diff)

        # Normal non-diff 3,500-char stdout still compacts at MAX_OUTPUT_CHARS (2048)
        plain_stdout = ("plain log line: status ok\n" * 140)[:3500]
        self.assertGreater(len(plain_stdout), MAX_OUTPUT_CHARS)
        compacted_plain = compact_output(plain_stdout, exit_code=0)
        self.assertLess(len(compacted_plain), len(plain_stdout))
        self.assertIn("[... AGYIS Compactor:", compacted_plain)

    def test_239_plan_tasks_threads_tool_registry_and_ide_plan_lock(self) -> None:
        # 1. plan.json tasks/threads detection in _classify_dispatched_subagents
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            ws.mkdir()
            brain = root / "brain"
            for key in ("tasks", "threads"):
                cid = f"33333333-3333-4333-8333-{key:0>12}"[:36]
                pdir = brain / cid / ".system_generated" / "swarm"
                pdir.mkdir(parents=True, exist_ok=True)
                (pdir / "plan.json").write_text(json.dumps({key: [{"id": "item-1"}]}), encoding="utf-8")
                mode = _classify_dispatched_subagents(ws, {"conversationId": cid}, conv_id=cid, brain_dir=brain)
                self.assertEqual(mode, "native", f"Expected plan.json '{key}' to classify as native")

        # 2. tool_registry 2.39.0 constants
        self.assertLessEqual(len(CANONICAL_PLATFORM_TOOLS), MAX_AGENT_TOOLS)
        self.assertEqual(set(LAZY_MCP_TOOLS), {"call_mcp_tool", "list_resources", "read_resource"})
        self.assertIn("image-generator", BUILTIN_SUBAGENT_TYPES)

        # 3. check_plan_mode_lock skips IDE sessions so they do not prompt for exit_plan_mode
        ide_payload = {
            "mode": "plan",
            "client_surface": "ide",
            "toolCall": {"name": "edit_file", "args": {"Path": "harness/core.py"}},
        }
        self.assertIsNone(check_plan_mode_lock(ide_payload))

        with patch.dict(os.environ, {"ANTIGRAVITY_CLIENT_SURFACE": "ide"}):
            self.assertIsNone(
                check_plan_mode_lock({"mode": "plan", "toolCall": {"name": "edit_file", "args": {"Path": "harness/core.py"}}})
            )

        cli_payload = {
            "mode": "plan",
            "client_surface": "cli",
            "toolCall": {"name": "edit_file", "args": {"Path": "harness/core.py"}},
        }
        cli_block = check_plan_mode_lock(cli_payload)
        self.assertIsNotNone(cli_block)
        assert cli_block is not None
        self.assertEqual(cli_block["decision"], "deny")

    def test_shell_mutation_and_transcript_artifact_exemptions(self) -> None:
        """Covers _find_shell_mutation_target and _collect_transcript_commands artifact vs code branches."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_home = root / "home"
            proj = root / "proj"
            proj.mkdir(parents=True)
            widget = fake_home / ".gemini" / "antigravity" / "brain" / "cid-1" / "widget.html"
            widget.parent.mkdir(parents=True, exist_ok=True)

            # _find_shell_mutation_target: brain HTML (non-/tmp paths too) and /tmp/foo.py are exempt; src/app.html mutates
            self.assertIsNone(_find_shell_mutation_target(f"echo '<h1>hi</h1>' > {widget}", cwd=fake_home))
            self.assertIsNone(_find_shell_mutation_target("echo '<h1>hi</h1>' > .gemini/antigravity/brain/cid-1/widget.html", cwd=fake_home))
            self.assertIsNone(_find_shell_mutation_target("echo '<h1>hi</h1>' > /var/home/u/.gemini/antigravity/brain/cid-1/widget.html", cwd=proj))
            self.assertIsNone(_find_shell_mutation_target("echo 'x = 1' > /tmp/oneoff.py", cwd=proj))
            self.assertIsNone(_find_shell_mutation_target("echo 'x = 1' > /tmp/oneoff.py", cwd=Path("/tmp")))
            self.assertEqual(_find_shell_mutation_target("echo '<div>app</div>' > src/app.html", cwd=proj), "src/app.html")

            # _collect_transcript_commands: write_file code vs brain artifact vs missing path args
            idx_code, _, _ = _collect_transcript_commands(
                [{"step_index": 0, "type": "GENERIC", "toolCall": {"name": "write_file", "args": {"Path": "src/app.py"}}}],
                effective_cwd=proj,
            )
            self.assertEqual(idx_code, 0)

            idx_art, _, _ = _collect_transcript_commands(
                [{"step_index": 0, "type": "GENERIC", "toolCall": {"name": "write_file", "args": {"Path": str(widget)}}}],
                effective_cwd=fake_home,
            )
            self.assertEqual(idx_art, -1)

            idx_noarg, _, _ = _collect_transcript_commands(
                [{"step_index": 0, "type": "GENERIC", "toolCall": {"name": "write_file", "args": {}}}],
                effective_cwd=proj,
            )
            self.assertEqual(idx_noarg, 0)

            # _collect_transcript_commands: mutating shell vs non-mutating shell vs empty command
            idx_sh_mut, cmds_mut, _ = _collect_transcript_commands(
                [{"step_index": 0, "type": "GENERIC", "toolCall": {"name": "run_command", "args": {"CommandLine": "echo 'x=1' > src/app.py"}}}],
                effective_cwd=proj,
            )
            self.assertEqual(idx_sh_mut, 0)
            self.assertEqual(len(cmds_mut), 1)

            idx_sh_art, _, _ = _collect_transcript_commands(
                [{"step_index": 0, "type": "GENERIC", "toolCall": {"name": "run_command", "args": {"CommandLine": f"echo '<h1>hi</h1>' > {widget}"}}}],
                effective_cwd=fake_home,
            )
            self.assertEqual(idx_sh_art, -1)

            idx_sh_test, cmds_test, _ = _collect_transcript_commands(
                [{"step_index": 0, "type": "GENERIC", "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest"}}}],
                effective_cwd=proj,
            )
            self.assertEqual(idx_sh_test, -1)
            self.assertEqual(len(cmds_test), 1)

            idx_sh_empty, cmds_empty, _ = _collect_transcript_commands(
                [{"step_index": 0, "type": "GENERIC", "toolCall": {"name": "run_command", "args": {"CommandLine": ""}}}],
                effective_cwd=proj,
            )
            self.assertEqual(idx_sh_empty, -1)
            self.assertEqual(len(cmds_empty), 1)


if __name__ == "__main__":
    unittest.main()
