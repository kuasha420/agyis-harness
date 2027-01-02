#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Flight 051 Overview UX, alert resolution, blockers, and harvest dedup."""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest

import pytest

from harness.fleet.board_db import (
    FleetBoardDB,
    _build_alerts,
    _render_fleet_ledger,
    deduplicate_harvests,
    extract_harvest_fail_reason,
    wait_for_board_event,
)
from harness.fleet.board_mentions import parse_post
from harness.fleet.board_views import MAX_LEDGER_INSPECT_BYTES
from tests.fleet.test_fleet_board_assets import BOARD_DIR, _MOCK_DOM_FACTORY_JS
from tests.helpers.fixtures import require_node

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

_UX_ALERTS_DOM_JS = r"""
const { createFleetBoardApp, parseTags, buildDoneTracker, isTaskDone, dedupeHarvests } = require("./app.js");
const { createFleetBridge } = require("./bridge.js");

(async () => {
  const { byId, doc, win } = createBoardDom("?token=tok_ux_1");
  const bridge = createFleetBridge(win, doc, async () => ({ ok: true, status: 200, async json(){ return { unchanged: true }; } }));
  const app = createFleetBoardApp({ doc, win, bridge, autoPoll: false });

  // 1) parseTags handles [blocker] / [need-human], ignores code spans and kind="brief" (even with stale boolean flags)
  const pBrief = parseTags({ kind: "brief", text: "@pod-a finish; post [done], [stall], or [blocker] / [need-human]" });
  if (pBrief.length !== 0) throw new Error("Brief falsely triggered tags: " + JSON.stringify(pBrief));
  const pBriefFlags = parseTags({ kind: "brief", is_done: true, is_stall: true, is_blocker: true, text: "@pod-a brief" });
  if (pBriefFlags.length !== 0) throw new Error("Brief with boolean flags falsely triggered tags: " + JSON.stringify(pBriefFlags));
  const pCode = parseTags({ kind: "post", text: "Use `[blocker]` or `[need-human]` or ```\n[blocker]\n``` when stuck" });
  if (pCode.length !== 0) throw new Error("Code-spanned blocker falsely triggered tags: " + JSON.stringify(pCode));
  const pBlk = parseTags({ kind: "post", text: "@coordinator [blocker] missing credentials" });
  if (!pBlk.includes("blocker")) throw new Error("Real [blocker] missed: " + JSON.stringify(pBlk));
  const pHuman = parseTags({ kind: "post", text: "@coordinator [need-human] manual 2FA prompt" });
  if (!pHuman.includes("blocker")) throw new Error("Real [need-human] missed: " + JSON.stringify(pHuman));

  // 2) Flight 051 live scenario: 4 pods posted [done] (#47,#49,#52,#53) and parked in waiting; coordinator working -> 4/5 emerald progress
  const flight051 = {
    etag: "etag-f051-1",
    fleet: { fleet_id: "fleet_b15b358696", title: "Flight 051 Overnight", status: "active" },
    fleets: [{ fleet_id: "fleet_b15b358696", title: "Flight 051 Overnight", status: "active" }],
    nodes: [
      { alias: "desktop", is_local: true, role: "anchor", ring: "ring1", reachable: true },
      { alias: "laptop", is_local: false, role: "worker", ring: "ring3", reachable: true },
      { alias: "steamdeck", is_local: false, role: "handheld", ring: "ring3", reachable: true },
    ],
    plan: {
      goal: { title: "Flight 051 Convergence", line: "4 pods build + coordinator harvests" },
      tasks: {
        coordinator: { title: "Harvest & certify", node: "desktop", status: "working" },
        "pod-desktop-a": "Fix parser",
        "pod-desktop-imani": "Audit templates",
        "pod-laptop-b": "Harden driver",
        "pod-deck-c": "Verify CLI",
      },
      threads: [
        {
          id: "t-main",
          title: "Flight 051 Pods",
          tasks: ["coordinator", "pod-desktop-a", "pod-desktop-imani", "pod-laptop-b", "pod-deck-c"],
        },
      ],
    },
    members: [
      { name: "coordinator", node_alias: "desktop", local: 1, role: "coordinator", ring: "ring1", state: "working", activity: "Harvesting branches" },
      { name: "pod-desktop-a", node_alias: "desktop", local: 1, role: "worker", ring: "ring1", state: "waiting", activity: "Idle after [done]" },
      { name: "pod-desktop-imani", node_alias: "desktop", local: 1, role: "worker", ring: "ring1", state: "waiting", activity: "Idle after [done]" },
      { name: "pod-laptop-b", node_alias: "laptop", local: 0, role: "worker", ring: "ring3", state: "waiting", activity: "Idle after [done]" },
      { name: "pod-deck-c", node_alias: "steamdeck", local: 0, role: "worker", ring: "ring3", state: "waiting", activity: "Idle after [done]" },
    ],
    messages: [
      { seq: 1, agent: "coordinator", channel: "main", kind: "brief", text: "@pod-desktop-a @pod-desktop-imani @pod-laptop-b @pod-deck-c start; post [done] or [blocker]", mentions: ["pod-desktop-a", "pod-desktop-imani", "pod-laptop-b", "pod-deck-c"], is_done: false, is_stall: false, is_blocker: false },
      { seq: 47, agent: "pod-desktop-a", channel: "main", kind: "done", is_done: true, text: "@coordinator [done] parser landed", mentions: ["coordinator"] },
      { seq: 48, agent: "monitor", channel: "main", kind: "stall", is_stall: true, text: "@pod-deck-c [stall] silent 5m", mentions: ["pod-deck-c"] },
      { seq: 49, agent: "pod-deck-c", channel: "main", kind: "done", is_done: true, text: "@coordinator [done] CLI green after @pod-desktop-a", mentions: ["coordinator", "pod-desktop-a"] },
      { seq: 51, agent: "pod-desktop-imani", channel: "main", kind: "blocker", is_blocker: true, text: "@coordinator [need-human] scaffold_templates.py exceeds AFF cap", mentions: ["coordinator"] },
      { seq: 52, agent: "pod-desktop-imani", channel: "main", kind: "done", is_done: true, text: "@coordinator [done] templates fixed", mentions: ["coordinator"] },
      { seq: 53, agent: "pod-laptop-b", channel: "main", kind: "done", is_done: true, text: "@coordinator [done] driver hardened", mentions: ["coordinator"] },
      { seq: 54, agent: "monitor", channel: "main", kind: "stall", is_stall: true, text: "@coordinator [stall] #47 unaddressed", mentions: ["coordinator"] },
    ],
    harvests: [
      { id: 1, worker_name: "pod-laptop-b", branch_name: "", status: "failed", gate2_verdict: "FAIL" },
      { id: 2, worker_name: "pod-laptop-b", branch_name: "fleet/fleet_b15b358696/pod-laptop-b", status: "landed", gate2_verdict: "PASS" },
      { id: 3, worker_name: "pod-desktop-imani", branch_name: "fleet/fleet_b15b358696/pod-desktop-imani", status: "failed", gate2_verdict: "FAIL" },
    ],
    alerts: [
      { id: "blocker_post:60", kind: "blocker_post", severity: "error", seq: 51, member: "pod-desktop-imani", title: "Blocker (pod-desktop-imani)", message: "@coordinator [need-human] scaffold_templates.py exceeds AFF cap" },
      { kind: "harvest_fail", severity: "error", member: "pod-desktop-imani", branch_name: "fleet/fleet_b15b358696/pod-desktop-imani", message: "Gate 2 failed for pod-desktop-imani (audit_aff exit 1: scripts/tools/scaffold_templates.py:160)" },
    ],
  };

  app.applySnapshot(flight051);
  const goalTxt = collectText(byId["ov-goal"]);
  if (!goalTxt.includes("4/5")) throw new Error("Overview did not count 4 waiting+[done] pods as 4/5: " + goalTxt);
  const ringFg = walk(byId["ov-goal"]).find((n) => n.classList?.contains("goal-ring-fg"));
  if (!ringFg || !ringFg.classList.contains("is-done") || ringFg.getAttribute("stroke-dasharray") !== "0.80 1") {
    throw new Error("Goal ring not emerald 0.80 1: cls=" + ringFg?.getAttribute("class") + " dash=" + ringFg?.getAttribute("stroke-dasharray"));
  }
  const doneDots = walk(byId["ov-threads"]).filter((n) => n.classList?.contains("dot-done"));
  if (doneDots.length !== 4) throw new Error("Expected 4 emerald dot-done dots in Plan Threads, got: " + doneDots.length);
  if (!collectText(byId["ov-threads"]).includes("4/5")) throw new Error("Thread card missing 4/5 count");

  // Overview deduplicated harvests: pod-laptop-b appears ONCE with PASS, pod-desktop-imani ONCE with FAIL
  const harvestCards = walk(byId["ov-harvests"]).filter((n) => n.classList?.contains("harvest-card"));
  if (harvestCards.length !== 2) throw new Error("Expected 2 deduplicated harvest cards, got: " + harvestCards.length);
  const lapCard = harvestCards.find((c) => collectText(c).includes("pod-laptop-b"));
  if (!lapCard || !collectText(lapCard).includes("Gate 2: PASS")) throw new Error("pod-laptop-b harvest did not keep latest PASS: " + collectText(lapCard));

  // Overview alerts: blocker_post renders pill-danger [blocker], harvest_fail renders real failing gate detail
  const alertRows = byId["ov-alerts"].children;
  if (alertRows.length !== 2) throw new Error("Expected 2 Overview alert rows, got: " + alertRows.length);
  const blkPill = walk(alertRows[0]).find((n) => n.classList?.contains("pill-danger") && !n.classList.contains("hidden") && n.textContent === "[blocker]");
  if (!blkPill) throw new Error("Overview blocker_post missing visible pill-danger [blocker]");
  const ovAlertTxt = collectText(byId["ov-alerts"]);
  if (!ovAlertTxt.includes("audit_aff exit 1: scripts/tools/scaffold_templates.py:160")) {
    throw new Error("Overview harvest_fail missing actionable gate reason: " + ovAlertTxt);
  }

  // Board cards: #51 renders [blocker] pill-danger + .is-blocker; #1 brief renders NO [blocker]/[done] pill
  app.switchTab("board");
  const card1 = byId["feed"].querySelector('[data-seq="1"]');
  const card1Pills = walk(card1).filter((n) => n.classList?.contains("pill")).map((n) => n.textContent);
  if (card1Pills.includes("[blocker]") || card1Pills.includes("[done]")) throw new Error("Brief #1 leaked tag pill: " + JSON.stringify(card1Pills));
  const card51 = byId["feed"].querySelector('[data-seq="51"]');
  if (!card51?.classList.contains("is-blocker")) throw new Error("Blocker card #51 missing .is-blocker class");
  const card51BlkPill = walk(card51).find((n) => n.classList?.contains("pill-danger") && n.textContent === "[blocker]");
  if (!card51BlkPill) throw new Error("Blocker card #51 missing pill-danger [blocker]");

  // 3) Re-assigning pod-desktop-a after [done] flips it back to in-progress (3/5) when working OR waiting on new brief
  app.applySnapshot({
    ...flight051,
    etag: "etag-f051-2",
    members: flight051.members.map((m) => (m.name === "pod-desktop-a" ? { ...m, state: "working", activity: "Fixing follow-up" } : m)),
    messages: [
      ...flight051.messages,
      { seq: 55, agent: "coordinator", channel: "main", kind: "post", text: "@pod-desktop-a please add edge test", mentions: ["pod-desktop-a"] },
    ],
  });
  if (!collectText(byId["ov-goal"]).includes("3/5")) throw new Error("Re-assigned working pod-desktop-a did not drop progress to 3/5: " + collectText(byId["ov-goal"]));
  // Even if momentarily waiting right after #55 before turn starts, still 3/5 because assignSeq (55) > doneSeq (47)
  app.applySnapshot({
    ...flight051,
    etag: "etag-f051-3",
    members: flight051.members.map((m) => (m.name === "pod-desktop-a" ? { ...m, state: "waiting", activity: "Waking" } : m)),
    messages: [
      ...flight051.messages,
      { seq: 55, agent: "coordinator", channel: "main", kind: "post", text: "@pod-desktop-a please add edge test", mentions: ["pod-desktop-a"] },
    ],
  });
  if (!collectText(byId["ov-goal"]).includes("3/5")) throw new Error("Re-assigned waiting pod-desktop-a stayed falsely done: " + collectText(byId["ov-goal"]));
  // Posting a newer [done] (#56) restores 4/5
  app.applySnapshot({
    ...flight051,
    etag: "etag-f051-4",
    members: flight051.members.map((m) => (m.name === "pod-desktop-a" ? { ...m, state: "waiting" } : m)),
    messages: [
      ...flight051.messages,
      { seq: 55, agent: "coordinator", channel: "main", kind: "post", text: "@pod-desktop-a please add edge test", mentions: ["pod-desktop-a"] },
      { seq: 56, agent: "pod-desktop-a", channel: "main", kind: "done", is_done: true, text: "@coordinator [done] edge test added", mentions: ["coordinator"] },
    ],
  });
  if (!collectText(byId["ov-goal"]).includes("4/5")) throw new Error("Newer [done] #56 did not restore 4/5: " + collectText(byId["ov-goal"]));

  // 4) Direct helper checks: failed state never counts as done; later [blocker] revokes earlier [done]
  const trk = buildDoneTracker([
    { seq: 10, agent: "w-blk", kind: "done", is_done: true, text: "@coordinator [done] first" },
    { seq: 11, agent: "w-blk", kind: "blocker", is_blocker: true, text: "@coordinator [blocker] oops CI broke" },
  ], [{ name: "w-blk", state: "waiting" }]);
  if (isTaskDone("w-blk", { name: "w-blk", state: "waiting" }, trk, false) !== false) {
    throw new Error("Post-[done] [blocker] must revoke done status");
  }
  if (isTaskDone("w-fail", { name: "w-fail", state: "failed" }, trk, true) !== false) {
    throw new Error("Failed member must never count as done");
  }
  // Regression (#481): backticked `@all` in a later kind="brief" (broadcast:false or omitted) must NOT flip already-[done] workers back to in-progress
  const trkBacktickAll = buildDoneTracker([
    { seq: 10, agent: "pod-b", kind: "done", is_done: true, text: "@coordinator [done] finished" },
    { seq: 11, agent: "coordinator", kind: "brief", broadcast: false, mentions: ["pod-c"], text: "@pod-c do NOT use `@all` for status" },
    { seq: 12, agent: "coordinator", kind: "brief", mentions: ["pod-d"], text: "@pod-d avoid `@all` noise" },
  ], [{ name: "pod-b", state: "waiting" }, { name: "pod-c", state: "waiting" }, { name: "pod-d", state: "waiting" }]);
  if (isTaskDone("pod-b", { name: "pod-b", state: "waiting" }, trkBacktickAll, false) !== true) {
    throw new Error("Backticked `@all` in unrelated kind=brief falsely reset done pod-b");
  }
  if (isTaskDone("pod-c", { name: "pod-c", state: "waiting" }, trkBacktickAll, false) !== false) {
    throw new Error("Mentioned pod-c should remain in-progress");
  }
  const dd = dedupeHarvests([
    { id: 2, worker_name: "w1", gate2_verdict: "FAIL" },
    { id: 5, worker_name: "w1", gate2_verdict: "PASS" },
    { id: 3, worker_name: "w2", gate2_verdict: "FAIL" },
  ]);
  if (dd.length !== 2 || dd.find((x) => x.worker_name === "w1")?.gate2_verdict !== "PASS") {
    throw new Error("dedupeHarvests did not keep highest id per worker: " + JSON.stringify(dd));
  }

  app.destroy();
  bridge.destroy();
  console.log("UX_ALERTS_DOM_OK");
})().catch((err) => { console.error(err); process.exit(1); });
"""


class TestBoardMentionsBlockers(unittest.TestCase):
    def test_blocker_and_need_human_parsing_code_spans_and_brief_guard(self) -> None:
        b1 = parse_post("@coordinator [blocker] missing GCP secret")
        self.assertTrue(b1["is_blocker"])
        self.assertIn("blocker", b1["tags"])

        b2 = parse_post("@coordinator [NEED-HUMAN] 2FA approval required")
        self.assertTrue(b2["is_blocker"])
        self.assertIn("blocker", b2["tags"])

        code_only = parse_post(
            "Do not use `[blocker]` or ``[need-human]`` in docs:\n```text\n[blocker]\n[need-human]\n```"
        )
        self.assertFalse(code_only["is_blocker"])
        self.assertEqual(code_only["tags"], [])

        brief = parse_post(
            "@pod-1 run tests and reply @coordinator [done], [stall], or [blocker] / [need-human]",
            kind="brief",
        )
        self.assertFalse(brief["is_blocker"])
        self.assertFalse(brief["is_done"])
        self.assertFalse(brief["is_stall"])
        self.assertEqual(brief["tags"], [])


class TestBoardViewsAlertsAndHarvests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_board_db_line_budget_and_reexports(self) -> None:
        board_db_path = REPO_ROOT / "harness" / "fleet" / "board_db.py"
        line_count = len(board_db_path.read_text(encoding="utf-8").splitlines())
        self.assertLess(line_count, 700, f"board_db.py must stay well below 700L, got {line_count}L")
        self.assertTrue(callable(_build_alerts))
        self.assertTrue(callable(_render_fleet_ledger))

    def test_stall_auto_resolution_mentions_states_and_fleet_done(self) -> None:
        db = FleetBoardDB(self.root / "stalls.db")
        db.create_fleet("Flight 051 Stalls", fleet_id="flt_st")
        db.upsert_member("flt_st", "coordinator", role="coordinator", state="working", local=True, channels=["*"])
        db.upsert_member("flt_st", "monitor", role="monitor", state="waiting", local=True, channels=["*"])
        db.upsert_member("flt_st", "pod-a", node_alias="desktop", state="waiting")
        db.upsert_member("flt_st", "pod-b", node_alias="laptop", state="waiting")

        # 1) Unresolved single-target stall surfaces in snapshot alerts
        s1 = db.post_message("flt_st", "monitor", "@pod-a [stall] silent for 6m")
        snap1 = db.build_board_snapshot("flt_st")
        self.assertEqual([a["seq"] for a in snap1["alerts"] if a["kind"] == "stall_post"], [s1["seq"]])

        # 2) Target posts newer message -> stall auto-resolves!
        db.post_message("flt_st", "pod-a", "@coordinator [done] finished slice A")
        snap2 = db.build_board_snapshot("flt_st")
        self.assertEqual([a for a in snap2["alerts"] if a["kind"] == "stall_post"], [])

        # 3) Multi-target stall stays active when only one replies, clears when second transitions to done/killed
        s2 = db.post_message("flt_st", "monitor", "@pod-a @pod-b [stall] waiting on pair")
        db.post_message("flt_st", "pod-a", "still checking")
        snap3 = db.build_board_snapshot("flt_st")
        self.assertEqual([a["seq"] for a in snap3["alerts"] if a["kind"] == "stall_post"], [s2["seq"]])

        db.update_member_activity("flt_st", "pod-b", state="done")
        snap4 = db.build_board_snapshot("flt_st")
        self.assertEqual([a for a in snap4["alerts"] if a["kind"] == "stall_post"], [])

        # 4) Coordinator stall stays active until fleet transitions to done (or coordinator replies)
        s3 = db.post_message("flt_st", "monitor", "@coordinator [stall] #47 unaddressed")
        snap5 = db.build_board_snapshot("flt_st")
        self.assertEqual([a["seq"] for a in snap5["alerts"] if a["kind"] == "stall_post"], [s3["seq"]])

        db.create_fleet("Flight 051 Stalls", fleet_id="flt_st", status="done")
        snap6 = db.build_board_snapshot("flt_st")
        self.assertEqual([a for a in snap6["alerts"] if a["kind"] == "stall_post"], [])

    def test_blocker_post_alerts_resolution_legacy_hydration_and_wait_event(self) -> None:
        db = FleetBoardDB(self.root / "blockers.db")
        db.create_fleet("Overnight Blockers", fleet_id="flt_blk")
        db.upsert_member("flt_blk", "coordinator", role="coordinator", state="waiting", local=True, channels=["*"])
        db.upsert_member("flt_blk", "pod-a", node_alias="laptop", state="waiting")
        db.upsert_member("flt_blk", "pod-b", node_alias="steamdeck", state="waiting")

        # Coordinator brief instructing [blocker] never triggers blocker_post
        m_brief = db.post_message("flt_blk", "coordinator", "@pod-a do X; post [done] or [blocker]", kind="brief")
        self.assertFalse(m_brief["is_blocker"])
        self.assertEqual(m_brief["kind"], "brief")
        self.assertEqual(db.build_board_snapshot("flt_blk")["alerts"], [])

        # Worker posts [need-human] -> kind="blocker", wakes coordinator even without @coordinator, surfaces blocker_post
        m_blk = db.post_message("flt_blk", "pod-a", "[need-human] cannot reach private npm mirror")
        self.assertEqual(m_blk["kind"], "blocker")
        self.assertTrue(m_blk["is_blocker"])

        wk = wait_for_board_event(
            db, "flt_blk", since=m_brief["seq"], target="coordinator", timeout=0.0, clock=lambda: 0.0
        )
        self.assertTrue(wk["ok"])
        self.assertEqual([e["seq"] for e in wk["events"]], [m_blk["seq"]])

        # Interim non-[done] post from pod-a does NOT resolve blocker_post
        db.post_message("flt_blk", "pod-a", "still blocked on mirror token")
        snap_blk = db.build_board_snapshot("flt_blk")
        blk_alerts = [a for a in snap_blk["alerts"] if a["kind"] == "blocker_post"]
        self.assertEqual(len(blk_alerts), 1)
        self.assertEqual(blk_alerts[0]["severity"], "error")
        self.assertEqual(blk_alerts[0]["seq"], m_blk["seq"])
        self.assertEqual(blk_alerts[0]["member"], "pod-a")

        # Legacy SQLite row without is_blocker in mentions_json still hydrates is_blocker=True
        legacy_mentions = json.dumps({"mentions": ["coordinator"], "broadcast": False, "tags": [], "is_done": False, "is_stall": False})
        with contextlib.closing(sqlite3.connect(db.db_path)) as conn:
            with conn:
                conn.execute(
                    "INSERT INTO fleet_messages (fleet_id, agent, channel, kind, text, mentions_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("flt_blk", "pod-b", "main", "post", "@coordinator [blocker] disk full", legacy_mentions, "2026-12-26T00:00:00Z"),
                )
        snap_legacy = db.build_board_snapshot("flt_blk")
        self.assertEqual(len([a for a in snap_legacy["alerts"] if a["kind"] == "blocker_post"]), 2)

        # pod-a posting [done] clears pod-a's blocker only; pod-b stays active until fleet is done
        db.post_message("flt_blk", "pod-a", "@coordinator [done] mirror token configured")
        snap_half = db.build_board_snapshot("flt_blk")
        rem_blks = [a for a in snap_half["alerts"] if a["kind"] == "blocker_post"]
        self.assertEqual([a["member"] for a in rem_blks], ["pod-b"])

        db.create_fleet("Overnight Blockers", fleet_id="flt_blk", status="done")
        self.assertEqual([a for a in db.build_board_snapshot("flt_blk")["alerts"] if a["kind"] == "blocker_post"], [])

    def test_harvest_dedup_and_safe_ledger_fail_reason_extraction(self) -> None:
        db = FleetBoardDB(self.root / "harvests.db")
        db.create_fleet("Flight 051 Harvests", fleet_id="flt_h", repo_root=str(self.root))
        db.upsert_member("flt_h", "pod-laptop-b", node_alias="laptop", state="waiting")
        db.upsert_member("flt_h", "pod-desktop-imani", node_alias="desktop", state="waiting")
        db.upsert_member("flt_h", "pod-symlink", node_alias="desktop", state="waiting")

        # Real Gate 2 failure ledger for pod-desktop-imani
        fail_ledger = self.root / "harvest_imani.md"
        fail_ledger.write_text(
            "# Operator Ledger — LAN Fleet Harvest `pod-desktop-imani`\n\n"
            "## Local Gate 2 Verification Results\n\n"
            "| Gate | Status | Exit Code | Detail |\n"
            "| :--- | :--- | :---: | :--- |\n"
            "| `audit_aff` | `FAIL` | `1` | scripts/tools/scaffold_templates.py:160 |\n"
            "| `verify_anti_synthetic` | `PASS` | `0` | ok |\n",
            encoding="utf-8",
        )

        # Symlink ledger MUST be skipped cleanly (O_NOFOLLOW / lstat safety)
        from tests.helpers.fs import symlink_or_skip

        sym_ledger = self.root / "symlink_ledger.md"
        symlink_or_skip(self, sym_ledger, fail_ledger)
        self.assertEqual(extract_harvest_fail_reason(sym_ledger), "")

        # Directory path MUST be skipped cleanly
        self.assertEqual(extract_harvest_fail_reason(self.root), "")

        # Oversized ledger (>4 KiB padding before FAIL row) MUST NOT read past MAX_LEDGER_INSPECT_BYTES
        huge_ledger = self.root / "huge_ledger.md"
        huge_ledger.write_text(
            ("A" * (MAX_LEDGER_INSPECT_BYTES + 256)) + "\n| `audit_aff` | `FAIL` | `1` | late_detail |\n",
            encoding="utf-8",
        )
        self.assertEqual(extract_harvest_fail_reason(huge_ledger), "")

        # Gate 2 Summary header fallback works when table rows are absent (s2-harvest-aff parity)
        summary_ledger = self.root / "summary_ledger.md"
        summary_ledger.write_text(
            "# Operator Ledger\n\n- **Gate 2 Summary**: `audit_aff: foo.py:42 FUNCTION_COMPLEXITY`\n",
            encoding="utf-8",
        )
        self.assertEqual(extract_harvest_fail_reason(summary_ledger), "audit_aff: foo.py:42 FUNCTION_COMPLEXITY")

        # Regression (#481): linear O(N) parsing on adversarial 4 KiB whitespace pipe payload (zero ReDoS)
        redos_ledger = self.root / "redos_ledger.md"
        redos_ledger.write_text("|" + (" " * (MAX_LEDGER_INSPECT_BYTES - 2)) + "\n", encoding="utf-8")
        self.assertEqual(extract_harvest_fail_reason(redos_ledger), "")

        # Regression (#481): reject ".." path-traversal segments in ledger_path
        sub_dir = self.root / "sub"
        sub_dir.mkdir(exist_ok=True)
        traversal_path = str(sub_dir / ".." / fail_ledger.name)
        self.assertEqual(extract_harvest_fail_reason(traversal_path), "")

        # pod-laptop-b: earlier FAIL followed by later PASS -> deduplicated to PASS, zero harvest_fail alert!
        db.record_harvest("flt_h", "pod-laptop-b", branch_name="", status="failed", gate2_verdict="FAIL", ledger_path=str(fail_ledger))
        db.record_harvest("flt_h", "pod-laptop-b", branch_name="fleet/flt_h/pod-laptop-b", status="landed", gate2_verdict="PASS")

        # pod-desktop-imani: earlier FAIL followed by newer FAIL with actionable ledger
        db.record_harvest("flt_h", "pod-desktop-imani", branch_name="fleet/flt_h/pod-desktop-imani", status="failed", gate2_verdict="FAIL")
        db.record_harvest(
            "flt_h", "pod-desktop-imani", branch_name="fleet/flt_h/pod-desktop-imani",
            status="failed", gate2_verdict="FAIL", ledger_path=str(fail_ledger),
        )

        # pod-symlink: FAIL with symlink ledger -> falls back to branch name, never reads symlink target
        db.record_harvest(
            "flt_h", "pod-symlink", branch_name="fleet/flt_h/pod-symlink",
            status="failed", gate2_verdict="FAIL", ledger_path=str(sym_ledger),
        )

        snap = db.build_board_snapshot("flt_h")
        self.assertEqual(len(snap["harvests"]), 3)
        by_worker = {h["worker_name"]: h for h in snap["harvests"]}
        self.assertEqual(by_worker["pod-laptop-b"]["gate2_verdict"], "PASS")

        h_alerts = {a["member"]: a for a in snap["alerts"] if a["kind"] == "harvest_fail"}
        self.assertNotIn("pod-laptop-b", h_alerts)
        self.assertEqual(
            h_alerts["pod-desktop-imani"]["message"],
            "Gate 2 failed for pod-desktop-imani (audit_aff exit 1: scripts/tools/scaffold_templates.py:160)",
        )
        self.assertEqual(
            h_alerts["pod-symlink"]["message"],
            "Gate 2 harvest failed for pod-symlink (fleet/flt_h/pod-symlink)",
        )
        self.assertNotIn("reason", h_alerts["pod-symlink"])

        # FLEET_LEDGER.md also deduplicates harvests per worker
        ledger_path = db.write_fleet_ledger("flt_h", self.root)
        ledger_txt = ledger_path.read_text(encoding="utf-8")
        harvest_section = ledger_txt.split("## Gate 2 Harvests", 1)[1].split("## ", 1)[0]
        self.assertEqual(harvest_section.count("| `pod-laptop-b` |"), 1)
        self.assertIn("audit_aff exit 1: scripts/tools/scaffold_templates.py:160", ledger_txt)

        # Direct deduplicate_harvests check on ascending IDs
        deduped = deduplicate_harvests([
            {"id": 1, "worker_name": "w1", "gate2_verdict": "FAIL"},
            {"id": 4, "worker_name": "w1", "gate2_verdict": "PASS"},
        ])
        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0]["gate2_verdict"], "PASS")


_SOAK_UI_JS = r"""
const { createFleetBoardApp, fmtGpuShort, stripMdInline, fmtMemberTok } = require("./app.js");
const { createFleetBridge } = require("./bridge.js");
const { createShimmerText, updateShimmerText, LIVE_TOK_TIP } = require("./dom.js");
const { createHiveController, computeTelemetryBars } = require("./hive.js");

(async () => {
  const { byId, doc, win } = createBoardDom("?token=tok_soak_1");
  const bridge = createFleetBridge(win, doc, async () => ({ ok: true, status: 200, async json(){ return { unchanged: true }; } }));
  const app = createFleetBoardApp({ doc, win, bridge, autoPoll: false });

  // 1) Soak Bug #1: Single-element stationary shimmer (zero mask/track/::before, preserves API + attrs)
  const sh = createShimmerText(doc, "working", "task-desc");
  if (sh.children.length !== 0) throw new Error("Shimmer must be single-element with 0 children, got: " + sh.children.length);
  if (!sh.classList.contains("fb-shimmer") || !sh.classList.contains("task-desc")) throw new Error("Shimmer missing classes: " + sh.className);
  if (sh.getAttribute("data-shimmer") !== "0" || sh.classList.contains("is-active")) throw new Error("Initial shimmer must be inactive");
  if (sh.textContent !== "working") throw new Error("Initial shimmer text mismatch: " + sh.textContent);
  if (updateShimmerText(sh, "working", true) !== true) throw new Error("Activating shimmer must return true");
  if (sh.getAttribute("data-shimmer") !== "1" || !sh.classList.contains("is-active")) throw new Error("Active shimmer missing attrs");
  if (updateShimmerText(sh, "working", true) !== false) throw new Error("Unchanged shimmer update must short-circuit");
  updateShimmerText(sh, "Auditing yx leaf modules...", true);
  if (sh.textContent !== "Auditing yx leaf modules...") throw new Error("Updated shimmer text mismatch");
  updateShimmerText(sh, "", true);
  if (sh.getAttribute("data-shimmer") !== "0" || sh.classList.contains("is-active")) throw new Error("Empty shimmer must deactivate");

  // 2) Soak Bug #3: fmtGpuShort() condenses lspci dual-GPU strings to <=40 chars while keeping crisp names
  const laptopDual = "NVIDIA GA107M [GeForce RTX 3050 Mobile] + AMD Cezanne [Radeon Vega Series / Radeon Vega Mobile Series]";
  const shortDual = fmtGpuShort(laptopDual);
  if (shortDual !== "RTX 3050 Mobile + Radeon Vega" || shortDual.length > 40) {
    throw new Error("Dual-GPU fmtGpuShort mismatch: " + JSON.stringify(shortDual));
  }
  const amdDoubleBracket = "Advanced Micro Devices, Inc. [AMD/ATI] Navi 23 [Radeon RX 6600/6600 XT/6600M]";
  if (fmtGpuShort(amdDoubleBracket) !== "Radeon RX 6600/6600 XT/6600M") {
    throw new Error("AMD double-bracket fmtGpuShort mismatch: " + fmtGpuShort(amdDoubleBracket));
  }
  const deckGpu = "AMD VanGogh [AMD Custom GPU 0405]";
  if (fmtGpuShort(deckGpu) !== "AMD Custom GPU 0405") {
    throw new Error("Deck fmtGpuShort mismatch: " + fmtGpuShort(deckGpu));
  }
  if (fmtGpuShort("AMD Radeon 780M") !== "AMD Radeon 780M") {
    throw new Error("Plain GPU name unexpectedly modified");
  }
  const bars = computeTelemetryBars({ gpu: laptopDual, ram_used_mb: 6554, ram_total_mb: 15360, cpu_load: "0.72" });
  if (!bars[2].text.startsWith("RTX 3050")) throw new Error("Hive GPU bar did not condense dual-GPU: " + bars[2].text);

  // 3) Soak Bug #4: stripMdInline() removes headings, bold, inline code, links, strikethrough, preserves #seq & __init__
  const stripped = stripMdInline("### Gate 2\n@coordinator **Passed** `crates/yx/src/lib.rs` (#41) and ~~old~~ `__init__.py` [log](https://x.test)");
  if (stripped.includes("**") || stripped.includes("`") || stripped.includes("###") || stripped.includes("~~")) {
    throw new Error("stripMdInline left raw markdown: " + stripped);
  }
  if (!stripped.includes("Gate 2") || !stripped.includes("#41") || !stripped.includes("__init__.py") || !stripped.includes("crates/yx/src/lib.rs")) {
    throw new Error("stripMdInline lost essential tokens: " + stripped);
  }
  // ReDoS regression guard: 50KB adversarial bracket/link/star payloads must complete in <100ms
  for (const [label, evil] of [
    ["50k-[", "[".repeat(50000)],
    ["50k-[a](", "[a](".repeat(12500)],
    ["50k-stars", "**a*".repeat(12500)],
    ["50k-tilde", "~~a~".repeat(12500)],
  ]) {
    const t0 = Date.now();
    stripMdInline(evil);
    const dt = Date.now() - t0;
    if (dt >= 100) throw new Error(`stripMdInline ReDoS regression on ${label}: ${dt}ms`);
  }

  // 4) Soak Bug #2 UI companion: fmtMemberTok() returns live… only when working + steps > 0 + tokens == 0
  const liveTok = fmtMemberTok({ state: "working", steps: 7, tokens_used: 0 }, false);
  if (!liveTok.live || liveTok.text !== "live…" || liveTok.title !== LIVE_TOK_TIP) {
    throw new Error("Expected live… token info for active streaming worker: " + JSON.stringify(liveTok));
  }
  const countedTok = fmtMemberTok({ state: "working", steps: 7, tokens_used: 14500 }, false);
  if (countedTok.live || countedTok.text !== "14.5k tok" || countedTok.title !== "") {
    throw new Error("Non-zero working tokens must render normally: " + JSON.stringify(countedTok));
  }
  const zeroStepTok = fmtMemberTok({ state: "working", steps: 0, tokens_used: 0 }, false);
  if (zeroStepTok.live || zeroStepTok.text !== "0 tok") throw new Error("0-step worker must show 0 tok");
  const idleTok = fmtMemberTok({ state: "waiting", steps: 5, tokens_used: 0 }, false);
  if (idleTok.live || idleTok.text !== "0 tok") throw new Error("Waiting worker must show 0 tok");

  // Full integrated snapshot testing all 4 fixes across Members, Board (collapsed & expanded), and Hive
  const soakSnap = {
    etag: "etag-soak-1",
    fleet: { fleet_id: "flt-soak", title: "Live Soak UI", status: "active" },
    fleets: [{ fleet_id: "flt-soak", title: "Live Soak UI", status: "active" }],
    nodes: [
      { alias: "desktop", is_local: true, role: "anchor", ring: "ring1", reachable: true, gpu: amdDoubleBracket, ram_used_mb: 16384, ram_total_mb: 65536, cpu_load: "1.05" },
      { alias: "laptop", is_local: false, role: "worker", ring: "ring3", reachable: true, gpu: laptopDual, ram_used_mb: 6554, ram_total_mb: 15360, cpu_load: "0.72" },
      { alias: "steamdeck", is_local: false, role: "handheld", ring: "ring3", reachable: true, gpu: deckGpu, ram_used_mb: 4096, ram_total_mb: 16384, cpu_load: "0.45" },
    ],
    members: [
      { name: "pod-desktop-a", node_alias: "desktop", local: 1, role: "worker", ring: "ring1", state: "working", activity: "working", steps: 11, tokens_used: 0 },
      { name: "pod-desktop-imani", node_alias: "desktop", local: 1, role: "worker", ring: "ring1", state: "working", activity: "Auditing yx leaf modules in crates/yx/src/ast.rs", steps: 8, tokens_used: 18400 },
      { name: "pod-laptop-b", node_alias: "laptop", local: 0, role: "worker", ring: "ring3", state: "working", activity: "working", steps: 5, tokens_used: 0 },
      { name: "pod-deck-c", node_alias: "steamdeck", local: 0, role: "worker", ring: "ring3", state: "waiting", activity: "Idle", steps: 3, tokens_used: 0 },
    ],
    messages: [
      { seq: 41, agent: "pod-desktop-a", node_alias: "desktop", channel: "main", text: "### Leaf Audit\n**Summary**: fixed `crates/yx/src/lib.rs` with **@pod-laptop-b** and see #42 <img src=x onerror=alert(1)>" },
      { seq: 42, agent: "pod-laptop-b", node_alias: "laptop", channel: "main", text: "@pod-desktop-a **Verified** `cargo test` — all **42 checks** green (#41)" },
    ],
  };

  app.applySnapshot(soakSnap);

  // Verify Members tab: dual-GPU split into .host-hw (with full raw title) + .host-hw-meta, live… pill & tooltip, non-zero tok pill
  app.switchTab("members");
  const hostGroups = byId["members-list"].children;
  const lapGroup = hostGroups.find((g) => g.getAttribute("data-key") === "laptop");
  if (!lapGroup) throw new Error("Missing laptop host group");
  const lapHw = walk(lapGroup).find((n) => n.classList?.contains("host-hw"));
  const lapMeta = walk(lapGroup).find((n) => n.classList?.contains("host-hw-meta"));
  if (!lapHw || lapHw.textContent !== "RTX 3050 Mobile + Radeon Vega") throw new Error("Laptop host-hw text mismatch: " + lapHw?.textContent);
  if (lapHw.getAttribute("title") !== laptopDual) throw new Error("Laptop host-hw missing full raw GPU tooltip: " + lapHw.getAttribute("title"));
  if (!lapMeta || !lapMeta.textContent.includes("6.4/15G") || !lapMeta.textContent.includes("load 0.72")) {
    throw new Error("Laptop host-hw-meta missing RAM/load: " + lapMeta?.textContent);
  }
  const liveTokPills = walk(byId["members-list"]).filter((n) => n.getAttribute?.("data-tok-live") === "1");
  if (liveTokPills.length !== 2) throw new Error("Expected 2 live… token pills in Members, got: " + liveTokPills.length);
  for (const p of liveTokPills) {
    if (p.textContent !== "live…" || p.getAttribute("title") !== LIVE_TOK_TIP) throw new Error("Bad live… pill: " + p.textContent);
  }
  const allMemberPillsText = walk(byId["members-list"]).filter((n) => n.classList?.contains("pill")).map((n) => n.textContent);
  if (!allMemberPillsText.includes("18.4k tok") || !allMemberPillsText.includes("0 tok")) {
    throw new Error("Expected 18.4k tok (counted) and 0 tok (waiting) pills: " + JSON.stringify(allMemberPillsText));
  }

  // Verify Board tab: BOTH collapsed and expanded cards render <strong>, <code class="md-code">, @mention, #seq, zero raw ** or `, zero XSS
  app.switchTab("board");
  const card41 = byId["feed"].querySelector('[data-seq="41"]');
  const assertCard41Markdown = (phase) => {
    const body = walk(card41).find((n) => n.classList?.contains("msg-body"));
    const nodes = walk(body);
    if (!nodes.some((n) => n.tagName === "STRONG" && n.classList.contains("md-heading") && collectText(n).includes("Leaf Audit"))) {
      throw new Error(`[${phase}] Missing md-heading <strong> in #41`);
    }
    if (!nodes.some((n) => n.tagName === "STRONG" && collectText(n).includes("Summary"))) {
      throw new Error(`[${phase}] Missing bold <strong>Summary</strong> in #41`);
    }
    if (!nodes.some((n) => n.tagName === "CODE" && n.classList.contains("md-code") && n.textContent === "crates/yx/src/lib.rs")) {
      throw new Error(`[${phase}] Missing <code class="md-code"> in #41`);
    }
    if (!nodes.some((n) => n.classList?.contains("mention-chip") && n.textContent === "@pod-laptop-b")) {
      throw new Error(`[${phase}] Missing @pod-laptop-b mention inside bold in #41`);
    }
    if (!nodes.some((n) => n.classList?.contains("seq-pill") && n.getAttribute("data-seq-ref") === "42")) {
      throw new Error(`[${phase}] Missing #42 seq-pill in #41`);
    }
    if (nodes.some((n) => n.tagName === "IMG")) throw new Error(`[${phase}] XSS <img> injected in #41`);
    const txt = collectText(body);
    if (txt.includes("**") || txt.includes("`") || txt.includes("###")) {
      throw new Error(`[${phase}] Raw markdown leaked in #41 body: ${txt}`);
    }
  };
  assertCard41Markdown("collapsed");
  card41.dispatch("click");
  if (card41.classList.contains("is-collapsed")) throw new Error("Clicking #41 did not expand it");
  assertCard41Markdown("expanded");

  // Verify Hive tab: status pills omit redundant generic "working", show meaningful activity, lead cards show live… + <title>, bottom ticker strips markdown
  app.switchTab("graph");
  const stripChips = byId["hive-shimmer-strip"].children;
  const chipA = stripChips.find((c) => c.getAttribute("data-key") === "lead:pod-desktop-a");
  const chipImani = stripChips.find((c) => c.getAttribute("data-key") === "lead:pod-desktop-imani");
  if (!chipA || !chipImani) throw new Error("Missing Hive shimmer chips for working leads");
  const shimA = walk(chipA).find((n) => n.classList?.contains("fb-shimmer"));
  const shimImani = walk(chipImani).find((n) => n.classList?.contains("fb-shimmer"));
  if (!shimA || !shimA.classList.contains("hidden") || shimA.getAttribute("data-shimmer") !== "0") {
    throw new Error("Generic 'working' activity chip should hide redundant shimmer span");
  }
  if (!shimImani || shimImani.classList.contains("hidden") || shimImani.getAttribute("data-shimmer") !== "1" || !shimImani.textContent.includes("Auditing yx leaf modules")) {
    throw new Error("Meaningful activity chip did not render active shimmer text: " + shimImani?.textContent);
  }
  const hiveNodes = walk(byId["hive-svg"]);
  const liveLeadMetas = hiveNodes.filter((n) => n.classList?.contains("hive-lead-meta") && n.getAttribute("data-tok-live") === "1");
  if (liveLeadMetas.length !== 2) throw new Error("Expected 2 live… Hive lead metas, got: " + liveLeadMetas.length);
  if (!liveLeadMetas.every((n) => n.textContent.includes("live…"))) throw new Error("Hive live lead meta missing live…");
  const liveTitles = hiveNodes.filter((n) => n.tagName === "TITLE" && n.textContent === LIVE_TOK_TIP);
  if (liveTitles.length !== 2) throw new Error("Expected 2 SVG <title> tooltips on live Hive leads, got: " + liveTitles.length);
  const imaniLead = hiveNodes.find((n) => n.getAttribute?.("data-member") === "pod-desktop-imani");
  if (!collectText(imaniLead).includes("18.4k")) throw new Error("Counted Hive lead missing 18.4k tokens");
  const capText = collectText(byId["g-caption"]);
  if (capText.includes("**") || capText.includes("`")) throw new Error("Hive bottom ticker leaked raw markdown: " + capText);
  if (!capText.includes("Verified") || !capText.includes("cargo test")) throw new Error("Hive bottom ticker missing cleaned content: " + capText);

  // Also test Graph view bottom ticker uses stripMdInline
  app.setTopologyView("graph");
  const gCapText = collectText(byId["g-caption"]);
  if (gCapText.includes("**") || gCapText.includes("`") || !gCapText.includes("cargo test")) {
    throw new Error("Graph bottom ticker leaked raw markdown: " + gCapText);
  }

  app.destroy();
  bridge.destroy();
  console.log("SOAK_UI_OK");
})().catch((err) => { console.error(err); process.exit(1); });
"""


class TestFlight051OverviewUxDom(unittest.TestCase):
    def test_overview_done_while_waiting_blockers_and_harvest_dedup_dom(self) -> None:
        node_bin = require_node()
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "package.json").write_text('{"type":"commonjs"}\n', encoding="utf-8")
            for js_name in ("bridge.js", "dom.js", "hive.js", "graph.js", "raw.js", "app.js"):
                shutil.copy2(BOARD_DIR / js_name, td_path / js_name)
            script = td_path / "run_ux_alerts.cjs"
            script.write_text(_MOCK_DOM_FACTORY_JS + "\n" + _UX_ALERTS_DOM_JS, encoding="utf-8")
            proc = subprocess.run([node_bin, str(script)], capture_output=True, text=True, timeout=6.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("UX_ALERTS_DOM_OK", proc.stdout)


class TestFleetBoardSoakUi(unittest.TestCase):
    """Hermetic Node DOM tests for Live Soak Bugs #1-#4."""

    def test_soak_bugs_1_to_4_dom_contracts(self) -> None:
        node_bin = require_node()
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "package.json").write_text('{"type":"commonjs"}\n', encoding="utf-8")
            for js_name in ("bridge.js", "dom.js", "hive.js", "graph.js", "raw.js", "app.js"):
                shutil.copy2(BOARD_DIR / js_name, td_path / js_name)
            script = td_path / "run_soak_ui.cjs"
            script.write_text(_MOCK_DOM_FACTORY_JS + "\n" + _SOAK_UI_JS, encoding="utf-8")
            proc = subprocess.run([node_bin, str(script)], capture_output=True, text=True, timeout=6.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("SOAK_UI_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
