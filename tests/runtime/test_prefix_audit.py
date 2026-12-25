# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for Turn-0 Prefix & KV-Cache Hygiene Auditor (`harness/runtime/prefix_audit.py`)."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from harness.cli import build_parser
from harness.commands.audit import cmd_audit
from harness.commands.doctor import cmd_doctor
from harness.runtime.prefix_audit import (
    CUSTOMIZATION_TOKEN_BUDGET,
    audit_turn0_prefix,
    render_prefix_audit_cli,
)


def _write_skill(root: Path, name: str, body: str = "Clean skill instructions.\n") -> Path:
    sdir = root / name
    sdir.mkdir(parents=True, exist_ok=True)
    sm = sdir / "SKILL.md"
    sm.write_text(f"---\nname: {name}\ndescription: Summary for {name}.\n---\n\n{body}", encoding="utf-8")
    return sm


class TestTurn0PrefixAudit(unittest.TestCase):
    """Verifies <100ms Turn-0 breakdown, duplicate & self-repo notes, volatile scans, and 20k budget."""

    def test_clean_workspace_breakdown_and_latency(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "app"
            cfg = root / "config"
            (ws / ".agents" / "rules").mkdir(parents=True)
            (ws / "AGENTS.md").write_text("# Workspace Rules\nKeep edits surgical.\n", encoding="utf-8")
            (ws / "GEMINI.md").write_text("# Gemini Notes\nBatch parallel reads.\n", encoding="utf-8")
            (ws / ".agents" / "rules" / "style.md").write_text("Prefer pure stdlib.\n", encoding="utf-8")
            _write_skill(ws / ".agents" / "skills", "repo-local-helper")
            _write_skill(cfg / "plugins" / "demo-plugin" / "skills", "global-helper")
            cfg.mkdir(parents=True, exist_ok=True)
            (cfg / "mcp_config.json").write_text(
                json.dumps({"mcpServers": {"docs": {"command": "npx", "description": "Docs lookup"}}}),
                encoding="utf-8",
            )

            report = audit_turn0_prefix(ws, config_dir=cfg)
            self.assertEqual(report["status"], "PASS")
            self.assertLess(report["elapsed_ms"], 100.0)
            self.assertEqual(report["rules"]["count"], 3)
            self.assertEqual(report["skills"]["count"], 2)
            self.assertEqual(report["mcp"]["count"], 1)
            self.assertEqual(report["duplicate_skills"]["count"], 0)
            self.assertEqual(report["volatile_tokens"]["count"], 0)
            self.assertFalse(report["budget"]["over_budget"])
            self.assertFalse(report["budget"]["mcp_priority_crowding"])
            self.assertEqual(report["budget"]["limit_tokens"], CUSTOMIZATION_TOKEN_BUDGET)
            self.assertIsNone(report["self_repo_dual_load_note"])

            rendered = render_prefix_audit_cli(report)
            self.assertIn("Turn-0 Prefix & KV-Cache Hygiene Audit [PASS]", rendered)
            self.assertIn("Budget (20k):", rendered)

    def test_consumer_duplicate_skills_flagged_with_remediation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "consumer"
            cfg = root / "config"
            _write_skill(ws / ".agents" / "skills", "audio-ops")
            _write_skill(cfg / "plugins" / "agyis-harness" / "skills", "audio-ops")

            report = audit_turn0_prefix(ws, config_dir=cfg)
            self.assertEqual(report["status"], "WARNING")
            self.assertEqual(report["duplicate_skills"]["count"], 1)
            self.assertEqual(report["duplicate_skills"]["duplicates"], ["audio-ops"])
            self.assertTrue(any("agyis skills --prune-duplicates" in tip for tip in report["remediations"]))

    def test_self_repo_emits_readonly_info_note_without_false_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "agyis-harness"
            cfg = root / "config"
            (ws / "harness" / "hooks").mkdir(parents=True)
            (ws / "pipeline").mkdir(parents=True)
            (ws / "harness" / "__init__.py").write_text("__version__ = '2.2.0'\n", encoding="utf-8")
            (ws / "harness" / "cli.py").write_text("# cli\n", encoding="utf-8")
            (ws / "harness" / "hooks" / "hooks.json").write_text("{}", encoding="utf-8")
            (ws / "pipeline" / "harvest_conversations.py").write_text("# harvest\n", encoding="utf-8")
            (ws / "plugin.json").write_text(json.dumps({"name": "agyis-harness"}), encoding="utf-8")
            _write_skill(ws / "harness" / "skills", "cockpit-director")
            ws_skills = ws / ".agents" / "skills"
            ws_skills.mkdir(parents=True)
            (ws_skills / "cockpit-director").symlink_to("../../harness/skills/cockpit-director")

            _write_skill(cfg / "plugins" / "agyis-harness" / "skills", "cockpit-director")

            report = audit_turn0_prefix(ws, config_dir=cfg)
            self.assertEqual(report["status"], "PASS")
            self.assertEqual(report["duplicate_skills"]["count"], 0)
            note = report["self_repo_dual_load_note"]
            self.assertIsNotNone(note)
            self.assertEqual(note["severity"], "INFO")
            self.assertTrue(note["read_only"])
            self.assertEqual(note["workspace_skill_count"], 1)
            self.assertIn("agyis-harness", note["plugin_names"])
            self.assertIn("INFO:", render_prefix_audit_cli(report))

    def test_volatile_token_scanner_detects_all_four_categories_and_ignores_skill_code_fences(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "repo"
            cfg = root / "config"
            ws.mkdir()
            cfg.mkdir()
            (ws / "AGENTS.md").write_text(
                "<!-- SPDX-License-Identifier: Apache-2.0 -->\n"
                "<!-- Copyright (c) 2026 Example -->\n"
                "Generated at 2026-12-25T18:30:00Z\n"
                "Current step_count=42\n"
                "Session: 12345678-1234-4123-8123-123456789abc\n"
                "Repo: /home/alice/dev/project\n",
                encoding="utf-8",
            )
            _write_skill(
                ws / ".agents" / "skills",
                "fenced-example",
                body="```bash\necho $(date) --since 2026-01-01T00:00:00Z\n```\n",
            )

            report = audit_turn0_prefix(ws, config_dir=cfg)
            self.assertEqual(report["status"], "WARNING")
            by_kind = report["volatile_tokens"]["by_kind"]
            self.assertEqual(by_kind["timestamp"], 1)
            self.assertEqual(by_kind["dynamic_counter"], 1)
            self.assertEqual(by_kind["uuid"], 1)
            self.assertEqual(by_kind["local_home_path"], 1)
            self.assertEqual(report["volatile_tokens"]["count"], 4)
            self.assertTrue(any("hardcoded /home/..." in tip for tip in report["remediations"]))
            self.assertTrue(any("volatile timestamps" in tip for tip in report["remediations"]))

    def test_budget_overflow_and_mcp_priority_crowding_trigger_fail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "heavy"
            cfg = root / "config"
            ws.mkdir()
            cfg.mkdir()
            # 60,000 bytes -> ~15,000 tokens in rules + 4 eager MCP servers -> ~6,000+ tokens => >20,000
            (ws / "AGENTS.md").write_text("Rule line payload.\n" * 3200, encoding="utf-8")
            (cfg / "mcp_config.json").write_text(
                json.dumps({
                    "mcpServers": {
                        f"srv_{i}": {"eager": True, "description": f"Eager server {i}"}
                        for i in range(4)
                    }
                }),
                encoding="utf-8",
            )

            report = audit_turn0_prefix(ws, config_dir=cfg)
            self.assertEqual(report["status"], "FAIL")
            self.assertTrue(report["budget"]["over_budget"])
            self.assertTrue(report["budget"]["mcp_priority_crowding"])
            self.assertGreater(report["total_estimated_tokens"], CUSTOMIZATION_TOKEN_BUDGET)
            rendered = render_prefix_audit_cli(report)
            self.assertIn("[OVER BUDGET]", rendered)
            self.assertIn("[MCP PRIORITY CROWDING]", rendered)

    def test_cli_dispatch_audit_prefix_and_doctor_cache(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir()
            cfg.mkdir()
            (ws / "AGENTS.md").write_text("# Clean rules\n", encoding="utf-8")

            parser = build_parser()
            args_audit = parser.parse_args(["audit", "prefix", "-w", str(ws), "--config-dir", str(cfg), "--json"])
            buf_audit = io.StringIO()
            with contextlib.redirect_stdout(buf_audit):
                rc_audit = cmd_audit(args_audit)
            self.assertEqual(rc_audit, 0)
            data_audit = json.loads(buf_audit.getvalue())
            self.assertEqual(data_audit["status"], "PASS")
            self.assertEqual(data_audit["rules"]["count"], 1)

            args_doc = parser.parse_args(["doctor", "--cache", "-w", str(ws), "--config-dir", str(cfg), "--json"])
            buf_doc = io.StringIO()
            with contextlib.redirect_stdout(buf_doc):
                rc_doc = cmd_doctor(args_doc)
            self.assertEqual(rc_doc, 0)
            data_doc = json.loads(buf_doc.getvalue())
            self.assertEqual(data_doc["status"], "PASS")
            self.assertEqual(data_doc["total_estimated_tokens"], data_audit["total_estimated_tokens"])


if __name__ == "__main__":
    unittest.main()
