# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for Regent briefing, dual-mode launcher, SKILL.md, and symlink (ADR-037)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest

from harness.regent.briefing import build_mission_briefing
from harness.regent.launcher import attach_hot_btw, launch_cold_sovereign

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL_PATH = REPO_ROOT / "harness" / "skills" / "regent" / "SKILL.md"
SKILL_SYMLINK = REPO_ROOT / ".agents" / "skills" / "regent"


def _parse_frontmatter(text: str) -> dict[str, str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    meta: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" in line and not line.startswith((" ", "\t")):
            key, val = line.split(":", 1)
            meta[key.strip()] = val.strip().strip('"')
    return meta


class TestRegentBriefingAndLauncher(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.brain = self.root / "brain"
        self.state_dir = self.root / "state"
        self.ws.mkdir(parents=True)
        self.brain.mkdir(parents=True)
        self.state_dir.mkdir(parents=True)
        self._old_state = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(self.state_dir)
        self.addCleanup(self._restore_env)

    def _restore_env(self) -> None:
        if self._old_state is None:
            os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
        else:
            os.environ["AGYIS_HARNESS_STATE_DIR"] = self._old_state

    def test_briefing_scrubs_secrets_paths_and_truncates(self) -> None:
        target = "target-abc12345"
        tdir = self.brain / target
        swarm = tdir / ".system_generated" / "swarm"
        swarm.mkdir(parents=True)

        fake_tok = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
        (tdir / "implementation_plan.md").write_text(
            f"Plan path {self.ws}/secret.py\nAPI_KEY=supersecretvalue12345\n{fake_tok}\n" + ("X" * 5000),
            encoding="utf-8",
        )
        (swarm / "plan.json").write_text(json.dumps({"title": "ADR-037", "tasks": ["a", "b"]}), encoding="utf-8")
        (swarm / "members.json").write_text(
            json.dumps([{"name": "coord", "status": "working"}, {"name": "builder", "status": "waiting"}]),
            encoding="utf-8",
        )
        board_lines = [json.dumps({"seq": i, "agent": "coord", "text": f"msg {i}"}) for i in range(1, 8)]
        (swarm / "board.jsonl").write_text("\n".join(board_lines) + "\n", encoding="utf-8")
        (self.ws / "project_ledger.md").write_text("Ledger entry " + ("Y" * 3000), encoding="utf-8")

        brief = build_mission_briefing(target, workspace_root=self.ws, brain_dir=self.brain, max_bytes=1200)
        self.assertLessEqual(brief["bytes"], 1200)
        self.assertTrue(brief["truncated"])
        self.assertEqual(brief["bytes"], len(brief["text"].encode("utf-8")))
        self.assertNotIn(fake_tok, brief["text"])
        self.assertNotIn("supersecretvalue12345", brief["text"])
        self.assertNotIn(str(self.ws), brief["text"])
        self.assertIn("[WORKSPACE_ROOT]", brief["text"])
        self.assertTrue(brief["sources"])

    def test_briefing_roster_dict_members_schema(self) -> None:
        target = "target-dict-roster"
        swarm = self.brain / target / ".system_generated" / "swarm"
        swarm.mkdir(parents=True)
        (swarm / "members.json").write_text(
            json.dumps({
                "members": {
                    "coord": {"state": "working"},
                    "verifier": {"status": "waiting"},
                }
            }),
            encoding="utf-8",
        )
        brief = build_mission_briefing(target, workspace_root=self.ws, brain_dir=self.brain)
        self.assertIn("coord(working)", brief["text"])
        self.assertIn("verifier(waiting)", brief["text"])

        (swarm / "members.json").write_text(
            json.dumps({"integrator": {"status": "waiting"}, "builder": "working"}),
            encoding="utf-8",
        )
        brief2 = build_mission_briefing(target, workspace_root=self.ws, brain_dir=self.brain)
        self.assertIn("integrator(waiting)", brief2["text"])
        self.assertIn("builder(working)", brief2["text"])

    def test_briefing_board_tail_keeps_last_five(self) -> None:
        target = "target-tail"
        swarm = self.brain / target / ".system_generated" / "swarm"
        swarm.mkdir(parents=True)
        board_lines = [json.dumps({"seq": i, "agent": "bot", "text": f"post-{i}"}) for i in range(1, 9)]
        (swarm / "board.jsonl").write_text("\n".join(board_lines) + "\n", encoding="utf-8")

        brief = build_mission_briefing(target, workspace_root=self.ws, brain_dir=self.brain)
        self.assertFalse(brief["truncated"])
        self.assertNotIn("post-3", brief["text"])
        self.assertIn("post-4", brief["text"])
        self.assertIn("post-8", brief["text"])

    def test_attach_hot_btw_resolves_parent_lineage(self) -> None:
        parent = "parent-11112222"
        child = "child-33334444"
        child_dir = self.brain / child
        child_dir.mkdir(parents=True)
        (child_dir / "metadata.json").write_text(
            json.dumps({"parent_conversation_id": parent, "nesting_depth": 1}),
            encoding="utf-8",
        )

        res = attach_hot_btw(
            regent_cid=child,
            autonomy="armed",
            workspace_root=self.ws,
            brain_dir=self.brain,
            state_dir=self.state_dir,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "hot_btw")
        self.assertEqual(res["target_cid"], parent)
        self.assertEqual(res["regent_cid"], child)
        self.assertEqual(res["autonomy_override"], "armed")
        self.assertTrue(res["lineage_resolved"])
        self.assertIn(parent, res["pill"])
        self.assertTrue(Path(res["state_path"]).is_file())

    def test_attach_hot_btw_rejects_missing_target(self) -> None:
        with self.assertRaises(ValueError):
            attach_hot_btw(brain_dir=self.brain, state_dir=self.state_dir)

    def test_launch_cold_sovereign_dry_run_default(self) -> None:
        target = "cold-target-1"
        res = launch_cold_sovereign(
            target,
            workspace_root=self.ws,
            brain_dir=self.brain,
            state_dir=self.state_dir,
            project_id="proj-abc",
            model="Gemini Helium (Medium)",
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["model_canonical"], "gemini-4-helium")
        self.assertEqual(res["tags"], ["agyis-regent", f"target:{target}"])
        self.assertNotIn("workspacePath", res["payload"])
        self.assertEqual(res["payload"]["projectId"], "proj-abc")
        self.assertIsInstance(res["payload"]["prompt"], list)
        self.assertIn("[AGYIS-ROLE: regent]", res["payload"]["prompt"][0]["text"])
        self.assertIsNone(res["regent_cid"])

        res_no_proj = launch_cold_sovereign(
            target,
            workspace_root=self.ws,
            brain_dir=self.brain,
            state_dir=self.state_dir,
            project_id="",
        )
        self.assertNotIn("projectId", res_no_proj["payload"])

    def test_launch_cold_sovereign_mocked_rpc_and_mismatch(self) -> None:
        captured: list[tuple[str, dict]] = []

        def fake_rpc(method: str, payload: dict) -> dict:
            captured.append((method, payload))
            return {
                "ok": True,
                "data": {
                    "conversation": {
                        "conversationId": "regent-9999",
                        "effectiveModel": "gemini-4-neon",
                    }
                },
            }

        res = launch_cold_sovereign(
            "cold-target-2",
            workspace_root=self.ws,
            brain_dir=self.brain,
            state_dir=self.state_dir,
            model="Gemini Helium (Medium)",
            autonomy="armed",
            dry_run=False,
            rpc_caller=fake_rpc,
        )
        self.assertTrue(res["ok"])
        self.assertFalse(res["dry_run"])
        self.assertEqual(captured[0][0], "CreateConversation")
        self.assertEqual(res["regent_cid"], "regent-9999")
        self.assertEqual(res["model_canonical"], "gemini-4-helium")
        self.assertTrue(res["model_check"]["mismatch"])
        self.assertEqual(res["model_check"]["effective_canonical"], "gemini-4-neon")
        self.assertIn("regent-9999", res["regent_pill"])

    def test_skill_frontmatter_bounds_and_symlink(self) -> None:
        self.assertTrue(SKILL_PATH.is_file())
        raw = SKILL_PATH.read_text(encoding="utf-8")
        lines = raw.splitlines()
        self.assertLessEqual(len(lines), 130)
        self.assertLess(len(raw.encode("utf-8")), 24_000)

        meta = _parse_frontmatter(raw)
        self.assertEqual(meta.get("name"), "regent")
        self.assertEqual(meta.get("license"), "Apache-2.0")
        self.assertIn("Antigravity >=2.43", meta.get("compatibility", ""))
        self.assertIn("SPDX-License-Identifier: Apache-2.0", raw)
        self.assertIn("[AGYIS-ROLE: regent]", raw)
        self.assertIn("[REGENT-HANDOFF-V1]", raw)

        self.assertTrue(SKILL_SYMLINK.is_symlink())
        self.assertEqual(os.readlink(SKILL_SYMLINK).replace("\\", "/"), "../../harness/skills/regent")
        self.assertEqual(SKILL_SYMLINK.resolve(), SKILL_PATH.parent.resolve())


if __name__ == "__main__":
    unittest.main()
