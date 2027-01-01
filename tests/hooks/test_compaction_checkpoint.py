# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic unit and benchmark tests for Automated Pre-Compaction Checkpoint Generator (ADR-031 / Issue #77).
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

import pytest

from harness.trajectory.compaction_checkpoint import (
    ArtifactLink,
    CheckpointResult,
    GitState,
    PlanState,
    PlanStatus,
    SubagentEntry,
    SubagentState,
    assemble_compaction_checkpoint,
    collect_active_artifacts,
    collect_active_subagents,
    generate_compaction_checkpoint,
    inspect_git_state,
    parse_implementation_plan,
    prune_stale_checkpoints,
    resolve_checkpoint_retention,
)


from tests.helpers.env import clean_harness_env

pytestmark = pytest.mark.unit


class TestCompactionCheckpoint(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.ws = Path(self.temp_dir.name)
        iso_home = self.ws / "_isolated_home"
        iso_brain = iso_home / ".gemini" / "antigravity" / "brain"
        iso_brain.mkdir(parents=True, exist_ok=True)
        self.enterContext(
            clean_harness_env(
                {
                    "HOME": str(iso_home),
                    "AGYIS_APP_DATA_DIR": str(iso_brain.parent),
                    "ANTIGRAVITY_APP_DATA_DIR": str(iso_brain.parent),
                    "AGYIS_BRAIN_DIR": str(iso_brain),
                    "ANTIGRAVITY_BRAIN_DIR": str(iso_brain),
                    "GEMINI_BRAIN_DIR": str(iso_brain),
                    "AGYIS_HARNESS_STATE_DIR": str(self.ws / "_isolated_state"),
                }
            )
        )
        self._git_patcher = patch(
            "harness.trajectory.compaction_checkpoint.subprocess.run",
            return_value=MagicMock(returncode=128, stdout="", stderr="not a git repository"),
        )
        self._mock_git_run = self._git_patcher.start()

    def tearDown(self) -> None:
        self._git_patcher.stop()
        self.temp_dir.cleanup()

    def test_delivery_exports(self) -> None:
        """Assert all required classes, aliases, and functions are exported in harness.trajectory.compaction_checkpoint."""
        self.assertIs(SubagentState, SubagentEntry)
        self.assertIs(PlanState, PlanStatus)
        self.assertTrue(callable(inspect_git_state))
        self.assertTrue(callable(collect_active_subagents))
        self.assertTrue(callable(collect_active_artifacts))
        self.assertTrue(callable(parse_implementation_plan))
        self.assertTrue(callable(generate_compaction_checkpoint))
        self.assertTrue(callable(assemble_compaction_checkpoint))
        self.assertTrue(callable(prune_stale_checkpoints))
        self.assertTrue(callable(resolve_checkpoint_retention))

    def test_parse_plan_with_explicit_path(self) -> None:
        """Parse implementation plan by providing an explicit plan path."""
        custom_plan = self.ws / "docs" / "custom_plan.md"
        custom_plan.parent.mkdir(parents=True, exist_ok=True)
        custom_plan.write_text(
            "# Custom Engine Plan\n\n"
            "### Phase 1: Engine Core\n"
            "- [x] Design dataclasses\n"
            "- [x] Implement inspect_git_state\n\n"
            "### Phase 2: CLI Integration\n"
            "- [x] Add flag\n"
            "- [ ] Wire command\n\n"
            "### Phase 3: Documentation\n"
            "- [ ] Write release notes\n",
            encoding="utf-8",
        )

        status = parse_implementation_plan(self.ws, plan_path=custom_plan)
        self.assertEqual(status.plan_title, "Custom Engine Plan")
        self.assertEqual(status.total_tasks, 5)
        self.assertEqual(status.completed_tasks, 3)
        self.assertEqual(status.pending_tasks, 2)
        self.assertEqual(status.current_phase, "Phase 2: CLI Integration")
        self.assertEqual(status.next_pending_phase, "Phase 2: CLI Integration")
        self.assertEqual(status.next_pending_task, "Wire command")
        self.assertEqual(len(status.phases_summary), 3)
        self.assertEqual(status.phases_summary[0]["status"], "COMPLETED")
        self.assertEqual(status.phases_summary[1]["status"], "IN_PROGRESS")
        self.assertEqual(status.phases_summary[2]["status"], "PENDING")

    def test_parse_plan_candidate_discovery(self) -> None:
        """Verify candidate discovery picks active in-flight plan over completed plan."""
        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)

        plan_active = art_dir / "implementation_plan_active.md"
        plan_active.write_text(
            "# Active Plan\n\n"
            "## Phase 1: Core\n"
            "- [ ] Implement checkpoint\n",
            encoding="utf-8",
        )

        plan_generic = art_dir / "implementation_plan_completed.md"
        plan_generic.write_text(
            "# Generic Plan\n\n"
            "## Phase 1: Other\n"
            "- [x] Done\n",
            encoding="utf-8",
        )

        status = parse_implementation_plan(self.ws)
        self.assertEqual(status.plan_title, "Active Plan")
        self.assertEqual(status.total_tasks, 1)
        self.assertEqual(status.completed_tasks, 0)
        self.assertEqual(status.pending_tasks, 1)
        self.assertEqual(status.next_pending_task, "Implement checkpoint")

    def test_parse_plan_fallback_without_phases(self) -> None:
        """Parse plan that contains tasks without markdown phase headers."""
        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        plan_file = art_dir / "plan.md"
        plan_file.write_text(
            "# Flat Task List\n\n"
            "- [x] First step done\n"
            "- [ ] Second step pending\n"
            "- [ ] Third step pending\n",
            encoding="utf-8",
        )

        status = parse_implementation_plan(self.ws)
        self.assertEqual(status.plan_title, "Flat Task List")
        self.assertEqual(status.total_tasks, 3)
        self.assertEqual(status.completed_tasks, 1)
        self.assertEqual(status.pending_tasks, 2)
        self.assertEqual(status.next_pending_task, "Second step pending")

    def test_parse_plan_nonexistent(self) -> None:
        """Nonexistent plan returns empty PlanStatus without error."""
        status = parse_implementation_plan(self.ws)
        self.assertIsNone(status.plan_path)
        self.assertEqual(status.total_tasks, 0)
        self.assertEqual(status.completed_tasks, 0)
        self.assertEqual(status.pending_tasks, 0)
        self.assertIsNone(status.next_pending_task)

    def test_collect_active_artifacts(self) -> None:
        """Collect markdown artifacts and extract headers and sizes."""
        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)

        (art_dir / "report_1.md").write_text("# Executive Audit Report\n\nDetails...", encoding="utf-8")
        (art_dir / "spec_2.md").write_text("No header here\nJust text", encoding="utf-8")
        (art_dir / "ignored.json").write_text("{}", encoding="utf-8")

        artifacts = collect_active_artifacts(self.ws)
        self.assertEqual(len(artifacts), 2)
        by_name = {a.filename: a for a in artifacts}
        self.assertIn("report_1.md", by_name)
        self.assertEqual(by_name["report_1.md"].title, "Executive Audit Report")
        self.assertGreater(by_name["report_1.md"].size_bytes, 0)

        self.assertIn("spec_2.md", by_name)
        self.assertEqual(by_name["spec_2.md"].title, "Spec 2")

    def test_collect_active_artifacts_with_brain_dir_and_deduplication(self) -> None:
        """Collect artifacts from both workspace and brain_dir with mtime deduplication."""
        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        brain_dir = self.ws / "mock_brain"
        brain_dir.mkdir(parents=True, exist_ok=True)

        # Artifact in workspace (older)
        ws_report = art_dir / "report.md"
        ws_report.write_text("# Workspace Old Report\nOld info", encoding="utf-8")
        os.utime(ws_report, (time.time() - 100, time.time() - 100))

        # Duplicate filename in brain_dir (newer)
        brain_report = brain_dir / "report.md"
        brain_report.write_text("# Brain New Report\nNew info", encoding="utf-8")
        os.utime(brain_report, (time.time() - 10, time.time() - 10))

        # Distinct artifact in brain_dir
        brain_only = brain_dir / "brain_spec.md"
        brain_only.write_text("# Brain Unique Spec\nUnique", encoding="utf-8")

        artifacts = collect_active_artifacts(self.ws, brain_dir=brain_dir)
        by_name = {a.filename: a for a in artifacts}

        # Deduplication check: only one report.md and it picked the newer one from brain_dir
        self.assertEqual(len(artifacts), 2)
        self.assertIn("report.md", by_name)
        self.assertEqual(by_name["report.md"].title, "Brain New Report")
        self.assertIn("brain_spec.md", by_name)
        self.assertEqual(by_name["brain_spec.md"].title, "Brain Unique Spec")

    def test_generate_compaction_checkpoint_with_brain_dir_and_multi_plan(self) -> None:
        """Verify checkpoint generation selects active in-flight plan from brain_dir over completed workspace plan."""
        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)

        # Stale completed plan in workspace
        ws_plan = art_dir / "implementation_plan_issue_77.md"
        ws_plan.write_text(
            "# Issue 77 Plan (Completed)\n\n"
            "## Phase 1: Done\n"
            "- [x] All tasks completed\n",
            encoding="utf-8",
        )

        # Active plan in brain_dir
        brain_dir = self.ws / "mock_brain" / "active-session-123"
        brain_dir.mkdir(parents=True, exist_ok=True)
        brain_plan = brain_dir / "implementation_plan_issue_94.md"
        brain_plan.write_text(
            "# Issue 94 Active Plan\n\n"
            "## Phase 1: Core Engine\n"
            "- [x] Step 1\n"
            "- [ ] Step 2 In Progress\n",
            encoding="utf-8",
        )

        res = generate_compaction_checkpoint(
            workspace_dir=self.ws,
            session_id="active-session-123",
            brain_dir=brain_dir,
        )

        self.assertIn("Issue 94 Active Plan", res.content)
        self.assertIn("1 / 2 Tasks (50.0%)", res.content)
        self.assertIn("Active Implementation Plan**: `mock_brain/active-session-123/implementation_plan_issue_94.md`", res.content.replace("\\", "/"))
        self.assertNotIn("Active Implementation Plan**: `.agents/artifacts/implementation_plan_issue_77.md`", res.content)
        self.assertTrue(res.latest_path.is_file())

    def test_inspect_git_state_non_git_dir(self) -> None:
        """Inspect git state on empty directory without crashing."""
        git_state = inspect_git_state(self.ws)
        self.assertEqual(git_state.branch, "detached")
        self.assertEqual(git_state.commit_hash, "unknown")
        self.assertEqual(git_state.commit_short, "unknown")
        self.assertFalse(git_state.is_dirty)
        self.assertEqual(git_state.modified_files, [])
        self.assertEqual(git_state.untracked_files, [])

    def test_inspect_git_state_real_repo(self) -> None:
        """Inspect git state on mocked clean git repository without spawning real git."""
        def _fake_git(cmd, **_kwargs):
            sub = cmd[1] if len(cmd) > 1 else ""
            if sub == "status":
                return MagicMock(returncode=0, stdout="")
            if sub == "branch":
                return MagicMock(returncode=0, stdout="main\n")
            if sub == "rev-parse":
                return MagicMock(returncode=0, stdout=f"{'a' * 40}\naaaaaaa\n")
            return MagicMock(returncode=0, stdout="")

        self._mock_git_run.side_effect = _fake_git
        git_state = inspect_git_state(self.ws)
        self.assertEqual(git_state.branch, "main")
        self.assertEqual(len(git_state.commit_hash), 40)
        self.assertGreaterEqual(len(git_state.commit_short), 7)
        self.assertFalse(git_state.is_dirty)

    def test_collect_active_subagents_with_brain_dir(self) -> None:
        """Collect active subagent statuses from mock brain session directory."""
        brain_dir = self.ws / "mock_brain"
        session_id = "test-agent-sess-42"
        sess_dir = brain_dir / session_id
        logs_dir = sess_dir / ".system_generated" / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)

        # Write transcript with role and steps
        transcript = logs_dir / "transcript.jsonl"
        lines = [
            json.dumps({"role": "user", "content": "You are agyis_builder. Build component."}),
            json.dumps({"role": "assistant", "content": "Working on it."}),
            json.dumps({"role": "user", "content": "Continue."}),
            json.dumps({"role": "assistant", "content": "Done."}),
        ]
        transcript.write_text("\n".join(lines) + "\n", encoding="utf-8")

        subagents = collect_active_subagents(self.ws, brain_dir=brain_dir)
        self.assertEqual(len(subagents), 1)
        sub = subagents[0]
        self.assertEqual(sub.conversation_id, session_id)
        self.assertEqual(sub.health_zone, "HEALTHY")
        self.assertEqual(sub.recommendation, "REUSE")
        self.assertGreaterEqual(sub.step_count, 1)

    def test_generate_compaction_checkpoint_output_and_unpacking(self) -> None:
        """Verify checkpoint generation, tuple unpacking, and 6-section structure."""
        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "implementation_plan.md").write_text(
            "# Test Implementation Plan\n\n"
            "### Phase 1: Delivery Core\n"
            "- [x] Dataclasses\n"
            "- [ ] Compaction checkpoint\n",
            encoding="utf-8",
        )

        res = generate_compaction_checkpoint(
            workspace_dir=self.ws,
            session_id="coord-session-99",
            orchestrator_role="agyis_coordinator",
            trigger_tokens=231_000,
        )

        # Deterministic elapsed_ms contract (no flaky wallclock SLA micro-assertions)
        self.assertGreaterEqual(res.elapsed_ms, 0.0)

        # Tuple unpacking test: (content, out_path)
        content, out_path = res
        self.assertIsInstance(content, str)
        self.assertEqual(out_path, res.output_path)
        self.assertTrue(out_path.is_file())
        self.assertTrue(res.latest_path.is_file())

        # Assert all 6 sections are present
        self.assertIn("# ◆ Agyis Compaction & Succession Checkpoint (Timestamp `", content)
        self.assertNotIn("(Epoch `", content)
        self.assertIn("## 1. Executive Succession Mandate & Handoff Summary", content)
        self.assertIn("## 2. Git Working Tree & Repository State", content)
        self.assertIn("## 3. Active Implementation Plan & Milestone Progression", content)
        self.assertIn("## 4. Active Subagent Roster & Liveness Matrix", content)
        self.assertIn("## 5. Active Workspace Artifact Bridge", content)
        self.assertIn("## 6. Successor Wake-Up Checklist", content)

        # Assert specific values rendered
        self.assertIn("coord-session-99", content)
        self.assertIn("agyis_coordinator", content)
        self.assertIn("231,000", content)
        self.assertIn("Compaction checkpoint", content)
        self.assertIn("1 / 2 Tasks (50.0%)", content)

    def test_custom_output_path(self) -> None:
        """Verify passing a custom output path writes correctly without polluting global files."""
        custom_out = self.ws / "reports" / "my_checkpoint.md"
        res = generate_compaction_checkpoint(
            workspace_dir=self.ws,
            output_path=custom_out,
        )
        self.assertEqual(res.output_path, custom_out)
        self.assertEqual(res.latest_path, custom_out)
        self.assertTrue(custom_out.is_file())
        self.assertFalse((custom_out.parent / "compaction_checkpoint_latest.md").exists())

    def test_concurrent_session_checkpoints_isolated(self) -> None:
        """Issue #112: Independent session_ids write separate checkpoints without overwriting global artifacts."""
        r1 = generate_compaction_checkpoint(workspace_dir=self.ws, session_id="sess-alpha-1", orchestrator_role="agyis_builder")
        r2 = generate_compaction_checkpoint(workspace_dir=self.ws, session_id="sess-beta-2", orchestrator_role="agyis_reviewer")
        self.assertEqual(r1.output_path, self.ws / ".agents" / "artifacts" / "checkpoints" / "sess-alpha-1.md")
        self.assertEqual(r2.output_path, self.ws / ".agents" / "artifacts" / "checkpoints" / "sess-beta-2.md")
        self.assertTrue(r1.output_path.is_file())
        self.assertTrue(r2.output_path.is_file())
        self.assertIn("sess-alpha-1", r1.output_path.read_text(encoding="utf-8"))
        self.assertIn("sess-beta-2", r2.output_path.read_text(encoding="utf-8"))
        art_root = self.ws / ".agents" / "artifacts"
        for legacy in ("compaction_checkpoint_latest.md", "cockpit_checkpoint.md", "active_plan.md"):
            self.assertFalse((art_root / legacy).exists())

    def test_assemble_alias_compatibility(self) -> None:
        """Verify assemble_compaction_checkpoint alias is compatible with prototype callers."""
        content, out_path = assemble_compaction_checkpoint(
            workspace_dir=self.ws,
            session_id="legacy-session",
            orchestrator_role="agyis_architect",
            trigger_tokens=220_000,
        )
        self.assertIsInstance(content, str)
        self.assertTrue(out_path.is_file())
        self.assertIn("legacy-session", content)
        self.assertIn("agyis_architect", content)

    def test_inspect_git_state_unstaged_file_parsing(self) -> None:
        """Assert unstaged modified files preserve leading character in filename via mocked git output."""
        def _fake_git(cmd, **_kwargs):
            sub = cmd[1] if len(cmd) > 1 else ""
            if sub == "status":
                return MagicMock(returncode=0, stdout=" M path_test.py\n?? untracked.txt\n")
            if sub == "branch":
                return MagicMock(returncode=0, stdout="main\n")
            if sub == "rev-parse":
                return MagicMock(returncode=0, stdout=f"{'b' * 40}\nbbbbbbb\n")
            if sub == "diff":
                return MagicMock(returncode=0, stdout=" path_test.py | 1 +\n 1 file changed\n")
            return MagicMock(returncode=0, stdout="")

        self._mock_git_run.side_effect = _fake_git
        git_state = inspect_git_state(self.ws)
        self.assertTrue(git_state.is_dirty)
        self.assertIn("path_test.py", git_state.modified_files)
        self.assertNotIn("ath_test.py", git_state.modified_files)
        self.assertIn("untracked.txt", git_state.untracked_files)

    def test_subagent_full_uuid_preservation(self) -> None:
        """Verify that Section 4 rendered markdown preserves full 36-character UUIDs."""
        brain_dir = self.ws / "uuid_brain"
        full_uuid = "3a73c443-5ccd-44a7-bcce-5c604f92c0f2"
        sess_dir = brain_dir / full_uuid
        logs_dir = sess_dir / ".system_generated" / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        (logs_dir / "transcript.jsonl").write_text(
            json.dumps({"role": "user", "content": "You are agyis_builder. Build component."})
            + "\n",
            encoding="utf-8",
        )

        res = generate_compaction_checkpoint(
            workspace_dir=self.ws,
            brain_dir=brain_dir,
        )
        self.assertIn(full_uuid, res.content)
        self.assertIn(f"`{full_uuid}`", res.content)
        self.assertNotIn(f"`{full_uuid[:12]}` |", res.content)

    def test_empty_plan_percentage_and_task_fallback(self) -> None:
        """Verify 0.0% progress for empty plans and fallback task assignment to current phase."""
        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        plan_file = art_dir / "implementation_plan.md"
        plan_file.write_text(
            "# Unstarted Plan\n\n"
            "### Phase 1: Planning\n",
            encoding="utf-8",
        )

        status = parse_implementation_plan(self.ws)
        self.assertEqual(status.total_tasks, 0)
        self.assertEqual(status.next_pending_task, "Execute Phase 1: Planning")

        res = generate_compaction_checkpoint(
            workspace_dir=self.ws,
            session_id="test_empty_session",
            brain_dir=self.ws / "empty_brain",
        )
        self.assertIn("0 / 0 Tasks (0.0%)", res.content)

    def test_standard_list_markers(self) -> None:
        """Verify checkbox detection across -, *, and + list markers."""
        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        plan_file = art_dir / "implementation_plan.md"
        plan_file.write_text(
            "# Mixed Marker Plan\n\n"
            "### Phase 1: Star Marker\n"
            "* [x] Done with star\n"
            "* [ ] Pending with star\n\n"
            "### Phase 2: Plus Marker\n"
            "+ [x] Done with plus\n"
            "+ [ ] Pending with plus\n",
            encoding="utf-8",
        )

        status = parse_implementation_plan(self.ws)
        self.assertEqual(status.total_tasks, 4)
        self.assertEqual(status.completed_tasks, 2)
        self.assertEqual(status.pending_tasks, 2)
        self.assertEqual(status.next_pending_task, "Pending with star")

    def test_prune_stale_checkpoints_default_retention(self) -> None:
        """Prune historical checkpoints keeping top 5 and latest pointer."""
        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)

        # Create 8 sequential checkpoint files
        for ts_idx in range(100, 108):
            (art_dir / f"compaction_checkpoint_{ts_idx}.md").write_text(f"Checkpoint {ts_idx}\n", encoding="utf-8")
        latest = art_dir / "compaction_checkpoint_latest.md"
        latest.write_text("Latest content\n", encoding="utf-8")

        pruned = prune_stale_checkpoints(art_dir, retention_limit=5)
        self.assertEqual(len(pruned), 3)
        pruned_names = {p.name for p in pruned}
        self.assertEqual(
            pruned_names,
            {
                "compaction_checkpoint_100.md",
                "compaction_checkpoint_101.md",
                "compaction_checkpoint_102.md",
            },
        )

        remaining = {p.name for p in art_dir.glob("*.md")}
        self.assertIn("compaction_checkpoint_latest.md", remaining)
        self.assertIn("compaction_checkpoint_107.md", remaining)
        self.assertIn("compaction_checkpoint_106.md", remaining)
        self.assertIn("compaction_checkpoint_105.md", remaining)
        self.assertIn("compaction_checkpoint_104.md", remaining)
        self.assertIn("compaction_checkpoint_103.md", remaining)
        self.assertNotIn("compaction_checkpoint_102.md", remaining)

    def test_prune_stale_checkpoints_env_var_override(self) -> None:
        """Test AGYIS_CHECKPOINT_RETENTION environment variable override."""
        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)

        for ts_idx in range(10, 16):
            (art_dir / f"compaction_checkpoint_{ts_idx}.md").write_text(f"Checkpoint {ts_idx}\n", encoding="utf-8")

        old_val = os.environ.get("AGYIS_CHECKPOINT_RETENTION")
        try:
            os.environ["AGYIS_CHECKPOINT_RETENTION"] = "2"
            pruned = prune_stale_checkpoints(art_dir)
            self.assertEqual(len(pruned), 4)
            remaining = [p.name for p in sorted(art_dir.glob("compaction_checkpoint_*.md"))]
            self.assertEqual(
                remaining,
                ["compaction_checkpoint_14.md", "compaction_checkpoint_15.md"],
            )
        finally:
            if old_val is not None:
                os.environ["AGYIS_CHECKPOINT_RETENTION"] = old_val
            else:
                os.environ.pop("AGYIS_CHECKPOINT_RETENTION", None)

    def test_prune_stale_checkpoints_dry_run(self) -> None:
        """Verify prune_stale_checkpoints(dry_run=True) returns candidates without deleting files."""
        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)

        for ts_idx in range(200, 206):
            (art_dir / f"compaction_checkpoint_{ts_idx}.md").write_text(f"Checkpoint {ts_idx}\n", encoding="utf-8")
        latest = art_dir / "compaction_checkpoint_latest.md"
        latest.write_text("Latest content\n", encoding="utf-8")

        candidates = prune_stale_checkpoints(art_dir, retention_limit=3, dry_run=True)
        self.assertEqual(
            {p.name for p in candidates},
            {
                "compaction_checkpoint_200.md",
                "compaction_checkpoint_201.md",
                "compaction_checkpoint_202.md",
            },
        )
        # All files including latest must still exist on disk
        for p in candidates:
            self.assertTrue(p.is_file())
        self.assertTrue(latest.is_file())
        self.assertEqual(len(list(art_dir.glob("compaction_checkpoint_*.md"))), 7)

    def test_resolve_checkpoint_retention_and_negative_clamping(self) -> None:
        """Verify resolve_checkpoint_retention and negative retention clamping in prune_stale_checkpoints."""
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_checkpoint_retention(None), 5)
            self.assertEqual(resolve_checkpoint_retention(-3), 0)
            self.assertEqual(resolve_checkpoint_retention(0), 0)
            self.assertEqual(resolve_checkpoint_retention(7), 7)

        with patch.dict(os.environ, {"AGYIS_CHECKPOINT_RETENTION": "3"}, clear=True):
            self.assertEqual(resolve_checkpoint_retention(None), 3)
        with patch.dict(os.environ, {"AGYIS_CHECKPOINT_RETENTION": "-4"}, clear=True):
            self.assertEqual(resolve_checkpoint_retention(None), 0)
        with patch.dict(os.environ, {"AGYIS_CHECKPOINT_RETENTION": "invalid"}, clear=True):
            self.assertEqual(resolve_checkpoint_retention(None), 5)

        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        for ts_idx in range(300, 304):
            (art_dir / f"compaction_checkpoint_{ts_idx}.md").write_text(f"Checkpoint {ts_idx}\n", encoding="utf-8")
        latest = art_dir / "compaction_checkpoint_latest.md"
        latest.write_text("Latest\n", encoding="utf-8")

        pruned = prune_stale_checkpoints(art_dir, retention_limit=-3)
        self.assertEqual(len(pruned), 4)
        self.assertEqual(list(art_dir.glob("compaction_checkpoint_*.md")), [latest])

    def test_generate_compaction_checkpoint_auto_rotation(self) -> None:
        """Verify automatic checkpoint pruning during generate_compaction_checkpoint."""
        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)

        # Create 6 older checkpoints
        for ts_idx in range(1000, 1006):
            (art_dir / f"compaction_checkpoint_{ts_idx}.md").write_text(f"Old {ts_idx}\n", encoding="utf-8")

        # Generate a new CID-scoped checkpoint
        res = generate_compaction_checkpoint(self.ws, session_id="rot-sess-1")
        self.assertTrue(res.output_path.is_file())
        self.assertEqual(res.output_path.parent.name, "checkpoints")
        self.assertFalse((art_dir / "compaction_checkpoint_latest.md").exists())

        # With default retention of 5, older legacy snapshots in .agents/artifacts/ are pruned to 5
        historical = [p for p in art_dir.glob("compaction_checkpoint_*.md") if p.name != "compaction_checkpoint_latest.md"]
        self.assertEqual(len(historical), 5)

    def test_collect_active_subagents_with_heartbeat_badge(self) -> None:
        """Verify collect_active_subagents attaches active stage heartbeat metadata."""
        from harness.subagents.heartbeat import arm_stage_heartbeat

        brain_dir = self.ws / "mock_brain"
        session_id = "test-agent-sess-42"
        sess_dir = brain_dir / session_id
        logs_dir = sess_dir / ".system_generated" / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)

        transcript = logs_dir / "transcript.jsonl"
        lines = [
            json.dumps({"role": "user", "content": "You are agyis_builder. Build component."}),
            json.dumps({"role": "assistant", "content": "Done."}),
        ]
        transcript.write_text("\n".join(lines) + "\n", encoding="utf-8")

        # Arm ladder heartbeat for this agent
        arm_stage_heartbeat(
            task_id="TASK-90",
            stage="executioner",
            agent_id=session_id,
            role_title="Stage 1: Executioner (agyis_builder)",
            workspace_dir=self.ws,
        )

        subagents = collect_active_subagents(self.ws, brain_dir=brain_dir)
        self.assertEqual(len(subagents), 1)
        sub = subagents[0]
        self.assertEqual(sub.conversation_id, session_id)
        self.assertIn("[EXECUTIONER]", sub.role)


class TestCheckpointCLI(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.ws = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_cli_checkpoint_generate_human(self, mock_stdout: Any) -> None:
        from harness.cli import main as cli_main

        ret = cli_main(["checkpoint", "generate", "--workspace", str(self.ws)])
        self.assertEqual(ret, 0)
        out = mock_stdout.getvalue()
        self.assertIn("● Compaction Checkpoint Generated", out)
        self.assertIn("Artifact:", out)
        self.assertIn("Latest:", out)
        self.assertIn("Latency:", out)

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_cli_checkpoint_generate_json(self, mock_stdout: Any) -> None:
        from harness.cli import main as cli_main

        ret = cli_main(["checkpoint", "generate", "--workspace", str(self.ws), "--json"])
        self.assertEqual(ret, 0)
        data = json.loads(mock_stdout.getvalue())
        self.assertEqual(data["status"], "ok")
        self.assertIn("output_path", data)
        self.assertIn("latest_path", data)
        self.assertIn("elapsed_ms", data)
        self.assertIn("content_bytes", data)
        self.assertTrue(Path(data["latest_path"]).is_file())

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_cli_checkpoint_default_action_generate(self, mock_stdout: Any) -> None:
        from harness.cli import main as cli_main

        ret = cli_main(["checkpoint", "--workspace", str(self.ws), "--json"])
        self.assertEqual(ret, 0)
        data = json.loads(mock_stdout.getvalue())
        self.assertEqual(data["status"], "ok")
        self.assertTrue(Path(data["latest_path"]).is_file())

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_cli_checkpoint_verify_missing(self, mock_stdout: Any) -> None:
        from harness.cli import main as cli_main

        ret = cli_main(["checkpoint", "verify", "--workspace", str(self.ws), "--json"])
        self.assertEqual(ret, 1)
        data = json.loads(mock_stdout.getvalue())
        self.assertEqual(data["status"], "missing")
        self.assertFalse(data["valid"])
        self.assertIsNone(data["checkpoint_path"])

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_cli_checkpoint_verify_fresh(self, mock_stdout: Any) -> None:
        from harness.cli import main as cli_main

        generate_compaction_checkpoint(self.ws)
        ret = cli_main(
            ["checkpoint", "verify", "--workspace", str(self.ws), "--max-age-mins", "10", "--json"]
        )
        self.assertEqual(ret, 0)
        data = json.loads(mock_stdout.getvalue())
        self.assertEqual(data["status"], "ok")
        self.assertTrue(data["valid"])
        self.assertIsNotNone(data["checkpoint_path"])

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_cli_checkpoint_verify_stale(self, mock_stdout: Any) -> None:
        from harness.cli import main as cli_main

        res = generate_compaction_checkpoint(self.ws)
        stale_time = time.time() - 7200.0  # 2 hours old
        os.utime(res.latest_path, (stale_time, stale_time))

        ret = cli_main(
            ["checkpoint", "verify", "--workspace", str(self.ws), "--max-age-mins", "30", "--json"]
        )
        self.assertEqual(ret, 1)
        data = json.loads(mock_stdout.getvalue())
        self.assertEqual(data["status"], "stale")
        self.assertFalse(data["valid"])

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_cli_checkpoint_status_json(self, mock_stdout: Any) -> None:
        from harness.cli import main as cli_main

        generate_compaction_checkpoint(self.ws)
        ret = cli_main(["checkpoint", "status", "--workspace", str(self.ws), "--json"])
        self.assertEqual(ret, 0)
        data = json.loads(mock_stdout.getvalue())
        self.assertIn("tokens", data)
        self.assertIn("subagents", data)
        self.assertIn("git", data)
        self.assertIn("checkpoint", data)
        self.assertTrue(data["checkpoint"]["present"])

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_cli_checkpoint_status_human(self, mock_stdout: Any) -> None:
        from harness.cli import main as cli_main

        ret = cli_main(["checkpoint", "status", "--workspace", str(self.ws)])
        self.assertEqual(ret, 0)
        out = mock_stdout.getvalue()
        self.assertIn("Agyis Compaction & Checkpoint Status", out)
        self.assertIn("Git Working Tree:", out)
        self.assertIn("Active Subagents:", out)

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_cli_benchmark_latency(self, mock_stdout: Any) -> None:
        """Assert CLI checkpoint --json invocation succeeds and emits valid structured output."""
        from harness.cli import main as cli_main

        ret = cli_main(["checkpoint", "--workspace", str(self.ws), "--json"])
        self.assertEqual(ret, 0)
        payload = json.loads(mock_stdout.getvalue())
        self.assertIsInstance(payload, dict)
        self.assertGreaterEqual(payload.get("elapsed_ms", 0.0), 0.0)

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_cli_checkpoint_create_alias_human(self, mock_stdout: Any) -> None:
        from harness.cli import main as cli_main

        with patch.dict(os.environ, {"ANTIGRAVITY_CONVERSATION_ID": "cli-create-alias-1"}):
            ret = cli_main(["checkpoint", "create", "--workspace", str(self.ws)])
        self.assertEqual(ret, 0)
        out = mock_stdout.getvalue()
        self.assertIn("● Compaction Checkpoint Generated", out)
        self.assertTrue((self.ws / ".agents" / "artifacts" / "checkpoints" / "cli-create-alias-1.md").is_file())
        self.assertFalse((self.ws / ".agents" / "artifacts" / "compaction_checkpoint_latest.md").exists())

    def test_cli_checkpoint_create_alias_json_pre_and_post_flags(self) -> None:
        from harness.cli import main as cli_main

        with patch("sys.stdout", new_callable=io.StringIO) as out_post:
            ret_post = cli_main(["checkpoint", "create", "--workspace", str(self.ws), "--json"])
            self.assertEqual(ret_post, 0)
            data_post = json.loads(out_post.getvalue())
            self.assertEqual(data_post["status"], "ok")
            self.assertTrue(Path(data_post["latest_path"]).is_file())

        with patch("sys.stdout", new_callable=io.StringIO) as out_pre:
            ret_pre = cli_main(["checkpoint", "--workspace", str(self.ws), "--json", "create"])
            self.assertEqual(ret_pre, 0)
            data_pre = json.loads(out_pre.getvalue())
            self.assertEqual(data_pre["status"], "ok")
            self.assertTrue(Path(data_pre["latest_path"]).is_file())

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_cli_checkpoint_prune_dry_run_json(self, mock_stdout: Any) -> None:
        from harness.cli import main as cli_main

        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        for ts_idx in range(500, 507):
            (art_dir / f"compaction_checkpoint_{ts_idx}.md").write_text(f"Checkpoint {ts_idx}\n", encoding="utf-8")
        latest = art_dir / "compaction_checkpoint_latest.md"
        latest.write_text("Latest\n", encoding="utf-8")

        ret = cli_main(
            [
                "checkpoint",
                "prune",
                "--retention",
                "3",
                "--dry-run",
                "--workspace",
                str(self.ws),
                "--json",
            ]
        )
        self.assertEqual(ret, 0)
        data = json.loads(mock_stdout.getvalue())
        self.assertEqual(data["status"], "ok")
        self.assertTrue(data["dry_run"])
        self.assertEqual(Path(data["artifacts_dir"]), art_dir.resolve())
        self.assertEqual(data["retention_limit"], 3)
        self.assertEqual(data["pruned_count"], 4)
        self.assertEqual(len(data["pruned"]), 4)
        self.assertEqual(
            {Path(p).name for p in data["pruned"]},
            {
                "compaction_checkpoint_500.md",
                "compaction_checkpoint_501.md",
                "compaction_checkpoint_502.md",
                "compaction_checkpoint_503.md",
            },
        )
        # Dry run must preserve all 7 historical files + latest
        self.assertEqual(len(list(art_dir.glob("compaction_checkpoint_*.md"))), 8)
        self.assertTrue(latest.is_file())

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_cli_checkpoint_prune_keep_alias_pre_flags_json(self, mock_stdout: Any) -> None:
        from harness.cli import main as cli_main

        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        for ts_idx in range(600, 606):
            (art_dir / f"compaction_checkpoint_{ts_idx}.md").write_text(f"Checkpoint {ts_idx}\n", encoding="utf-8")
        latest = art_dir / "compaction_checkpoint_latest.md"
        latest.write_text("Latest\n", encoding="utf-8")

        ret = cli_main(
            [
                "checkpoint",
                "--workspace",
                str(self.ws),
                "--json",
                "prune",
                "--keep",
                "2",
            ]
        )
        self.assertEqual(ret, 0)
        data = json.loads(mock_stdout.getvalue())
        self.assertEqual(data["status"], "ok")
        self.assertFalse(data["dry_run"])
        self.assertEqual(data["retention_limit"], 2)
        self.assertEqual(data["pruned_count"], 4)
        remaining = {p.name for p in art_dir.glob("compaction_checkpoint_*.md")}
        self.assertEqual(
            remaining,
            {
                "compaction_checkpoint_latest.md",
                "compaction_checkpoint_604.md",
                "compaction_checkpoint_605.md",
            },
        )

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_cli_checkpoint_prune_human_output(self, mock_stdout: Any) -> None:
        from harness.cli import main as cli_main

        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        for ts_idx in range(700, 707):
            (art_dir / f"compaction_checkpoint_{ts_idx}.md").write_text(f"Checkpoint {ts_idx}\n", encoding="utf-8")
        latest = art_dir / "compaction_checkpoint_latest.md"
        latest.write_text("Latest\n", encoding="utf-8")

        env_copy = os.environ.copy()
        env_copy.pop("AGYIS_CHECKPOINT_RETENTION", None)
        with patch.dict(os.environ, env_copy, clear=True):
            ret = cli_main(["checkpoint", "prune", "--workspace", str(self.ws)])
        self.assertEqual(ret, 0)
        out = mock_stdout.getvalue()
        self.assertIn("● Checkpoint Prune: Pruned 2 stale checkpoint(s)", out)
        self.assertIn("retained top 5", out)
        self.assertIn("compaction_checkpoint_700.md", out)
        self.assertIn("compaction_checkpoint_701.md", out)
        self.assertTrue(latest.is_file())
        self.assertEqual(len(list(art_dir.glob("compaction_checkpoint_*.md"))), 6)

    def test_cli_checkpoint_prune_negative_retention_clamping(self) -> None:
        from harness.cli import main as cli_main

        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        for ts_idx in range(800, 803):
            (art_dir / f"compaction_checkpoint_{ts_idx}.md").write_text(f"Checkpoint {ts_idx}\n", encoding="utf-8")
        latest = art_dir / "compaction_checkpoint_latest.md"
        latest.write_text("Latest\n", encoding="utf-8")

        with patch("sys.stdout", new_callable=io.StringIO) as out_neg_ret:
            ret = cli_main(
                ["checkpoint", "prune", "--retention", "-3", "--dry-run", "--workspace", str(self.ws), "--json"]
            )
            self.assertEqual(ret, 0)
            data_dry = json.loads(out_neg_ret.getvalue())
            self.assertEqual(data_dry["retention_limit"], 0)
            self.assertEqual(data_dry["pruned_count"], 3)
        self.assertEqual(len(list(art_dir.glob("compaction_checkpoint_*.md"))), 4)

        with patch("sys.stdout", new_callable=io.StringIO) as out_neg_keep:
            ret = cli_main(
                ["checkpoint", "prune", "--keep", "-1", "--workspace", str(self.ws), "--json"]
            )
            self.assertEqual(ret, 0)
            data_real = json.loads(out_neg_keep.getvalue())
            self.assertEqual(data_real["retention_limit"], 0)
            self.assertEqual(data_real["pruned_count"], 3)
        self.assertEqual(list(art_dir.glob("compaction_checkpoint_*.md")), [latest])

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_cli_checkpoint_prune_env_var_override(self, mock_stdout: Any) -> None:
        from harness.cli import main as cli_main

        art_dir = self.ws / ".agents" / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        for ts_idx in range(900, 906):
            (art_dir / f"compaction_checkpoint_{ts_idx}.md").write_text(f"Checkpoint {ts_idx}\n", encoding="utf-8")
        latest = art_dir / "compaction_checkpoint_latest.md"
        latest.write_text("Latest\n", encoding="utf-8")

        with patch.dict(os.environ, {"AGYIS_CHECKPOINT_RETENTION": "2"}):
            ret = cli_main(["checkpoint", "prune", "--workspace", str(self.ws), "--json"])
        self.assertEqual(ret, 0)
        data = json.loads(mock_stdout.getvalue())
        self.assertEqual(data["retention_limit"], 2)
        self.assertEqual(data["pruned_count"], 4)
        self.assertEqual(
            {p.name for p in art_dir.glob("compaction_checkpoint_*.md")},
            {
                "compaction_checkpoint_latest.md",
                "compaction_checkpoint_904.md",
                "compaction_checkpoint_905.md",
            },
        )

    def test_cli_pre_subcommand_flags_create_verify_status(self) -> None:
        """Verify parent-parser flags placed before create/verify/status are never clobbered."""
        from harness.cli import main as cli_main

        custom_plan = self.ws / "docs" / "pre_plan.md"
        custom_plan.parent.mkdir(parents=True, exist_ok=True)
        custom_plan.write_text(
            "# Pre-Subcommand Plan\n\n"
            "### Phase 1: Seal\n"
            "- [ ] Finish Track 5\n",
            encoding="utf-8",
        )
        custom_out = self.ws / "custom_reports" / "cp_pre.md"
        brain_dir = self.ws / "custom_brain"
        logs_dir = brain_dir / "sess-pre-1" / ".system_generated" / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        (logs_dir / "transcript.jsonl").write_text(
            json.dumps({"role": "user", "content": "You are agyis_reviewer."}) + "\n",
            encoding="utf-8",
        )

        # 1. Pre-subcommand flags on `create`
        with patch("sys.stdout", new_callable=io.StringIO) as out_create:
            ret_create = cli_main(
                [
                    "checkpoint",
                    "--workspace",
                    str(self.ws),
                    "--plan",
                    str(custom_plan),
                    "--out",
                    str(custom_out),
                    "--role",
                    "custom_pre_role",
                    "--trigger-tokens",
                    "185000",
                    "--brain-dir",
                    str(brain_dir),
                    "--json",
                    "create",
                ]
            )
            self.assertEqual(ret_create, 0)
            data_create = json.loads(out_create.getvalue())
            self.assertEqual(Path(data_create["output_path"]), custom_out)
        content = custom_out.read_text(encoding="utf-8")
        self.assertIn("Pre-Subcommand Plan", content)
        self.assertIn("custom_pre_role", content)
        self.assertIn("185,000", content)
        self.assertIn("sess-pre-1", content)

        # 2. Pre-subcommand flags on `verify`
        latest = self.ws / ".agents" / "artifacts" / "checkpoints" / "pre-verify.md"
        latest.parent.mkdir(parents=True, exist_ok=True)
        latest.write_text("checkpoint\n", encoding="utf-8")
        aged = time.time() - (45 * 60.0)
        os.utime(latest, (aged, aged))

        with patch("sys.stdout", new_callable=io.StringIO) as out_ver_stale:
            ret_ver_stale = cli_main(
                ["checkpoint", "--workspace", str(self.ws), "--max-age-mins", "30", "--json", "verify"]
            )
            self.assertEqual(ret_ver_stale, 1)
            data_ver_stale = json.loads(out_ver_stale.getvalue())
            self.assertEqual(data_ver_stale["status"], "stale")

        with patch("sys.stdout", new_callable=io.StringIO) as out_ver_ok:
            ret_ver_ok = cli_main(
                ["checkpoint", "--workspace", str(self.ws), "--max-age-mins", "60", "--json", "verify"]
            )
            self.assertEqual(ret_ver_ok, 0)
            data_ver_ok = json.loads(out_ver_ok.getvalue())
            self.assertEqual(data_ver_ok["status"], "ok")

        # 3. Pre-subcommand flags on `status`
        with patch("sys.stdout", new_callable=io.StringIO) as out_status:
            ret_status = cli_main(
                ["checkpoint", "--workspace", str(self.ws), "--trigger-tokens", "123456", "--json", "status"]
            )
            self.assertEqual(ret_status, 0)
            data_status = json.loads(out_status.getvalue())
            self.assertEqual(data_status["tokens"]["trigger_threshold"], 123456)
            self.assertTrue(data_status["checkpoint"]["present"])



class TestPreInvocationHookCompaction(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.ws = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_hook_auto_trigger_at_230k(self) -> None:
        """Invocations where tokens >= 230,000 automatically trigger CID-scoped checkpoint."""
        from harness.hooks.pre_invocation_hook import evaluate_pre_invocation

        payload = {
            "conversationId": "conv-auto-cp-1",
            "tokens": 235_000,
            "step_count": 2,
            "role": "deep_execution",
            "prompt": "Continue working on task",
        }
        res = evaluate_pre_invocation(payload, workspace_dir=self.ws)
        scoped_file = self.ws / ".agents" / "artifacts" / "checkpoints" / "conv-auto-cp-1.md"
        self.assertTrue(scoped_file.is_file())
        self.assertFalse((self.ws / ".agents" / "artifacts" / "compaction_checkpoint_latest.md").exists())
        inject_steps = res.get("injectSteps", [])
        self.assertTrue(any("systemMessage" in s for s in inject_steps))
        self.assertFalse(any("ephemeralMessage" in s for s in inject_steps))

    def test_hook_auto_trigger_fail_open(self) -> None:
        """Mocking generate_compaction_checkpoint to raise does not crash evaluate_pre_invocation."""
        from harness.hooks.pre_invocation_hook import evaluate_pre_invocation

        payload = {
            "tokens": 235_000,
            "step_count": 2,
            "role": "deep_execution",
        }
        with patch(
            "harness.trajectory.compaction_checkpoint.generate_compaction_checkpoint",
            side_effect=RuntimeError("Disk write error"),
        ):
            res = evaluate_pre_invocation(payload, workspace_dir=self.ws)
            inject_steps = res.get("injectSteps", [])
            # Assert advisory is still injected without crashing
            self.assertTrue(any("systemMessage" in s for s in inject_steps))
            self.assertFalse(any("ephemeralMessage" in s for s in inject_steps))

    def test_post_compaction_persona_anchor(self) -> None:
        """Supplying '# Resuming from a compaction' in prompt triggers systemMessage with CID-scoped checkpoint link."""
        from harness.hooks.pre_invocation_hook import (
            build_post_compaction_persona_prompt,
            evaluate_pre_invocation,
        )

        prompt = build_post_compaction_persona_prompt("deep_execution")
        self.assertIn("[AGYIS:RESTORE role=deep_execution", prompt)
        self.assertIn("checkpoint=.agents/artifacts/checkpoints/", prompt)
        self.assertIn("git_destructive=banned", prompt)
        self.assertIn("resume=autonomous", prompt)

        payload = {
            "conversationId": "conv-resume-1",
            "step_count": 5,
            "prompt": "# Resuming from a compaction...\nPrevious context summarized.",
            "role": "deep_execution",
        }
        res = evaluate_pre_invocation(payload, workspace_dir=self.ws)
        inject_steps = res.get("injectSteps", [])
        self.assertEqual(len(inject_steps), 1)
        self.assertIn("systemMessage", inject_steps[0])
        sys_env = inject_steps[0]["systemMessage"]
        sys_msg = sys_env["systemMessage"] if isinstance(sys_env, dict) else sys_env
        self.assertIn("[AGYIS:RESTORE role=deep_execution", sys_msg)
        self.assertIn(".agents/artifacts/checkpoints/conv-resume-1.md", sys_msg)
        self.assertIn("git_destructive=banned", sys_msg)
        self.assertIn("resume=autonomous", sys_msg)

    def test_compact_refresh_writes_wakeup_and_one_shot_restore_hooks(self) -> None:
        """Verify /compact preserves note into .wakeup_<cid>.json and PreInvocation/SessionStart consume once."""
        from harness.hooks.compaction_advisory import evaluate_red_zone_advisory
        from harness.hooks.pre_invocation_hook import evaluate_pre_invocation
        from harness.hooks.pre_invocation_steps import _refresh_checkpoint_on_compact
        from harness.hooks.role_prompts import (
            build_compaction_advisory,
            build_post_compaction_persona_prompt,
        )
        from harness.hooks.session_start_hook import (
            _build_wakeup_session_step,
            evaluate_session_start,
        )
        from harness.hooks.token_proximity_guard import format_terminal_gauge
        from harness.trajectory.wakeup_envelope import (
            read_wakeup_envelope,
            write_wakeup_envelope,
        )

        # Direct prompt/advisory/guard assertions
        adv_root = build_compaction_advisory("deep_execution", 240_000, 230_000)
        self.assertIn("action=agyis_checkpoint_prep_then_compact", adv_root)
        self.assertIn("preserve_active_subagents", build_post_compaction_persona_prompt(
            "deep_execution",
            wakeup_envelope={"conversation_id": "cid-p", "note": "Keep alive", "live_subagents": []},
        ))
        _refresh_checkpoint_on_compact(payload={}, conv_id="default", eff_ws=self.ws, brain_path=None)
        rz_direct = evaluate_red_zone_advisory(
            conv_id="cid-rz-direct",
            cp_idx=0,
            role="deep_execution",
            tokens=235_000,
            eff_thresh=230_000,
            max_ctx=256_000,
            cp_rel=".agents/artifacts/checkpoints/cid-rz-direct.md",
            is_subagent=False,
            suppress_red_gauge=False,
            step_count=1,
            state_dir=None,
            alert_file=None,
            existing_alert={},
            eff_ws=None,
            brain_path=None,
        )
        self.assertIn("agyis checkpoint prep", rz_direct[0]["systemMessage"]["metadata"]["user_markdown"])

        state_dir = self.ws / "agyis_state"
        state_dir.mkdir(parents=True, exist_ok=True)
        app_dir = self.ws / "app_data"
        brain_dir = app_dir / "brain"
        brain_dir.mkdir(parents=True, exist_ok=True)
        cid_compact = "conv-compact-wakeup-1"
        cid_session = "conv-session-wakeup-2"

        with patch.dict(
            os.environ,
            {
                "AGYIS_HARNESS_STATE_DIR": str(state_dir),
                "AGYIS_APP_DATA_DIR": str(app_dir),
                "ANTIGRAVITY_APP_DATA_DIR": str(app_dir),
                "AGYIS_BRAIN_DIR": str(brain_dir),
                "ANTIGRAVITY_BRAIN_DIR": str(brain_dir),
                "AGYIS_CONVERSATIONS_DIR": str(app_dir / "conversations"),
            },
        ):
            # 1. Prep writes note; /compact refresh preserves it without clobbering
            write_wakeup_envelope(
                workspace_dir=self.ws,
                conv_id=cid_compact,
                note="Keep builder subagent alive",
                state_dir=state_dir,
            )
            cp_file = self.ws / ".agents" / "artifacts" / "checkpoints" / f"{cid_compact}.md"
            stale_ts = time.time() - 10.0
            os.utime(cp_file, (stale_ts, stale_ts))

            res_compact = evaluate_pre_invocation(
                {"conversationId": cid_compact, "prompt": "/compact", "workspacePath": str(self.ws)},
                workspace_dir=self.ws,
            )
            self.assertEqual(res_compact, {"injectSteps": []})
            self.assertGreater(cp_file.stat().st_mtime, stale_ts + 5.0)
            env_after_compact = read_wakeup_envelope(cid_compact, state_dir=state_dir)
            self.assertIsNotNone(env_after_compact)
            assert env_after_compact is not None
            self.assertEqual(env_after_compact["note"], "Keep builder subagent alive")
            self.assertFalse(env_after_compact["consumed"])
            self.assertTrue(env_after_compact["preserve_active_subagents"])
            self.assertFalse((self.ws / ".agents" / "artifacts" / "pause_gate.json").exists())

            # 2. Normal prompt must NOT consume .wakeup_<cid>.json
            evaluate_pre_invocation(
                {"conversationId": cid_compact, "step_count": 2, "prompt": "Normal coding turn", "role": "deep_execution"},
                workspace_dir=self.ws,
            )
            env_after_normal = read_wakeup_envelope(cid_compact, state_dir=state_dir)
            assert env_after_normal is not None
            self.assertFalse(env_after_normal["consumed"])

            # 3. Post-compaction consumes once inside the single injectSteps[0] item
            res_post = evaluate_pre_invocation(
                {
                    "conversationId": cid_compact,
                    "step_count": 5,
                    "prompt": "# Resuming from a compaction\nSummary.",
                    "role": "deep_execution",
                },
                workspace_dir=self.ws,
            )
            steps_post = res_post.get("injectSteps", [])
            self.assertEqual(len(steps_post), 1)
            msg_post = steps_post[0]["systemMessage"]["systemMessage"]
            self.assertIn("[AGYIS WAKE-UP ENVELOPE]", msg_post)
            self.assertIn("Keep builder subagent alive", msg_post)
            env_consumed = read_wakeup_envelope(cid_compact, state_dir=state_dir)
            assert env_consumed is not None
            self.assertTrue(env_consumed["consumed"])

            # 4. SessionStart consumes once for root, ignores child, emits 0 steps when absent
            write_wakeup_envelope(
                workspace_dir=self.ws,
                conv_id="conv-session-direct-helper",
                note="Default is_child=False check",
                state_dir=state_dir,
            )
            direct_step = _build_wakeup_session_step("conv-session-direct-helper")
            self.assertIsNotNone(direct_step)
            assert direct_step is not None
            self.assertIn("Default is_child=False check", direct_step["systemMessage"]["systemMessage"])
            self.assertIsNone(_build_wakeup_session_step("conv-session-direct-helper"))

            write_wakeup_envelope(
                workspace_dir=self.ws,
                conv_id=cid_session,
                note="SessionStart resume note",
                state_dir=state_dir,
            )
            res_child = evaluate_session_start(
                {
                    "hookEventName": "SessionStart",
                    "conversationId": cid_session,
                    "isSubagent": True,
                    "workspacePaths": [str(self.ws)],
                },
                workspace_dir=self.ws,
            )
            self.assertEqual(res_child, {"injectSteps": []})
            env_still_unconsumed = read_wakeup_envelope(cid_session, state_dir=state_dir)
            assert env_still_unconsumed is not None
            self.assertFalse(env_still_unconsumed["consumed"])

            res_root1 = evaluate_session_start(
                {
                    "hookEventName": "SessionStart",
                    "conversationId": cid_session,
                    "workspacePaths": [str(self.ws)],
                },
                workspace_dir=self.ws,
            )
            root_steps1 = res_root1.get("injectSteps", [])
            self.assertEqual(len(root_steps1), 1)
            self.assertIn("[AGYIS WAKE-UP ENVELOPE]", root_steps1[0]["systemMessage"]["systemMessage"])
            self.assertIn("SessionStart resume note", root_steps1[0]["systemMessage"]["systemMessage"])

            res_root2 = evaluate_session_start(
                {
                    "hookEventName": "SessionStart",
                    "conversationId": cid_session,
                    "workspacePaths": [str(self.ws)],
                },
                workspace_dir=self.ws,
            )
            self.assertEqual(res_root2, {"injectSteps": []})

            # 5. Red-Zone advisory & terminal gauge preserve existing markers + checkpoint prep cue
            res_red1 = evaluate_pre_invocation(
                {
                    "conversationId": "conv-red-cue",
                    "tokens": 235_000,
                    "step_count": 2,
                    "role": "deep_execution",
                    "prompt": "Keep working",
                },
                workspace_dir=self.ws,
            )
            red1_msg = res_red1["injectSteps"][0]["systemMessage"]["systemMessage"]
            red1_md = res_red1["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"]
            self.assertIn("[AGYIS:CTX zone=red", red1_msg)
            self.assertIn("action=agyis_checkpoint_prep_then_compact", red1_msg)
            self.assertIn("agyis checkpoint prep", red1_md)

            res_red2 = evaluate_pre_invocation(
                {
                    "conversationId": "conv-red-cue",
                    "tokens": 250_000,
                    "step_count": 5,
                    "role": "deep_execution",
                    "prompt": "Still working",
                },
                workspace_dir=self.ws,
            )
            gauge_msg = res_red2["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("[AGYIS:CTX_BUCKET bucket=95%", gauge_msg)
            self.assertIn("action=agyis_checkpoint_prep_then_compact", gauge_msg)

            gauge_str = format_terminal_gauge(240_000, 256_000)
            self.assertIn("CRITICAL", gauge_str)
            self.assertIn("COMPACTION IMMINENT", gauge_str)
            self.assertIn("agyis checkpoint prep", gauge_str)

    def test_compact_refresh_fresh_checkpoint_paths(self) -> None:
        """Verify fresh_cp <2.0s branches: skip when unconsumed envelope exists, reuse CheckpointResult when missing."""
        from harness.hooks.pre_invocation_hook import evaluate_pre_invocation
        from harness.trajectory.wakeup_envelope import (
            get_wakeup_envelope_path,
            read_wakeup_envelope,
            write_wakeup_envelope,
        )

        state_dir = self.ws / "agyis_state_fresh"
        state_dir.mkdir(parents=True, exist_ok=True)
        app_dir = self.ws / "app_data_fresh"
        brain_dir = app_dir / "brain"
        brain_dir.mkdir(parents=True, exist_ok=True)
        cp_dir = self.ws / ".agents" / "artifacts" / "checkpoints"
        cp_dir.mkdir(parents=True, exist_ok=True)

        with patch.dict(
            os.environ,
            {
                "AGYIS_HARNESS_STATE_DIR": str(state_dir),
                "AGYIS_APP_DATA_DIR": str(app_dir),
                "ANTIGRAVITY_APP_DATA_DIR": str(app_dir),
                "AGYIS_BRAIN_DIR": str(brain_dir),
                "ANTIGRAVITY_BRAIN_DIR": str(brain_dir),
                "AGYIS_CONVERSATIONS_DIR": str(app_dir / "conversations"),
            },
        ):
            # Branch A: fresh <2.0s checkpoint AND unconsumed .wakeup_<cid>.json -> early return preserves both
            cid_a = "conv-fresh-skip-1"
            write_wakeup_envelope(
                workspace_dir=self.ws,
                conv_id=cid_a,
                note="Keep untouched",
                state_dir=state_dir,
            )
            cp_a = cp_dir / f"{cid_a}.md"
            cp_a.write_text("SENTINEL_UNCONSUMED\n", encoding="utf-8")
            res_a = evaluate_pre_invocation(
                {"conversationId": cid_a, "prompt": "/compact", "workspacePath": str(self.ws)},
                workspace_dir=self.ws,
            )
            self.assertEqual(res_a, {"injectSteps": []})
            self.assertEqual(cp_a.read_text(encoding="utf-8"), "SENTINEL_UNCONSUMED\n")
            env_a = read_wakeup_envelope(cid_a, state_dir=state_dir)
            assert env_a is not None
            self.assertEqual(env_a["note"], "Keep untouched")

            # Branch B: fresh <2.0s checkpoint WITHOUT .wakeup_<cid>.json -> reuses CheckpointResult & writes envelope
            cid_b = "conv-fresh-reuse-2"
            cp_b = cp_dir / f"{cid_b}.md"
            cp_b.write_text("SENTINEL_NO_ENVELOPE\n", encoding="utf-8")
            env_b_path = get_wakeup_envelope_path(cid_b, state_dir=state_dir)
            self.assertFalse(env_b_path.exists())
            res_b = evaluate_pre_invocation(
                {"conversationId": cid_b, "prompt": "/compact", "workspacePath": str(self.ws)},
                workspace_dir=self.ws,
            )
            self.assertEqual(res_b, {"injectSteps": []})
            self.assertEqual(cp_b.read_text(encoding="utf-8"), "SENTINEL_NO_ENVELOPE\n")
            env_b = read_wakeup_envelope(cid_b, state_dir=state_dir)
            self.assertIsNotNone(env_b)
            assert env_b is not None
            self.assertEqual(env_b["checkpoint_path"], f".agents/artifacts/checkpoints/{cid_b}.md")
            self.assertTrue(env_b["preserve_active_subagents"])


class TestSuccessionProtocol(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.ws = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_subagents_succession_exports(self) -> None:
        """Verify succession utilities are exported in harness.subagents."""
        from harness.subagents import (
            build_custody_transfer_payload,
            build_succession_prompt,
            resolve_self_alias,
            scaffold_successor_generation,
        )

        self.assertTrue(callable(resolve_self_alias))
        self.assertTrue(callable(build_succession_prompt))
        self.assertTrue(callable(build_custody_transfer_payload))
        self.assertTrue(callable(scaffold_successor_generation))

    def test_resolve_self_alias(self) -> None:
        """Verify self-alias resolution across 'self', case variants, env vars, and archetypes."""
        from harness.subagents import resolve_self_alias

        # Baseline mappings (normalized canonical role slugs for built-in dispatch)
        self.assertEqual(resolve_self_alias("coordinator"), "coordinator")
        self.assertEqual(resolve_self_alias("agyis_coordinator"), "coordinator")
        self.assertEqual(resolve_self_alias("architect"), "architect")
        self.assertEqual(resolve_self_alias("flight_director"), "coordinator")
        self.assertEqual(resolve_self_alias("cockpit_director"), "coordinator")
        self.assertEqual(resolve_self_alias("swarm_orchestrator"), "swarm_orchestrator")
        self.assertEqual(resolve_self_alias("builder"), "builder")
        self.assertEqual(resolve_self_alias("reviewer"), "reviewer")
        self.assertEqual(resolve_self_alias("custodian"), "custodian")
        self.assertEqual(resolve_self_alias("auditor"), "auditor")
        self.assertEqual(resolve_self_alias("investigator"), "investigator")
        self.assertEqual(resolve_self_alias("planner"), "planner")
        self.assertEqual(resolve_self_alias("nonexistent_specialist"), "coordinator")

        # Environment variable override test
        old_role = os.environ.get("AGYIS_ROLE")
        try:
            os.environ["AGYIS_ROLE"] = "builder"
            self.assertEqual(resolve_self_alias("self"), "builder")
            self.assertEqual(resolve_self_alias("Self"), "builder")
            self.assertEqual(resolve_self_alias("SELF"), "builder")
            self.assertEqual(resolve_self_alias(None), "builder")
            self.assertEqual(resolve_self_alias(""), "builder")

            os.environ["AGYIS_ROLE"] = "architect"
            self.assertEqual(resolve_self_alias("self"), "architect")
        finally:
            if old_role is not None:
                os.environ["AGYIS_ROLE"] = old_role
            else:
                os.environ.pop("AGYIS_ROLE", None)

    def test_build_succession_prompt_content_and_directives(self) -> None:
        """Verify presence of all 6 boot directives, generations, and work preservation contract."""
        from harness.subagents import build_succession_prompt

        prompt = build_succession_prompt(
            current_gen=1,
            next_gen=2,
            session_id="predecessor-conv-123",
            tokens=231_500,
            plan_path=".agents/artifacts/my_plan.md",
            next_task="Deploy to cluster",
            project_name="Agyis Swarm",
            active_subagents=[{"conversation_id": "sub-1", "role": "builder"}],
        )

        self.assertIn("Generation 1 -> Generation 2", prompt)
        self.assertIn("Generation 2 successor orchestrator", prompt)
        self.assertIn("predecessor-conv-123", prompt)
        self.assertIn("231,500", prompt)
        self.assertIn("Agyis Swarm", prompt)

        # 6 Mandatory Boot Directives
        self.assertIn("1. [ ] **Read Pre-Compaction Checkpoint**", prompt)
        self.assertIn(".agents/artifacts/checkpoints/predecessor-conv-123.md", prompt)
        self.assertIn("2. [ ] **Verify Repository Integrity (AC4 Work Preservation Contract)**", prompt)
        self.assertIn("git checkout -- .", prompt)
        self.assertIn("git reset --hard", prompt)
        self.assertIn("git clean -fd", prompt)
        self.assertIn("3. [ ] **Inspect Active Implementation Plan**", prompt)
        self.assertIn(".agents/artifacts/my_plan.md", prompt)
        self.assertIn("4. [ ] **Assume Subagent Custody**", prompt)
        self.assertIn("In-Flight Subagents (1)", prompt)
        self.assertIn("5. [ ] **Resume Active Phase Immediately**", prompt)
        self.assertIn("Deploy to cluster", prompt)
        self.assertIn("6. [ ] **Autonomous Continuation (Zero Operator Re-prompting)**", prompt)

    def test_build_custody_transfer_payload(self) -> None:
        """Verify structured custody transfer dictionary formatting."""
        from harness.trajectory.compaction_checkpoint import SubagentEntry
        from harness.subagents import build_custody_transfer_payload

        subagents = [
            SubagentEntry(
                conversation_id="conv-1",
                role="builder",
                step_count=10,
                token_count=15000,
                health_zone="HEALTHY",
                recommendation="REUSE",
            ),
            {
                "conversation_id": "conv-2",
                "role": "custodian",
                "step_count": 85,
                "token_count": 82000,
                "health_zone": "RED_ALERT",
                "recommendation": "RETIRE",
            },
        ]

        payload = build_custody_transfer_payload(
            predecessor_id="pred-id-99",
            successor_id="succ-id-100",
            subagents=subagents,
        )

        self.assertEqual(payload["predecessor_id"], "pred-id-99")
        self.assertEqual(payload["successor_id"], "succ-id-100")
        self.assertEqual(payload["active_subagents_count"], 2)
        self.assertEqual(len(payload["entries"]), 2)
        self.assertEqual(payload["entries"][0]["conversation_id"], "conv-1")
        self.assertEqual(payload["entries"][0]["health_zone"], "HEALTHY")
        self.assertEqual(payload["entries"][1]["conversation_id"], "conv-2")
        self.assertEqual(payload["entries"][1]["health_zone"], "RED_ALERT")
        self.assertIn("instructions", payload)

    def test_scaffold_successor_generation(self) -> None:
        """Verify creation of .agents/teamwork/<orchestrator>_gen<next_gen>/ directory."""
        from harness.subagents import scaffold_successor_generation

        path = scaffold_successor_generation(self.ws, orchestrator_role="agyis_coordinator", next_gen=3)
        self.assertTrue(path.is_dir())
        self.assertEqual(path.name, "agyis_coordinator_gen3")
        self.assertTrue(path.parent.is_dir())
        self.assertEqual(path.parent.name, "teamwork")


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
from harness.delivery.workspace_probe import format_command_dictionary
from harness.remote.triage import RemoteTriage
from harness.subagents.routing import CANONICAL_ROUTES, format_route_briefing
from harness.subagents.succession import build_succession_prompt
from harness.trajectory.compaction_checkpoint import (
    GitState,
    SubagentEntry,
    generate_compaction_checkpoint,
    main as checkpoint_main,
)
from harness.utils.plan_parser import is_plan_completed, resolve_active_plan

class TestMarkdownReportHarmonization(unittest.TestCase):
    """Verifies single-width geometric glyphs and clean Markdown output across report generators."""

    def test_compaction_checkpoint_markdown_and_cli_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            plan = ws / ".agents" / "artifacts" / "implementation_plan.md"
            plan.parent.mkdir(parents=True, exist_ok=True)
            plan.write_text(
                "# Test Plan\n\n"
                "## Phase 1: Done\n- [x] Task A\n\n"
                "## Phase 2: Active\n- [x] Task B\n- [ ] Task C\n\n"
                "## Phase 3: Later\n- [ ] Task D\n",
                encoding="utf-8",
            )
            fake_git = GitState("feat/b3", "1234567890abcdef", "1234567", True, ["a.py"], [], "1 file changed")
            fake_subs = [
                SubagentEntry("sub-1", "builder", 5, 1000, "HEALTHY", "KEEP"),
                SubagentEntry("sub-2", "reviewer", 20, 195_000, "AMBER", "MONITOR"),
                SubagentEntry("sub-3", "auditor", 40, 240_000, "RED_ALERT", "COMPACT"),
            ]
            with patch("harness.trajectory.compaction_checkpoint.inspect_git_state", return_value=fake_git), \
                 patch("harness.trajectory.compaction_checkpoint.collect_active_subagents", return_value=fake_subs):
                res = generate_compaction_checkpoint(ws, session_id="sess-brand-1")

            self.assertIn("# ◆ Agyis Compaction & Succession Checkpoint", res.content)
            self.assertIn("● HEALTHY", res.content)
            self.assertIn("▲ AMBER", res.content)
            self.assertIn("✕ RED_ALERT", res.content)
            self.assertIn("◆ COMPLETED", res.content)
            self.assertIn("● IN_PROGRESS", res.content)
            self.assertIn("○ PENDING", res.content)
            self.assertIn("▲ DIRTY", res.content)
            for old in ("🧭", "🟢", "🟡", "🔴", "✅", "🔄", "⏳"):
                self.assertNotIn(old, res.content)

            out_main = io.StringIO()
            with patch.dict(os.environ, {"AGYIS_WORKSPACE_DIR": str(ws)}), patch("sys.stdout", out_main):
                self.assertEqual(checkpoint_main(), 0)
            self.assertIn("● Checkpoint written:", out_main.getvalue())


    def test_succession_triage_routing_and_probe_markdown(self) -> None:
        prompt = build_succession_prompt(1, 2, "sess-1", 235_000, project_name="Agyis")
        self.assertIn("# ◆ Generation 2 Succession Hand-Off (Agyis)", prompt)
        self.assertIn("## Mandatory 6-Step Succession Boot Sequence", prompt)
        self.assertNotIn("🚀", prompt)
        self.assertNotIn("🛠️", prompt)

        raw_triage = (
            "Warning: banner text\n"
            "=== HOST ===\nup 2 days\n"
            "=== RESOURCES ===\nMem: 16G 4G 12G\n"
            "=== PORTS ===\nLISTEN 0 128 0.0.0.0:80 0.0.0.0:*\n"
            "=== SERVICES ===\nactive running unit\n"
            "=== LOGS ===\nlog line 1\n"
        )
        triage_md = RemoteTriage.format_triage_markdown(raw_triage, "prod-vps")
        self.assertIn("### ◆ Remote Triage Report: `prod-vps`", triage_md)
        self.assertIn("#### ▲ Diagnostic & Connection Output", triage_md)
        self.assertIn("#### Host & Resources", triage_md)
        self.assertIn("#### Listening Sockets", triage_md)
        self.assertIn("#### Services Status", triage_md)
        self.assertIn("#### Diagnostic Logs", triage_md)
        self.assertLess(len(triage_md.encode("utf-8")), 2048)
        for old in ("🩺", "⚠️", "💻", "🌐", "⚙️", "📜"):
            self.assertNotIn(old, triage_md)

        briefing = format_route_briefing(CANONICAL_ROUTES[0])
        self.assertIn("─" * 72, briefing)
        self.assertIn("◆ ROUTE A:", briefing)
        self.assertIn("- **Mode**:", briefing)
        self.assertIn("### Stage Transition Dispatch Template (agyis_stage_transition_payload.json)", briefing)
        for old in ("━", "🛫", "📋", "•"):
            self.assertNotIn(old, briefing)

        cmd_block = format_command_dictionary({"test": "pytest -q"})
        self.assertTrue(cmd_block.startswith("# ◆ Project Verification & Native Toolchain\n"))
        self.assertNotIn("🧪", cmd_block)



class TestPlanParserStatusActiveAndInProgress(unittest.TestCase):
    """Covers `status: active`, `- [/]`, and `is_plan_completed` with in-progress checkboxes (#94)."""

    def test_in_progress_and_status_active_markers(self) -> None:
        self.assertFalse(is_plan_completed("- [x] Done\n- [/] In progress\n"))
        self.assertTrue(is_plan_completed("- [x] Done\n* [X] Also done\n"))

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            doc = ws / "ARCHITECTURE_REFACTORING_PLAN.md"
            doc.write_text("---\nstatus: active\n---\n\n# Active Architecture Plan\n", encoding="utf-8")
            resolved, src_type = resolve_active_plan(workspace_root=ws, allow_unmarked_root_plans=False)
            self.assertEqual(resolved, doc)
            self.assertEqual(src_type, "workspace_active_plan")


if __name__ == "__main__":
    unittest.main()

