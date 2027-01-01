# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic Unit Tests for Wave 3.3: <=1.5 KB Regent RE Working-Set Compaction Auto-Hydration.
"""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import types
import unittest
from unittest.mock import patch

import pytest

from harness.commands.checkpoint import _checkpoint_prep
from harness.hooks.pre_invocation_hook import evaluate_pre_invocation
from harness.hooks.pre_invocation_steps import (
    _build_pinning_and_reanchor_steps,
    _refresh_checkpoint_on_compact,
)
from harness.hooks.rea_autopilot import record_rea_open_binary
from harness.trajectory.wakeup_envelope import (
    MAX_RE_HYDRATION_BYTES,
    WAKEUP_SCHEMA_VERSION,
    _format_re_working_set_block,
    format_wakeup_prompt_block,
    get_wakeup_envelope_path,
    read_wakeup_envelope,
    write_wakeup_envelope,
)

pytestmark = pytest.mark.unit


def _make_fake_knowledge_module(manifest: dict) -> types.ModuleType:
    mod = types.ModuleType("harness.re.knowledge")
    mod.get_working_set_manifest = lambda dirtyroom_root=None, *, session_id=None, binary_name=None, limit=30: manifest  # type: ignore[attr-defined]
    return mod


def _make_fake_subagent_status(cid: str, role: str = "research") -> types.SimpleNamespace:
    return types.SimpleNamespace(
        conversation_id=cid,
        role=role,
        liveness_state="ACTIVE",
        is_parked=False,
        heartbeat_age_seconds=1.5,
        last_heartbeat_iso="2026-12-20T12:00:00Z",
        progress_file=None,
    )


class TestReWakeupHydration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir(parents=True, exist_ok=True)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.brain_dir = self.root / "brain"
        self.brain_dir.mkdir(parents=True, exist_ok=True)

        self._env_patch = patch.dict(
            os.environ,
            {
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_DIRTYROOM": "",
                "REA_DIRTYROOM": "",
            },
            clear=False,
        )
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

    def _init_dirtyroom(self) -> tuple[Path, Path]:
        dr = self.ws / ".dirtyroom"
        (dr / "binaries").mkdir(parents=True, exist_ok=True)
        (dr / "symbols").mkdir(parents=True, exist_ok=True)
        db_path = dr / "symbols" / "symbols.db"
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS functions (id INTEGER PRIMARY KEY, name TEXT, va TEXT)")
            conn.execute("INSERT INTO functions (name, va) VALUES ('EntryPoint', '0x140010000')")
            conn.commit()
        finally:
            conn.close()
        bin_path = dr / "binaries" / "app_target.exe"
        bin_path.write_bytes(b"MZ")
        return dr, bin_path

    def test_re_workspace_includes_working_set_open_binary_and_live_subagents(self) -> None:
        _, bin_path = self._init_dirtyroom()
        cid = "cid-re-hydra-1"
        record_rea_open_binary(
            str(bin_path),
            conv_id=cid,
            workspace_dir=self.ws,
            state_dir=self.state_dir,
        )

        manifest = {
            "binary": "app_target.exe",
            "dirtyroom_root": ".dirtyroom",
            "analyzed_total": 47,
            "structs_count": 6,
            "open_unknowns_count": 2,
            "items": [
                ["0x140042a10", "NetChannel::ProcessBunch", "parses header bitflags + seq", True],
                ["0x140042b00", "FUN_140042b00", "dispatches actor channel bunch", False],
            ],
        }
        fake_knowledge = _make_fake_knowledge_module(manifest)
        fake_sub = _make_fake_subagent_status("sub-live-1", role="analyst")

        with (
            patch.dict("sys.modules", {"harness.re.knowledge": fake_knowledge}),
            patch("harness.trajectory.wakeup_envelope._cc.collect_active_subagents", return_value=[]),
            patch("harness.trajectory.wakeup_envelope.probe_subagent_liveness", return_value=[fake_sub]),
        ):
            env = write_wakeup_envelope(
                workspace_dir=self.ws,
                conv_id=cid,
                state_dir=self.state_dir,
                brain_dir=self.brain_dir,
            )

        self.assertEqual(env["schema_version"], WAKEUP_SCHEMA_VERSION)
        self.assertEqual(WAKEUP_SCHEMA_VERSION, 2)
        self.assertEqual(len(env["live_subagents"]), 1)
        self.assertEqual(env["live_subagents"][0]["conversation_id"], "sub-live-1")

        re_ws = env.get("re_working_set")
        self.assertIsInstance(re_ws, dict)
        assert re_ws is not None
        self.assertEqual(re_ws["binary"], "app_target.exe")
        self.assertEqual(re_ws["last_open_binary"], str(bin_path.resolve()))
        self.assertEqual(re_ws["dirtyroom_root"], ".dirtyroom")
        self.assertEqual(re_ws["analyzed_total"], 47)
        self.assertEqual(re_ws["structs_count"], 6)
        self.assertEqual(re_ws["open_unknowns_count"], 2)
        self.assertEqual(len(re_ws["items"]), 2)

        block = format_wakeup_prompt_block(env)
        self.assertIn("[REGENT RE WORKING SET]", block)
        self.assertIn("app_target.exe", block)
        self.assertIn(str(bin_path.resolve()), block)
        self.assertIn("0x140042a10 [cached] NetChannel::ProcessBunch", block)
        self.assertIn("sub-live-1", block)

    def test_fifty_analyzed_vas_truncate_strictly_within_1536_bytes(self) -> None:
        self._init_dirtyroom()
        cid = "cid-re-hydra-50"
        long_items = [
            [
                f"0x1400{i:04x}0",
                f"Namespace::VeryLongSymbolName_{i:02d}",
                f"Detailed analysis summary for procedure {i:02d} " + ("x" * 90),
                (i % 2 == 0),
            ]
            for i in range(50)
        ]
        manifest = {
            "binary": "target_huge.exe",
            "dirtyroom_root": ".dirtyroom",
            "analyzed_total": 50,
            "structs_count": 12,
            "open_unknowns_count": 5,
            "items": long_items,
        }
        fake_knowledge = _make_fake_knowledge_module(manifest)

        with patch.dict("sys.modules", {"harness.re.knowledge": fake_knowledge}):
            env = write_wakeup_envelope(
                workspace_dir=self.ws,
                conv_id=cid,
                state_dir=self.state_dir,
                brain_dir=self.brain_dir,
            )

        re_ws = env["re_working_set"]
        self.assertEqual(len(re_ws["items"]), 30)
        self.assertEqual(re_ws["analyzed_total"], 50)
        for item in re_ws["items"]:
            self.assertLessEqual(len(item[2]), 48)

        re_block = _format_re_working_set_block(re_ws)
        re_bytes = len(re_block.encode("utf-8"))
        self.assertLessEqual(re_bytes, MAX_RE_HYDRATION_BYTES)
        self.assertEqual(MAX_RE_HYDRATION_BYTES, 1536)
        self.assertIn("[REGENT RE WORKING SET]", re_block)
        self.assertIn("more; run agyis re context", re_block)
        self.assertRegex(re_block, r"\+\d+ more; run agyis re context")

    def test_single_shot_post_compaction_consumption(self) -> None:
        self._init_dirtyroom()
        cid = "cid-re-oneshot"
        manifest = {
            "binary": "app_target.exe",
            "dirtyroom_root": ".dirtyroom",
            "analyzed_total": 3,
            "structs_count": 1,
            "open_unknowns_count": 0,
            "items": [["0x140010000", "EntryPoint", "initializes subsystem", True]],
        }
        fake_knowledge = _make_fake_knowledge_module(manifest)
        with patch.dict("sys.modules", {"harness.re.knowledge": fake_knowledge}):
            write_wakeup_envelope(
                workspace_dir=self.ws,
                conv_id=cid,
                state_dir=self.state_dir,
                brain_dir=self.brain_dir,
            )

        alert_file = self.state_dir / f".compaction_alert_{cid}.json"
        steps_1, emitted_1, _ = _build_pinning_and_reanchor_steps(
            role="coordinator",
            conv_id=cid,
            cp_idx=1,
            cp_rel=f".agents/artifacts/checkpoints/{cid}.md",
            max_ctx=200_000,
            has_explicit_step=True,
            step_count=0,
            is_post_compaction=True,
            is_fallback=False,
            state_dir=self.state_dir,
            alert_file=alert_file,
            existing_alert={},
            workspace_dir=self.ws,
        )
        self.assertTrue(emitted_1)
        self.assertTrue(steps_1)
        msg_1 = json.dumps(steps_1[0])
        self.assertIn("[REGENT RE WORKING SET]", msg_1)
        self.assertIn("0x140010000 [cached] EntryPoint", msg_1)

        stored = read_wakeup_envelope(cid, state_dir=self.state_dir, include_consumed=True)
        self.assertIsNotNone(stored)
        assert stored is not None
        self.assertTrue(stored["consumed"])

        steps_2, emitted_2, _ = _build_pinning_and_reanchor_steps(
            role="coordinator",
            conv_id=cid,
            cp_idx=1,
            cp_rel=f".agents/artifacts/checkpoints/{cid}.md",
            max_ctx=200_000,
            has_explicit_step=True,
            step_count=1,
            is_post_compaction=True,
            is_fallback=False,
            state_dir=self.state_dir,
            alert_file=alert_file,
            existing_alert={},
            workspace_dir=self.ws,
        )
        self.assertTrue(emitted_2)
        msg_2 = json.dumps(steps_2[0])
        self.assertNotIn("[REGENT RE WORKING SET]", msg_2)

    def test_non_re_workspace_omits_re_working_set_and_prep_output(self) -> None:
        cid = "cid-non-re"
        args_json = argparse.Namespace(
            plan=None,
            out=None,
            role="coordinator",
            session_id=cid,
            brain_dir=str(self.brain_dir),
            trigger_tokens=200_000,
            note=None,
        )
        buf_json = io.StringIO()
        with redirect_stdout(buf_json):
            rc_json = _checkpoint_prep(args_json, self.ws, is_json=True)
        self.assertEqual(rc_json, 0)
        parsed = json.loads(buf_json.getvalue())
        self.assertNotIn("re_working_set", parsed)
        self.assertNotIn("re_working_set", parsed["envelope"])
        self.assertNotIn("[REGENT RE WORKING SET]", format_wakeup_prompt_block(parsed["envelope"]))

        buf_txt = io.StringIO()
        with redirect_stdout(buf_txt):
            rc_txt = _checkpoint_prep(args_json, self.ws, is_json=False)
        self.assertEqual(rc_txt, 0)
        self.assertNotIn("RE Overlay:", buf_txt.getvalue())

    def test_checkpoint_prep_surfaces_re_working_set_json_and_text(self) -> None:
        self._init_dirtyroom()
        cid = "cid-prep-re"
        manifest = {
            "binary": "app_target.exe",
            "dirtyroom_root": ".dirtyroom",
            "analyzed_total": 9,
            "structs_count": 4,
            "open_unknowns_count": 1,
            "items": [["0x140020000", "Foo", "bar", True]],
        }
        fake_knowledge = _make_fake_knowledge_module(manifest)
        args = argparse.Namespace(
            plan=None,
            out=None,
            role="coordinator",
            session_id=cid,
            brain_dir=str(self.brain_dir),
            trigger_tokens=200_000,
            note=None,
        )
        buf_json = io.StringIO()
        with patch.dict("sys.modules", {"harness.re.knowledge": fake_knowledge}), redirect_stdout(buf_json):
            rc = _checkpoint_prep(args, self.ws, is_json=True)
        self.assertEqual(rc, 0)
        parsed = json.loads(buf_json.getvalue())
        self.assertEqual(parsed["re_working_set"]["analyzed_total"], 9)
        self.assertEqual(parsed["re_working_set"]["structs_count"], 4)

        buf_txt = io.StringIO()
        with patch.dict("sys.modules", {"harness.re.knowledge": fake_knowledge}), redirect_stdout(buf_txt):
            rc_txt = _checkpoint_prep(args, self.ws, is_json=False)
        self.assertEqual(rc_txt, 0)
        self.assertIn("RE Overlay: 9 analyzed VA(s), 4 struct(s)", buf_txt.getvalue())

    def test_v1_envelope_backwards_compatibility(self) -> None:
        cid = "cid-v1-compat"
        v1_env = {
            "schema_version": 1,
            "conversation_id": cid,
            "workspace": str(self.ws),
            "orchestrator_role": "coordinator",
            "checkpoint_path": f".agents/artifacts/checkpoints/{cid}.md",
            "live_subagents": [],
            "preserve_active_subagents": True,
            "consumed": False,
        }
        env_path = get_wakeup_envelope_path(cid, state_dir=self.state_dir)
        env_path.write_text(json.dumps(v1_env), encoding="utf-8")

        loaded = read_wakeup_envelope(cid, state_dir=self.state_dir)
        self.assertIsNotNone(loaded)
        assert loaded is not None
        self.assertEqual(loaded["schema_version"], 1)
        block = format_wakeup_prompt_block(loaded)
        self.assertIn("[AGYIS WAKE-UP ENVELOPE]", block)
        self.assertNotIn("[REGENT RE WORKING SET]", block)

    def test_refresh_checkpoint_on_compact_refreshes_re_working_set_with_fresh_cp(self) -> None:
        self._init_dirtyroom()
        cid = "cid-compact-refresh"
        cp_target = self.ws / ".agents" / "artifacts" / "checkpoints" / f"{cid}.md"
        cp_target.parent.mkdir(parents=True, exist_ok=True)
        cp_target.write_text("# fresh cp\n", encoding="utf-8")

        stale_env = {
            "schema_version": 2,
            "conversation_id": cid,
            "workspace": str(self.ws),
            "consumed": False,
            "note": "keep note",
        }
        get_wakeup_envelope_path(cid, state_dir=self.state_dir).write_text(
            json.dumps(stale_env), encoding="utf-8"
        )

        manifest = {
            "binary": "app_target.exe",
            "dirtyroom_root": ".dirtyroom",
            "analyzed_total": 7,
            "structs_count": 2,
            "open_unknowns_count": 1,
            "items": [["0x140030000", "Bar", "updated on compact", True]],
        }
        fake_knowledge = _make_fake_knowledge_module(manifest)
        with patch.dict("sys.modules", {"harness.re.knowledge": fake_knowledge}):
            _refresh_checkpoint_on_compact(
                payload={"role": "coordinator"},
                conv_id=cid,
                eff_ws=self.ws,
                brain_path=self.brain_dir,
            )

        refreshed = read_wakeup_envelope(cid, state_dir=self.state_dir)
        self.assertIsNotNone(refreshed)
        assert refreshed is not None
        self.assertEqual(refreshed["note"], "keep note")
        self.assertIn("re_working_set", refreshed)
        self.assertEqual(refreshed["re_working_set"]["analyzed_total"], 7)

    def test_fail_open_when_knowledge_module_unavailable(self) -> None:
        self._init_dirtyroom()
        cid = "cid-no-knowledge"
        # Indexed RE workspace fails open when harness.re.knowledge cannot be imported,
        # while _format_re_working_set_block emits "" (zero prompt tokens) for 0-analyzed working set.
        with patch.dict("sys.modules", {"harness.re.knowledge": None}):
            env = write_wakeup_envelope(
                workspace_dir=self.ws,
                conv_id=cid,
                state_dir=self.state_dir,
                brain_dir=self.brain_dir,
            )
        re_ws = env.get("re_working_set")
        self.assertIsInstance(re_ws, dict)
        assert re_ws is not None
        self.assertEqual(re_ws["items"], [])
        self.assertEqual(re_ws["analyzed_total"], 0)
        self.assertEqual(_format_re_working_set_block(re_ws), "")

        # Empty synthetic dirtyroom.db with only test.bin omits re_working_set completely
        empty_ws = self.root / "empty_re_ws"
        sym_dir = empty_ws / ".dirtyroom" / "symbols"
        sym_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(sym_dir / "dirtyroom.db")
        try:
            conn.execute("CREATE TABLE binaries (id INTEGER PRIMARY KEY, name TEXT)")
            conn.execute("CREATE TABLE functions (id INTEGER PRIMARY KEY, name TEXT)")
            conn.execute("INSERT INTO binaries (name) VALUES ('test.bin')")
            conn.commit()
        finally:
            conn.close()
        env_empty = write_wakeup_envelope(
            workspace_dir=empty_ws,
            conv_id="cid-empty-testbin",
            state_dir=self.state_dir,
            brain_dir=self.brain_dir,
        )
        self.assertNotIn("re_working_set", env_empty)

    def test_compound_compact_slash_command_consumes_wakeup_after_checkpoint(self) -> None:
        """Bug 5: `/compact and /resume ...` writes wakeup before CHECKPOINT and consumes it right after."""
        db_dir = self.root / "dbs"
        db_dir.mkdir(parents=True, exist_ok=True)
        cid = "cid-compact-compound"
        db_path = db_dir / f"{cid}.db"
        compound_prompt = "/compact and /resume verify phase 2"

        # 1. Pre-compaction DB state: user submitted compound /compact prompt, no CHECKPOINT yet
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("CREATE TABLE steps (rowid INTEGER PRIMARY KEY, idx INTEGER, step_type INTEGER, step_data TEXT)")
            conn.execute(
                "INSERT INTO steps (idx, step_type, step_data) VALUES (?, ?, ?)",
                (1, 14, json.dumps({"step_type": 14, "prompt": compound_prompt})),
            )
            conn.execute(
                "INSERT INTO steps (idx, step_type, step_data) VALUES (?, ?, ?)",
                (2, 15, json.dumps({"step_type": 15, "token_count": 190_000})),
            )
            conn.commit()
        finally:
            conn.close()

        res_pre = evaluate_pre_invocation(
            {
                "conversationId": cid,
                "workspacePaths": [str(self.ws)],
                "prompt": compound_prompt,
                "role": "coordinator",
                "tokens": 190_000,
            },
            db_dir=db_dir,
            workspace_dir=self.ws,
        )
        self.assertEqual(res_pre, {"injectSteps": []})

        env_before = read_wakeup_envelope(cid, state_dir=self.state_dir, include_consumed=True)
        self.assertIsNotNone(env_before)
        assert env_before is not None
        self.assertFalse(env_before["consumed"])

        # 2. Antigravity writes CHECKPOINT (step_type = 23) and invokes continuation turn
        # where prompt_text / latest_user_prompt STILL starts with `/compact and /resume ...`
        conn = sqlite3.connect(db_path)
        try:
            conn.execute(
                "INSERT INTO steps (idx, step_type, step_data) VALUES (?, ?, ?)",
                (3, 23, json.dumps({"step_type": 23})),
            )
            conn.commit()
        finally:
            conn.close()

        res_post = evaluate_pre_invocation(
            {
                "conversationId": cid,
                "workspacePaths": [str(self.ws)],
                "prompt": compound_prompt,
            },
            db_dir=db_dir,
            workspace_dir=self.ws,
        )
        self.assertTrue(res_post["injectSteps"], "Post-compaction turn must inject anchor + wake-up envelope")
        joined = json.dumps(res_post["injectSteps"])
        self.assertIn("[AGYIS WAKE-UP ENVELOPE]", joined)
        self.assertIn(cid, joined)

        env_after = read_wakeup_envelope(cid, state_dir=self.state_dir, include_consumed=True)
        self.assertIsNotNone(env_after)
        assert env_after is not None
        self.assertTrue(env_after["consumed"])
        self.assertEqual(env_after["consumed_by"], cid)

        # 3. Also verify fallback when payload omits prompt and DB latest_user_prompt carries `/compact and ...`
        cid2 = "cid-compact-compound-dbprompt"
        db_path2 = db_dir / f"{cid2}.db"
        conn2 = sqlite3.connect(db_path2)
        try:
            conn2.execute("CREATE TABLE steps (rowid INTEGER PRIMARY KEY, idx INTEGER, step_type INTEGER, step_data TEXT)")
            conn2.execute(
                "INSERT INTO steps (idx, step_type, step_data) VALUES (?, ?, ?)",
                (1, 14, json.dumps({"step_type": 14, "prompt": compound_prompt})),
            )
            conn2.execute(
                "INSERT INTO steps (idx, step_type, step_data) VALUES (?, ?, ?)",
                (2, 15, json.dumps({"step_type": 15, "token_count": 195_000})),
            )
            conn2.commit()
        finally:
            conn2.close()

        self.assertEqual(
            evaluate_pre_invocation(
                {"conversationId": cid2, "workspacePaths": [str(self.ws)]},
                db_dir=db_dir,
                workspace_dir=self.ws,
            ),
            {"injectSteps": []},
        )
        self.assertIsNotNone(read_wakeup_envelope(cid2, state_dir=self.state_dir, include_consumed=False))

        conn2 = sqlite3.connect(db_path2)
        try:
            conn2.execute(
                "INSERT INTO steps (idx, step_type, step_data) VALUES (?, ?, ?)",
                (3, 23, json.dumps({"step_type": 23})),
            )
            conn2.commit()
        finally:
            conn2.close()

        res_post2 = evaluate_pre_invocation(
            {"conversationId": cid2, "workspacePaths": [str(self.ws)]},
            db_dir=db_dir,
            workspace_dir=self.ws,
        )
        self.assertIn("[AGYIS WAKE-UP ENVELOPE]", json.dumps(res_post2["injectSteps"]))
        env2_after = read_wakeup_envelope(cid2, state_dir=self.state_dir, include_consumed=True)
        self.assertIsNotNone(env2_after)
        assert env2_after is not None
        self.assertTrue(env2_after["consumed"])


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
import sqlite3
from harness.hooks.post_invocation_hook import evaluate_post_invocation
from harness.hooks.pre_invocation_hook import evaluate_pre_invocation
from harness.hooks.pre_invocation_steps import _has_indexed_re_workspace
from harness.trajectory import ROLE_DEEP_EXECUTION
from harness.trajectory.wakeup_envelope import (
    _collect_re_working_set,
    _format_re_working_set_block,
    format_wakeup_prompt_block,
    write_wakeup_envelope,
)

def _create_empty_testbin_dirtyroom(ws: Path) -> Path:
    """Reproduces the exact non-RE dirtyroom.db schema holding only a leftover 0-function test.bin row."""
    dr = ws / ".dirtyroom"
    (dr / "ghidra").mkdir(parents=True, exist_ok=True)
    sym_dir = dr / "symbols"
    sym_dir.mkdir(parents=True, exist_ok=True)
    db_path = sym_dir / "dirtyroom.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE binaries (id INTEGER PRIMARY KEY, name TEXT, path TEXT, bits INTEGER, arch TEXT, format TEXT);
            CREATE TABLE functions (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT, va TEXT);
            CREATE TABLE strings (id INTEGER PRIMARY KEY, binary_id INTEGER, value TEXT);
            CREATE TABLE rtti_classes (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT);
            CREATE TABLE annotations (id INTEGER PRIMARY KEY, binary_id INTEGER, va TEXT, note TEXT);
            CREATE TABLE structs (id INTEGER PRIMARY KEY, binary_id INTEGER, name TEXT);
            CREATE TABLE unknowns (id INTEGER PRIMARY KEY, binary_id INTEGER, status TEXT, summary TEXT);
            CREATE TABLE working_set (id INTEGER PRIMARY KEY, binary_id INTEGER, va TEXT);
            CREATE TABLE packets (id INTEGER PRIMARY KEY, binary_id INTEGER, opcode TEXT);
            INSERT INTO binaries (id, name, path, bits, arch, format) VALUES (1, 'test.bin', '/tmp/test.bin', 64, 'unknown', 'bin');
            """
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


class TestStrictReGatingEmptyDirtyroom(unittest.TestCase):
    """Strict workspace-scoped RE gating suppresses empty test.bin dirtyroom.db and SWE grep mentions."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir(parents=True)
        self.app_dir = self.root / "app"
        self.brain_dir = self.app_dir / "brain"
        self.db_dir = self.app_dir / "conversations"
        self.state_dir = self.root / "state"
        for d in (self.brain_dir, self.db_dir, self.state_dir):
            d.mkdir(parents=True)

        self._env = patch.dict(
            os.environ,
            {
                "HOME": str(self.root),
                "USERPROFILE": str(self.root),
                "AGYIS_APP_DATA_DIR": str(self.app_dir),
                "ANTIGRAVITY_APP_DATA_DIR": str(self.app_dir),
                "AGYIS_BRAIN_DIR": str(self.brain_dir),
                "ANTIGRAVITY_BRAIN_DIR": str(self.brain_dir),
                "AGYIS_HARNESS_STATE_DIR": str(self.state_dir),
                "AGYIS_DIRTYROOM": "",
                "REA_DIRTYROOM": "",
                "AGYIS_RE_ACTIVE": "",
            },
            clear=True,
        )
        self._env.start()
        self.addCleanup(self._env.stop)


    def test_strict_re_gating_suppresses_empty_test_bin_db_and_swe_dirtyroom_mentions(self) -> None:
        """Non-RE workspace with leftover 0-function test.bin dirtyroom.db emits zero RE reminders/working-set/T4."""
        db_path = _create_empty_testbin_dirtyroom(self.ws)
        cid = "60000000-0000-4000-8000-000000000001"
        (self.brain_dir / cid).mkdir(parents=True)

        # 1. PreInvocation / wakeup_envelope reject empty test.bin-only dirtyroom.db
        self.assertFalse(_has_indexed_re_workspace(self.ws))
        self.assertIsNone(_collect_re_working_set(self.ws, cid, state_dir=self.state_dir))
        self.assertEqual(
            _format_re_working_set_block({"binary": "test.bin", "analyzed_total": 0, "items": []}),
            "",
        )

        env = write_wakeup_envelope(
            workspace_dir=self.ws,
            conv_id=cid,
            state_dir=self.state_dir,
            brain_dir=self.brain_dir,
        )
        self.assertNotIn("re_working_set", env)
        block = format_wakeup_prompt_block(env)
        self.assertNotIn("[REGENT RE WORKING SET]", block)
        self.assertNotIn("test.bin", block)

        res_pc = evaluate_pre_invocation(
            {"conversationId": cid, "role": ROLE_DEEP_EXECUTION, "isPostCompaction": True, "checkpoint_index": 1},
            db_dir=self.db_dir,
            workspace_dir=self.ws,
        )
        msg_pc = res_pc["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertNotIn("[AGYIS:RE_TOOLS", msg_pc)
        self.assertNotIn("PSL-RE-001", msg_pc)
        self.assertNotIn("test.bin", msg_pc)

        # 2. PostInvocation T4 stays silent on SWE grep/read mentioning ".dirtyroom" AND when transcriptPath is omitted
        t_swe = self.root / "swe_dirtyroom_grep.jsonl"
        t_swe.write_text(
            "\n".join([
                json.dumps({"type": "USER_INPUT", "content": "Fix .dirtyroom gating in harness/hooks/post_invocation_hook.py"}),
                json.dumps({"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "run_command", "args": {"CommandLine": "grep -rn '.dirtyroom' harness/"}}]}),
            ]) + "\n",
            encoding="utf-8",
        )
        for extra in ({"transcriptPath": str(t_swe)}, {}):
            res_t4_noop = evaluate_post_invocation(
                {
                    "conversationId": cid,
                    "workspacePaths": [str(self.ws)],
                    "initialNumSteps": 60,
                    "totalTokens": 130_000,
                    "maxContextTokens": 200_000,
                    **extra,
                },
                state_dir=self.state_dir,
            )
            self.assertEqual(res_t4_noop, {"injectSteps": [], "terminationBehavior": ""})

        # 3. Once DB contains real indexed functions AND transcript shows real rea MCP activity, gating activates
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("INSERT INTO functions (binary_id, name, va) VALUES (1, 'NetChannel::ProcessBunch', '0x140042a10')")
            conn.commit()
        finally:
            conn.close()
        self.assertTrue(_has_indexed_re_workspace(self.ws))

        t_real_re = self.root / "real_re.jsonl"
        t_real_re.write_text(
            json.dumps({
                "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "call_mcp_tool", "args": {"ServerName": "rea", "ToolName": "procedure_pseudo_code"}}],
            }) + "\n",
            encoding="utf-8",
        )
        res_t4_active = evaluate_post_invocation(
            {
                "conversationId": "60000000-0000-4000-8000-000000000002",
                "workspacePaths": [str(self.ws)],
                "transcriptPath": str(t_real_re),
                "initialNumSteps": 60,
                "totalTokens": 130_000,
                "maxContextTokens": 200_000,
            },
            state_dir=self.state_dir,
        )
        self.assertEqual(len(res_t4_active["injectSteps"]), 1)
        self.assertIn("[AGYIS:RE_MATERIALIZE", res_t4_active["injectSteps"][0]["systemMessage"]["systemMessage"])


if __name__ == "__main__":
    unittest.main()
