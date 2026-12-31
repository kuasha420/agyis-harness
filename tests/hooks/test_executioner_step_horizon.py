# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic test suite for Issue #109 (Checkpoint-Aware Soft Horizon Advisories, Replacing Cumulative 45/50 Hard Blocks).

Tests:
1. Cumulative steps 40/45/50 do NOT block healthy <80% workers in anti_loop_hook, fence_gates, or pre_invocation_hook.
2. Checkpoint step 80 (SOFT_CHECKPOINT_STEP_ADVISORY) emits non-blocking [AGYIS CHECKPOINT HORIZON ADVISORY: ...] in pre_invocation_hook.
3. Native slash commands bypass checkpoint horizon advisory injection.
4. Non-executioner roles (flight_director, forensic_auditor) are exempt from executioner horizon advisories.
5. Token proximity guard step horizon terminal gauge emits [CHECKPOINT HORIZON: {step_count}/80 STEPS] at >= 80 checkpoint steps.
6. Benchmark SLA: Complete test suite passes in <0.20s.
"""

from __future__ import annotations

import io
import os
from pathlib import Path
import tempfile
import time
import unittest
import unittest.mock

from harness.hooks.anti_loop_hook import (
    EXECUTIONER_HORIZON_STEPS as ANTI_LOOP_HORIZON_STEPS,
    ROLE_DEEP_EXECUTION as ANTI_LOOP_ROLE_DEEP_EXECUTION,
    ROLE_FLIGHT_DIRECTOR as ANTI_LOOP_ROLE_FLIGHT_DIRECTOR,
    ROLE_FORENSIC_AUDITOR as ANTI_LOOP_ROLE_FORENSIC_AUDITOR,
    STEP_INTERRUPT_THRESHOLD,
    check_anti_loop,
    handle_pre_tool_use,
)
from harness.hooks.completion_fence_hook import (
    EXECUTIONER_HORIZON_STEPS,
    ROLE_DEEP_EXECUTION as FENCE_ROLE_DEEP_EXECUTION,
    ROLE_FLIGHT_DIRECTOR as FENCE_ROLE_FLIGHT_DIRECTOR,
    ROLE_FORENSIC_AUDITOR as FENCE_ROLE_FORENSIC_AUDITOR,
    check_pre_tool_use,
)
from harness.hooks.pre_invocation_hook import (
    EXECUTIONER_HORIZON_STEPS as PRE_INVOCATION_HORIZON_STEPS,
    ROLE_DEEP_EXECUTION as PRE_ROLE_DEEP_EXECUTION,
    ROLE_FLIGHT_DIRECTOR as PRE_ROLE_FLIGHT_DIRECTOR,
    SOFT_CHECKPOINT_STEP_ADVISORY,
    evaluate_pre_invocation,
)
from harness.hooks.token_proximity_guard import (
    format_terminal_gauge,
    run_token_proximity_guard,
)
from tests._ci_timing import ci_budget


class TestExecutionerStepHorizon(unittest.TestCase):
    """Hermetic unit test suite for Issue #109 Checkpoint-Aware Soft Horizon Advisories."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace_dir = Path(self.temp_dir.name)
        self.orig_role = os.environ.get("AGYIS_ROLE")
        self.orig_agent_role = os.environ.get("AGYIS_ROLE")
        os.environ.pop("AGYIS_ROLE", None)
        os.environ.pop("AGYIS_ROLE", None)

    def tearDown(self) -> None:
        if self.orig_role is not None:
            os.environ["AGYIS_ROLE"] = self.orig_role
        else:
            os.environ.pop("AGYIS_ROLE", None)
        if self.orig_agent_role is not None:
            os.environ["AGYIS_ROLE"] = self.orig_agent_role
        else:
            os.environ.pop("AGYIS_ROLE", None)
        self.temp_dir.cleanup()

    def test_horizon_constants_unified_at_80_checkpoint_steps(self) -> None:
        """Retired 45/50 hard fences now align cleanly with SOFT_CHECKPOINT_STEP_ADVISORY = 80."""
        self.assertEqual(SOFT_CHECKPOINT_STEP_ADVISORY, 80)
        self.assertEqual(STEP_INTERRUPT_THRESHOLD, SOFT_CHECKPOINT_STEP_ADVISORY)
        self.assertEqual(ANTI_LOOP_HORIZON_STEPS, SOFT_CHECKPOINT_STEP_ADVISORY)
        self.assertEqual(EXECUTIONER_HORIZON_STEPS, SOFT_CHECKPOINT_STEP_ADVISORY)
        self.assertEqual(PRE_INVOCATION_HORIZON_STEPS, SOFT_CHECKPOINT_STEP_ADVISORY)

    # 1. Steps 40/45/50 remain unblocked for healthy agents
    def test_steps_40_45_50_remain_unblocked_for_healthy_executioner(self) -> None:
        """Healthy executioners at cumulative steps 40, 45, 50 are never hard-blocked."""
        for step in (40, 45, 50):
            with self.subTest(step=step):
                pre = evaluate_pre_invocation(
                    {"step_count": step, "role": PRE_ROLE_DEEP_EXECUTION},
                    workspace_dir=self.workspace_dir,
                )
                for item in pre.get("injectSteps", []):
                    msg = str(item.get("systemMessage", {}).get("systemMessage", "")) if isinstance(item.get("systemMessage"), dict) else str(item.get("systemMessage", ""))
                    self.assertNotIn("HORIZON WARNING", msg)
                    self.assertNotIn("HORIZON INTERRUPT", msg)
                    self.assertNotIn("CHECKPOINT HORIZON ADVISORY", msg)

                sweep = check_anti_loop(
                    "list_dir",
                    {"DirectoryPath": "/workspace"},
                    conv_id=f"test-healthy-step-{step}",
                    state_dir=self.workspace_dir,
                    step_count=step,
                    role=ANTI_LOOP_ROLE_DEEP_EXECUTION,
                )
                self.assertEqual(sweep.get("decision"), "allow")

                edit = check_pre_tool_use(
                    "edit_file",
                    {"TargetFile": "/workspace/src/app.py"},
                    conv_id=f"test-healthy-edit-{step}",
                    state_dir=self.workspace_dir,
                    step_count=step,
                    role=FENCE_ROLE_DEEP_EXECUTION,
                )
                self.assertEqual(edit.get("decision"), "allow")

    # 2. Step 80 soft checkpoint horizon advisory injection
    def test_step_80_soft_checkpoint_advisory_injection(self) -> None:
        """Checkpoint step count 80 emits non-blocking [AGYIS CHECKPOINT HORIZON ADVISORY] systemMessage."""
        payload = {
            "step_count": SOFT_CHECKPOINT_STEP_ADVISORY,
            "role": PRE_ROLE_DEEP_EXECUTION,
        }
        res = evaluate_pre_invocation(payload, workspace_dir=self.workspace_dir)
        inject_steps = res.get("injectSteps", [])
        self.assertEqual(len(inject_steps), 1)
        self.assertIn("systemMessage", inject_steps[0])
        self.assertNotIn("ephemeralMessage", inject_steps[0])
        msg = inject_steps[0]["systemMessage"]["systemMessage"]
        self.assertIn(f"[AGYIS:HORIZON step=80/{SOFT_CHECKPOINT_STEP_ADVISORY} action=verify_diff_and_checkpoint]", msg)

    def test_step_80_native_slash_command_bypass(self) -> None:
        """Native slash commands (/compact, /plan, /goal) bypass Checkpoint step 80 advisory injection."""
        for cmd in ("/compact", "/plan", "/goal", "/boost", "/teamwork-preview"):
            with self.subTest(cmd=cmd):
                payload = {
                    "step_count": SOFT_CHECKPOINT_STEP_ADVISORY,
                    "role": PRE_ROLE_DEEP_EXECUTION,
                    "prompt": f"{cmd} test",
                }
                res = evaluate_pre_invocation(payload, workspace_dir=self.workspace_dir)
                self.assertEqual(res, {"injectSteps": []})

    # 3. Anti-loop & completion fence remain non-blocking at step 80
    def test_step_80_exploratory_sweep_and_edits_remain_allowed_with_soft_advisory(self) -> None:
        """Anti-loop & completion fence emit soft advisories without denying healthy agents at step >= 80."""
        payload = {
            "conversationId": "test-soft-horizon-payload",
            "toolCall": {"name": "list_dir", "args": {"DirectoryPath": "/workspace"}},
            "step_count": 84,
            "role": "deep_execution",
        }
        self.assertEqual(handle_pre_tool_use(payload, state_dir=self.workspace_dir).get("decision"), "allow")

        import contextlib
        import io
        from harness.hooks.wire_compat import drain_pending_advisories

        for tool in ("write_to_file", "replace_file_content", "edit_file"):
            with self.subTest(tool=tool):
                err_buf = io.StringIO()
                with contextlib.redirect_stderr(err_buf):
                    res = check_pre_tool_use(
                        tool,
                        {"TargetFile": "/workspace/src/app.py", "CodeContent": "# update"},
                        conv_id="test-soft-fence-80",
                        state_dir=self.workspace_dir,
                        step_count=80,
                        role=FENCE_ROLE_DEEP_EXECUTION,
                    )
                self.assertEqual(res, {"decision": "allow"})
                self.assertIn("[AGYIS:HORIZON step=80/80", err_buf.getvalue())
                # Deduplicated horizon injection path: fence_gates logs to stderr only; PreInvocation owns injectSteps
                queued = drain_pending_advisories("test-soft-fence-80", state_dir=self.workspace_dir)
                self.assertEqual(queued, [])

    def test_non_executioner_roles_exempt_from_checkpoint_horizon_advisories(self) -> None:
        """Non-executioner roles (flight_director, forensic_auditor) stay allow with no executioner fence."""
        for role in (FENCE_ROLE_FLIGHT_DIRECTOR, FENCE_ROLE_FORENSIC_AUDITOR):
            with self.subTest(role=role):
                self.assertEqual(
                    check_anti_loop(
                        "list_dir",
                        {"DirectoryPath": "/workspace"},
                        conv_id=f"test-exempt-{role}",
                        state_dir=self.workspace_dir,
                        step_count=85,
                        role=role,
                    ).get("decision"),
                    "allow",
                )
                res = check_pre_tool_use(
                    "write_to_file",
                    {"TargetFile": "/workspace/plan.md", "CodeContent": "# plan"},
                    conv_id=f"test-exempt-{role}-85",
                    state_dir=self.workspace_dir,
                    step_count=85,
                    role=role,
                )
                self.assertEqual(res, {"decision": "allow"})

    def test_work_preservation_on_soft_advisory(self) -> None:
        """Soft advisories never alter or revert local workspace files."""
        sample_file = self.workspace_dir / "preserved_work.py"
        sample_file.write_text("# precious in-flight modification\n", encoding="utf-8")

        res = check_pre_tool_use(
            "write_to_file",
            {"TargetFile": str(sample_file), "CodeContent": "# new content"},
            conv_id="test-work-preservation",
            state_dir=self.workspace_dir,
            step_count=85,
            role=FENCE_ROLE_DEEP_EXECUTION,
        )
        self.assertEqual(res.get("decision"), "allow")
        self.assertEqual(sample_file.read_text(encoding="utf-8"), "# precious in-flight modification\n")

    # 4. Token proximity guard step horizon terminal gauge awareness
    def test_token_proximity_guard_gauge_includes_checkpoint_horizon_tag(self) -> None:
        """format_terminal_gauge includes [CHECKPOINT HORIZON: {step_count}/80 STEPS] when step >= 80 for executioner."""
        gauge_80 = format_terminal_gauge(tokens=1000, step_count=80, role="deep_execution")
        self.assertIn("[CHECKPOINT HORIZON: 80/80 STEPS]", gauge_80)

        gauge_85 = format_terminal_gauge(tokens=2000, step_count=85, role="deep_execution")
        self.assertIn("[CHECKPOINT HORIZON: 85/80 STEPS]", gauge_85)

        gauge_coord = format_terminal_gauge(tokens=1000, step_count=85, role="flight_director")
        self.assertNotIn("[CHECKPOINT HORIZON:", gauge_coord)

        gauge_45 = format_terminal_gauge(tokens=1000, step_count=45, role="deep_execution")
        self.assertNotIn("[CHECKPOINT HORIZON:", gauge_45)

    def test_run_token_proximity_guard_emits_checkpoint_horizon_gauge_to_stderr(self) -> None:
        """run_token_proximity_guard emits gauge with checkpoint horizon tag when checkpoint steps >= 80."""
        err_stream = io.StringIO()
        payload = {
            "conversationId": "test-proximity-horizon",
            "step_count": 82,
            "role": "deep_execution",
        }
        res = run_token_proximity_guard(payload, stderr=err_stream)
        self.assertEqual(res, {"decision": "allow"})
        output = err_stream.getvalue()
        self.assertIn("[CHECKPOINT HORIZON: 82/80 STEPS]", output)
        self.assertIn("[AGYIS TOKEN GAUGE]", output)


class TestStepHorizonBenchmark(unittest.TestCase):
    """Asserts that all step horizon evaluations execute well under 0.20s."""

    def test_complete_horizon_benchmark_sla(self) -> None:
        """50 iterations of pre-invocation, anti-loop, and completion fence execute in <0.20s."""
        t0 = time.perf_counter()

        for step in (45, 50, 80):
            evaluate_pre_invocation({"step_count": step, "role": "deep_execution"})
            check_anti_loop("list_dir", {"DirectoryPath": "/tmp"}, step_count=step, role="deep_execution")
            check_pre_tool_use("write_to_file", {"TargetFile": "/tmp/test.py"}, step_count=step, role="deep_execution")
            format_terminal_gauge(tokens=10000, step_count=step, role="deep_execution")

        elapsed = time.perf_counter() - t0
        self.assertLess(
            elapsed,
            ci_budget(0.20),
            f"Step horizon cycle evaluation took {elapsed:.4f}s (SLA is <0.20s)",
        )


class TestCheckpointStepHorizonSqliteResolution(unittest.TestCase):
    """#110.3: All hooks resolve checkpoint-scoped step counts from SQLite across checkpoints."""

    def test_resolve_checkpoint_step_count_accepts_new_and_legacy_payload_keys(self) -> None:
        """resolve_checkpoint_step_count accepts checkpoint_steps/checkpointSteps and legacy epoch_steps/epochSteps."""
        from harness.trajectory.sqlite_reader import resolve_checkpoint_step_count

        self.assertEqual(resolve_checkpoint_step_count({"checkpoint_steps": 12, "stepIdx": 99}), 12)
        self.assertEqual(resolve_checkpoint_step_count({"checkpointSteps": "34", "stepIdx": 99}), 34)
        self.assertEqual(resolve_checkpoint_step_count({"epoch_steps": 19, "stepIdx": 99}), 19)
        self.assertEqual(resolve_checkpoint_step_count({"epochSteps": "42", "stepIdx": 99}), 42)
        self.assertEqual(resolve_checkpoint_step_count({"checkpoint_steps": 10, "epoch_steps": 90}), 10)

    def test_hooks_use_sqlite_checkpoint_steps_when_cumulative_step_exceeds_horizon(self) -> None:
        import json
        import sqlite3
        from harness.trajectory.sqlite_reader import clear_locked_conversations, resolve_checkpoint_step_count

        with tempfile.TemporaryDirectory() as tmpdir:
            db_dir = Path(tmpdir)
            conv_id = "test-checkpoint-steps-ssot"
            db_path = db_dir / f"{conv_id}.db"
            conn = sqlite3.connect(db_path)
            try:
                conn.execute("CREATE TABLE steps (rowid INTEGER PRIMARY KEY, idx INTEGER, step_data TEXT)")
                for i in range(1, 126):
                    st = 23 if i == 100 else 15
                    conn.execute(
                        "INSERT INTO steps (idx, step_data) VALUES (?, ?)",
                        (i, json.dumps({"step_type": st, "token_count": 25000})),
                    )
                conn.commit()
            finally:
                conn.close()

            try:
                payload = {"conversationId": conv_id, "stepIdx": 125, "role": "deep_execution"}
                with unittest.mock.patch(
                    "harness.trajectory.sqlite_reader.get_conversations_dir", return_value=db_dir
                ):
                    self.assertEqual(resolve_checkpoint_step_count(payload, conv_id=conv_id, db_dir=db_dir), 25)
                    anti_res = check_anti_loop(
                        "list_dir", {"DirectoryPath": "/workspace"}, conv_id=conv_id, state_dir=db_dir, payload=payload
                    )
                    self.assertEqual(anti_res, {"decision": "allow"})
                    fence_res = check_pre_tool_use(
                        "write_to_file", {"TargetFile": "/workspace/a.py"}, payload=payload, conv_id=conv_id, state_dir=db_dir
                    )
                    self.assertEqual(fence_res, {"decision": "allow"})
                    pre_res = evaluate_pre_invocation(payload, workspace_dir=db_dir, db_dir=db_dir)
                    self.assertEqual(pre_res, {"injectSteps": []})

                    # Add 55 more rows in current checkpoint -> checkpoint_steps = 80 (exact soft horizon trigger)
                    conn = sqlite3.connect(db_path)
                    try:
                        for i in range(126, 181):
                            conn.execute(
                                "INSERT INTO steps (idx, step_data) VALUES (?, ?)",
                                (i, json.dumps({"step_type": 15, "token_count": 25000})),
                            )
                        conn.commit()
                    finally:
                        conn.close()

                    payload_over = {"conversationId": conv_id, "stepIdx": 180, "role": "deep_execution"}
                    self.assertEqual(resolve_checkpoint_step_count(payload_over, conv_id=conv_id, db_dir=db_dir), 80)
                    with unittest.mock.patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(db_dir)}):
                        anti_over = check_anti_loop(
                            "list_dir", {"DirectoryPath": "/workspace"}, conv_id=conv_id, state_dir=db_dir, payload=payload_over
                        )
                        self.assertEqual(anti_over, {"decision": "allow"})
                        fence_over = check_pre_tool_use(
                            "write_to_file", {"TargetFile": "/workspace/a.py"}, payload=payload_over, conv_id=conv_id, state_dir=db_dir
                        )
                        self.assertEqual(fence_over, {"decision": "allow"})
                        pre_over = evaluate_pre_invocation(payload_over, workspace_dir=db_dir, db_dir=db_dir)
                    step_msgs = [
                        (s.get("systemMessage", {}).get("systemMessage", "") if isinstance(s.get("systemMessage"), dict) else "")
                        for s in pre_over.get("injectSteps", [])
                    ]
                    self.assertEqual(len(step_msgs), 1)
                    self.assertTrue(any("[AGYIS:HORIZON step=80/80 action=verify_diff_and_checkpoint]" in m for m in step_msgs))
            finally:
                clear_locked_conversations()

    def test_batched_non_planner_steps_do_not_inflate_invocation_horizon(self) -> None:
        """P1: Parallel/batched step_type 132/101 rows do not inflate step_type=15 invocation horizon."""
        import json
        import sqlite3
        from harness.trajectory.sqlite_reader import (
            clear_locked_conversations,
            read_db_trajectory_state,
            resolve_checkpoint_invocation_count,
            resolve_checkpoint_step_count,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            db_dir = Path(tmpdir)
            conv_id = "test-batched-invocation-horizon"
            db_path = db_dir / f"{conv_id}.db"
            conn = sqlite3.connect(db_path)
            try:
                conn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, step_data TEXT)")
                conn.execute("INSERT INTO steps VALUES (10, 23, ?)", (json.dumps({"step_type": 23}),))
                idx = 11
                for _ in range(15):
                    conn.execute("INSERT INTO steps VALUES (?, 15, ?)", (idx, json.dumps({"step_type": 15, "token_count": 30_000})))
                    idx += 1
                for _ in range(90):
                    conn.execute("INSERT INTO steps VALUES (?, 132, ?)", (idx, json.dumps({"step_type": 132})))
                    idx += 1
                for _ in range(40):
                    conn.execute("INSERT INTO steps VALUES (?, 101, ?)", (idx, json.dumps({"step_type": 101})))
                    idx += 1
                conn.commit()
            finally:
                conn.close()

            try:
                metrics = read_db_trajectory_state(conv_id, db_dir=db_dir)
                self.assertEqual(metrics.checkpoint_steps, 145)
                self.assertEqual(metrics.checkpoint_invocations, 15)

                payload = {
                    "conversationId": conv_id,
                    "stepIdx": 155,
                    "maxContextTokens": 512_000,
                    "role": "deep_execution",
                }
                self.assertEqual(resolve_checkpoint_step_count(payload, conv_id=conv_id, db_dir=db_dir), 145)
                self.assertEqual(resolve_checkpoint_invocation_count(payload, conv_id=conv_id, db_dir=db_dir), 15)

                with unittest.mock.patch(
                    "harness.trajectory.sqlite_reader.get_conversations_dir", return_value=db_dir
                ), unittest.mock.patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(db_dir)}):
                    pre_res = evaluate_pre_invocation(payload, workspace_dir=db_dir, db_dir=db_dir)
                    pre_msgs = [
                        (s.get("systemMessage", {}).get("systemMessage", "") if isinstance(s.get("systemMessage"), dict) else "")
                        for s in pre_res.get("injectSteps", [])
                    ]
                    self.assertFalse(any("CHECKPOINT HORIZON" in m for m in pre_msgs))
                    self.assertEqual(
                        check_anti_loop("list_dir", {"DirectoryPath": "/ws"}, conv_id=conv_id, state_dir=db_dir, payload=payload),
                        {"decision": "allow"},
                    )
                    self.assertEqual(
                        check_pre_tool_use("edit_file", {"TargetFile": "/ws/a.py"}, payload=payload, conv_id=conv_id, state_dir=db_dir),
                        {"decision": "allow"},
                    )

                    # Add 145 more PLANNER_RESPONSE (step_type=15) rows -> 160 invocations total
                    conn = sqlite3.connect(db_path)
                    try:
                        for _ in range(145):
                            conn.execute("INSERT INTO steps VALUES (?, 15, ?)", (idx, json.dumps({"step_type": 15, "token_count": 30_000})))
                            idx += 1
                        conn.commit()
                    finally:
                        conn.close()

                    self.assertEqual(resolve_checkpoint_invocation_count(payload, conv_id=conv_id, db_dir=db_dir), 160)
                    pre_160 = evaluate_pre_invocation(payload, workspace_dir=db_dir, db_dir=db_dir)
                    msgs_160 = [
                        (s.get("systemMessage", {}).get("systemMessage", "") if isinstance(s.get("systemMessage"), dict) else "")
                        for s in pre_160.get("injectSteps", [])
                    ]
                    self.assertTrue(any("[AGYIS:HORIZON step=160/160 action=verify_diff_and_checkpoint]" in m for m in msgs_160))

                    # Synthetic DB lacking step_type=15 falls back cleanly to resolve_checkpoint_step_count
                    syn_cid = "test-synthetic-no-planner"
                    syn_conn = sqlite3.connect(db_dir / f"{syn_cid}.db")
                    try:
                        syn_conn.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_data TEXT)")
                        for j in range(1, 20):
                            syn_conn.execute("INSERT INTO steps VALUES (?, ?)", (j, json.dumps({"tool_name": "edit_file"})))
                        syn_conn.commit()
                    finally:
                        syn_conn.close()
                    self.assertEqual(resolve_checkpoint_invocation_count({}, conv_id=syn_cid, db_dir=db_dir), 19)
            finally:
                clear_locked_conversations()


if __name__ == "__main__":
    unittest.main()
