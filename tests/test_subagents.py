#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic unit tests for PSL Specialist Subagents (harness/subagents.py).

Validates agent specification discovery, YAML frontmatter schemas,
archetype role mappings, toolgroup permission invariants, and sync operations.
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from harness.subagents import (
    DEFAULT_AGENTS_DIR,
    DEFAULT_TARGET_DIR,
    SWARM_RUNTIME_TOOLS,
    AgentArchetype,
    AgentSpec,
    ToolPermissions,
    get_agent_spec,
    list_agent_specs,
    load_agent_spec,
    rehydrate_subagent_session,
    sync_agent_definitions,
)


class TestSpecialistSubagents(unittest.TestCase):
    """Test suite for specialist subagent definitions and registry operations."""

    WRITE_TOOLS = {"write_file", "edit_file"}
    EXEC_TOOLS = {"run_command", "manage_task"}

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.isolated_path = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_list_agents_discovers_all_archetypes(self) -> None:
        """Zero shipped custom .md agents; all 9 Skill/Prompt-Template role playbooks exist."""
        from harness.agents import CANONICAL_ROLES
        from harness.subagents import list_role_playbooks

        agents = list_agent_specs()
        self.assertEqual(len(agents), 0)
        playbooks = list_role_playbooks()
        self.assertEqual(len(playbooks), 9)
        self.assertEqual(tuple(pb.role for pb in playbooks), CANONICAL_ROLES)

    def test_agent_schema_contracts(self) -> None:
        """All 9 role playbooks and Turn-0 templates satisfy required built-in dispatch contracts."""
        from harness.subagents import build_role_subagent_prompt, list_role_playbooks, recommend_builtin_typename

        playbooks = list_role_playbooks()
        self.assertEqual(len(playbooks), 9)
        self.assertEqual(recommend_builtin_typename("research"), "research")
        self.assertEqual(recommend_builtin_typename("investigator", pure_readonly=True), "research")
        repo_root = DEFAULT_AGENTS_DIR.parent.parent
        for pb in playbooks:
            with self.subTest(role=pb.role):
                self.assertEqual(pb.default_typename, "self")
                self.assertEqual(recommend_builtin_typename(pb.role), "self")
                self.assertTrue(pb.summary)
                self.assertTrue((repo_root / pb.skill_ref).is_file(), f"Missing role playbook: {pb.skill_ref}")
                prompt = build_role_subagent_prompt(pb.role, task="Execute scoped task")
                self.assertIn(f"[AGYIS-ROLE: {pb.role}]", prompt)
                self.assertIn('TypeName="self"', prompt)
                self.assertIn(pb.skill_ref, prompt)
                self.assertNotIn("agyis_builder", prompt)

    def test_builder_toolgroup_permissions(self) -> None:
        """Builder role playbook grants scoped write/exec and no uncoordinated delegation."""
        from harness.subagents import build_role_subagent_prompt, get_role_playbook

        pb = get_role_playbook("harness_builder")
        self.assertEqual(pb.role, "builder")
        self.assertEqual(pb.default_typename, "self")
        self.assertIn("READ+WRITE", pb.write_contract)
        prompt = build_role_subagent_prompt("builder", task="Fix parser")
        self.assertIn("[AGYIS-ROLE: builder]", prompt)

    def test_investigator_toolgroup_permissions(self) -> None:
        """Investigator role playbook allows scratch/artifacts + rea, read-only on product code."""
        from harness.subagents import build_role_subagent_prompt, get_role_playbook

        pb = get_role_playbook("agyis_investigator")
        self.assertEqual(pb.role, "investigator")
        self.assertIn("STRICTLY READ-ONLY on product code", pb.write_contract)
        self.assertIn("scratch/", pb.write_contract)
        prompt = build_role_subagent_prompt("investigator", task="Reproduce crash")
        self.assertIn("rea", prompt)

    def test_reviewer_toolgroup_permissions(self) -> None:
        """Reviewer (Hammer) role playbook is strictly read-only."""
        from harness.subagents import get_role_playbook

        pb = get_role_playbook("harness_reviewer")
        self.assertEqual(pb.role, "reviewer")
        self.assertIn("STRICTLY READ-ONLY", pb.write_contract)

    def test_auditor_toolgroup_permissions(self) -> None:
        """Auditor role playbook is verification-only and strictly read-only on code."""
        from harness.subagents import get_role_playbook

        pb = get_role_playbook("harness_auditor")
        self.assertEqual(pb.role, "auditor")
        self.assertIn("STRICTLY READ-ONLY", pb.write_contract)

    def test_custodian_toolgroup_permissions(self) -> None:
        """Custodian role playbook is read-only on code and handles git/hygiene custody."""
        from harness.subagents import get_role_playbook

        pb = get_role_playbook("harness_custodian")
        self.assertEqual(pb.role, "custodian")
        self.assertEqual(get_role_playbook("custodian").role, "custodian")
        self.assertIn("STRICTLY READ-ONLY", pb.write_contract)
        self.assertIn("git", pb.execute_contract.lower())

    def test_planner_toolgroup_permissions(self) -> None:
        """Planner role playbook is artifact-only and covers topology probes."""
        from harness.subagents import get_role_playbook

        pb = get_role_playbook("planner")
        self.assertEqual(pb.role, "planner")
        self.assertIn("ARTIFACT-ONLY", pb.write_contract)
        self.assertIn("agyis audit aff", pb.execute_contract)

    def test_coordinator_toolgroup_permissions(self) -> None:
        """Coordinator role playbook is artifact-only and orchestrates built-in subagents."""
        from harness.subagents import get_role_playbook

        pb = get_role_playbook("coordinator")
        self.assertEqual(pb.role, "coordinator")
        self.assertIn("ARTIFACT-ONLY", pb.write_contract)
        self.assertIn("self", pb.delegation_contract)

    def test_agyis_architect_toolgroup_permissions(self) -> None:
        """Architect and swarm_orchestrator playbooks capture macro and Knot mesh invariants."""
        from harness.subagents import build_role_subagent_prompt, get_role_playbook

        arch = get_role_playbook("agyis_architect")
        self.assertEqual(arch.role, "architect")
        self.assertIn("READ+WRITE", arch.write_contract)
        self.assertEqual(get_role_playbook("psl_main").role, "architect")

        swarm = get_role_playbook("swarm_orchestrator")
        self.assertEqual(swarm.role, "swarm_orchestrator")
        swarm_prompt = build_role_subagent_prompt("swarm_orchestrator", task="Sync mesh")
        self.assertIn("Conductor Invariant", swarm_prompt)
        self.assertIn("10-Minute PR Review Delay Fence", swarm_prompt)
        self.assertIn("operator_ledger.md", swarm_prompt)

    def test_get_agent_spec_lookups_and_aliases(self) -> None:
        """Legacy agent monikers normalize cleanly to the 9 canonical role slugs."""
        from harness.subagents import get_role_playbook

        for alias, expected in (
            ("agyis_architect", "architect"),
            ("psl-main", "architect"),
            ("agyis_builder", "builder"),
            ("harness-builder", "builder"),
            ("executioner", "builder"),
            ("agyis_reviewer", "reviewer"),
            ("hammer", "reviewer"),
            ("agyis_auditor", "auditor"),
            ("qa", "auditor"),
            ("agyis_planner", "planner"),
            ("agyis_coordinator", "coordinator"),
            ("orchestrator", "coordinator"),
            ("agyis_custodian", "custodian"),
            ("agyis_investigator", "investigator"),
            ("rca", "investigator"),
            ("swarm_orchestrator", "swarm_orchestrator"),
        ):
            self.assertEqual(get_role_playbook(alias).role, expected)
        self.assertIsNone(get_agent_spec("unknown_agent_spec"))

    def test_archetype_from_string(self) -> None:
        """AgentArchetype.from_string resolves canonical names and aliases, rejects invalid."""
        self.assertEqual(AgentArchetype.from_string("agyis_architect"), AgentArchetype.MAIN)
        self.assertEqual(AgentArchetype.from_string("agyis-architect"), AgentArchetype.MAIN)
        self.assertEqual(AgentArchetype.from_string("architect"), AgentArchetype.MAIN)
        self.assertEqual(AgentArchetype.from_string("main"), AgentArchetype.MAIN)
        self.assertEqual(AgentArchetype.from_string("psl_main"), AgentArchetype.MAIN)
        self.assertEqual(AgentArchetype.from_string("lead"), AgentArchetype.MAIN)
        self.assertEqual(AgentArchetype.from_string("general"), AgentArchetype.MAIN)
        self.assertEqual(AgentArchetype.from_string("default"), AgentArchetype.MAIN)

        self.assertEqual(
            AgentArchetype.from_string("executioner"), AgentArchetype.EXECUTIONER
        )
        self.assertEqual(
            AgentArchetype.from_string("builder"), AgentArchetype.EXECUTIONER
        )
        self.assertEqual(AgentArchetype.from_string("hammer"), AgentArchetype.HAMMER)
        self.assertEqual(AgentArchetype.from_string("reviewer"), AgentArchetype.HAMMER)
        self.assertEqual(AgentArchetype.from_string("auditor"), AgentArchetype.AUDITOR)
        self.assertEqual(
            AgentArchetype.from_string("qa_verifier"), AgentArchetype.AUDITOR
        )
        self.assertEqual(AgentArchetype.from_string("planner"), AgentArchetype.PLANNER)
        self.assertEqual(AgentArchetype.from_string("coordinator"), AgentArchetype.COORDINATOR)
        self.assertEqual(AgentArchetype.from_string("orchestrator"), AgentArchetype.COORDINATOR)
        self.assertEqual(AgentArchetype.from_string("swarm_orchestrator"), AgentArchetype.COORDINATOR)
        self.assertEqual(AgentArchetype.from_string("agyis_swarm_orchestrator"), AgentArchetype.COORDINATOR)
        self.assertEqual(AgentArchetype.from_string("custodian"), AgentArchetype.CUSTODIAN)
        self.assertEqual(AgentArchetype.from_string("harness_custodian"), AgentArchetype.CUSTODIAN)
        self.assertEqual(AgentArchetype.from_string("git_custodian"), AgentArchetype.CUSTODIAN)
        self.assertEqual(AgentArchetype.from_string("commit_gate"), AgentArchetype.CUSTODIAN)
        self.assertEqual(AgentArchetype.from_string("subagent_x_custodian"), AgentArchetype.CUSTODIAN)
        self.assertEqual(AgentArchetype.from_string("investigator"), AgentArchetype.INVESTIGATOR)
        self.assertEqual(AgentArchetype.from_string("agyis_investigator"), AgentArchetype.INVESTIGATOR)
        self.assertEqual(AgentArchetype.from_string("detective"), AgentArchetype.INVESTIGATOR)
        self.assertEqual(AgentArchetype.from_string("forensic"), AgentArchetype.INVESTIGATOR)

        # Colon variant notation (Antigravity 1.4.8+)
        self.assertEqual(AgentArchetype.from_string("builder:fast"), AgentArchetype.EXECUTIONER)
        self.assertEqual(AgentArchetype.from_string("agyis_builder:worker"), AgentArchetype.EXECUTIONER)
        self.assertEqual(AgentArchetype.from_string("investigator:rca"), AgentArchetype.INVESTIGATOR)
        self.assertEqual(AgentArchetype.from_string("planner:architecture"), AgentArchetype.PLANNER)

        from harness.agents import resolve_agent_name
        self.assertEqual(resolve_agent_name("builder:fast"), "builder:fast")
        self.assertEqual(resolve_agent_name("reviewer:strict"), "reviewer:strict")
        self.assertEqual(resolve_agent_name("agyis_auditor:strict"), "auditor:strict")

        with self.assertRaises(ValueError):
            AgentArchetype.from_string("non_existent_archetype")

    def test_sync_agent_definitions_to_isolated_directory(self) -> None:
        """sync_agent_definitions syncs explicit fixture .md files without __init__.py."""
        from harness.subagents import scaffold_agent_markdown

        src_dir = self.isolated_path / "src_agents"
        src_dir.mkdir()
        (src_dir / "__init__.py").write_text("# pkg\n", encoding="utf-8")
        (src_dir / "custom_builder.md").write_text(
            scaffold_agent_markdown("custom_builder", AgentArchetype.EXECUTIONER),
            encoding="utf-8",
        )
        target = self.isolated_path / "agents_target"
        synced = sync_agent_definitions(target_dir=target, source_dir=src_dir)

        self.assertEqual(len(synced), 1)
        self.assertFalse((target / "__init__.py").exists())
        self.assertTrue((target / "custom_builder.md").is_file())

    def test_agents_agents_mirror_in_sync(self) -> None:
        """Repository ships 0 custom .md agents, no .agents/agents mirror, and no root agents symlink."""
        source_specs = list_agent_specs(DEFAULT_AGENTS_DIR)
        self.assertEqual(len(source_specs), 0)
        self.assertFalse(DEFAULT_TARGET_DIR.exists())
        repo_root = DEFAULT_AGENTS_DIR.parent.parent
        self.assertFalse((repo_root / "agents").exists())
        self.assertFalse((repo_root / "agents").is_symlink())
        self.assertTrue((DEFAULT_AGENTS_DIR / "__init__.py").is_file())

    def test_zero_exploration_invariant_in_prompts(self) -> None:
        """Role playbooks enforce exploration/read-only invariants and prompt templates omit custom agyis_* agents."""
        from harness.subagents import build_role_subagent_prompt, list_role_playbooks

        playbooks = list_role_playbooks()
        self.assertEqual(len(playbooks), 9)
        for pb in playbooks:
            with self.subTest(role=pb.role):
                prompt = build_role_subagent_prompt(pb.role)
                self.assertIn(f"[AGYIS-ROLE: {pb.role}]", prompt)
                self.assertIn("TypeName=", prompt)
                self.assertIn(pb.skill_ref, prompt)

    def test_sync_agent_definitions_with_filter_and_dedup(self) -> None:
        """sync_agent_definitions supports agent_names filtering, dedup, and override on fixture specs."""
        from harness.subagents import scaffold_agent_markdown

        src_dir = self.isolated_path / "src_filter_agents"
        src_dir.mkdir()
        (src_dir / "agyis_builder.md").write_text(
            scaffold_agent_markdown("agyis_builder", AgentArchetype.EXECUTIONER),
            encoding="utf-8",
        )
        target = self.isolated_path / "filtered_agents"

        synced = sync_agent_definitions(target_dir=target, source_dir=src_dir, agent_names=["executioner"])
        self.assertEqual(len(synced), 1)
        self.assertEqual(synced[0].name, "agyis_builder.md")

        synced_dedup = sync_agent_definitions(target_dir=target, source_dir=src_dir, agent_names=["executioner"], dedup=True)
        self.assertEqual(len(synced_dedup), 0)

        synced_override = sync_agent_definitions(target_dir=target, source_dir=src_dir, agent_names=["executioner"], override=True)
        self.assertEqual(len(synced_override), 1)

    def test_rehydrate_subagent_session_completed(self) -> None:
        """rehydrate_subagent_session correctly detects completed session and extracts deltas."""
        conv_dir = self.isolated_path / "conv-completed-123"
        log_dir = conv_dir / ".system_generated" / "logs"
        log_dir.mkdir(parents=True)
        t_file = log_dir / "transcript.jsonl"

        lines = [
            json.dumps({
                "step_index": 1,
                "type": "USER_INPUT",
                "content": "You are `harness_builder` (executioner).\n<USER_REQUEST>Implement feature X in harness/core.py</USER_REQUEST>",
            }),
            json.dumps({
                "step_index": 2,
                "type": "MODEL_TURN",
                "tool_calls": [
                    {
                        "name": "replace_file_content",
                        "args": {
                            "TargetFile": "/path/to/harness/core.py",
                            "TargetContent": "old_code()",
                            "ReplacementContent": "new_code()",
                        },
                    }
                ],
            }),
            json.dumps({
                "step_index": 3,
                "type": "MODEL_TURN",
                "content": "Execution complete. All tasks passed.",
                "tool_calls": [
                    {
                        "name": "send_message",
                        "args": {"Recipient": "parent", "Message": "Done"},
                    }
                ],
                "status": "COMPLETED",
            }),
        ]
        t_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

        res = rehydrate_subagent_session("conv-completed-123", brain_dir=self.isolated_path)

        self.assertEqual(res["status"], "REHYDRATED_COMPLETED")
        self.assertIn("builder", res["role"].lower())
        self.assertIn("Implement feature X", res["prompt"])
        self.assertIn("/path/to/harness/core.py", res["completed_files"])
        self.assertGreater(len(res["diffs"]), 0)
        self.assertEqual(res["last_step"], 3)
        self.assertEqual(res["step_count"], 3)
        self.assertEqual(res["tool_calls_count"], 2)
        self.assertEqual(res["error"], "")

    def test_rehydrate_subagent_session_interrupted(self) -> None:
        """rehydrate_subagent_session detects abruptly terminated / interrupted subagents."""
        conv_dir = self.isolated_path / "conv-interrupted-456"
        log_dir = conv_dir / ".system_generated" / "logs"
        log_dir.mkdir(parents=True)
        t_file = log_dir / "transcript.jsonl"

        lines = [
            json.dumps({
                "step_index": 1,
                "type": "USER_INPUT",
                "content": "You are `harness_builder`.\n<USER_REQUEST>Refactor worker</USER_REQUEST>",
            }),
            json.dumps({
                "step_index": 2,
                "type": "MODEL_TURN",
                "tool_calls": [
                    {
                        "name": "run_command",
                        "args": {"CommandLine": "python3 worker.py"},
                    }
                ],
                "status": "INTERRUPTED",
            }),
        ]
        t_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

        res = rehydrate_subagent_session("conv-interrupted-456", brain_dir=self.isolated_path)
        self.assertEqual(res["status"], "REHYDRATED_INTERRUPTED")
        self.assertEqual(res["last_step"], 2)
        self.assertEqual(res["step_count"], 2)

    def test_rehydrate_subagent_session_failed(self) -> None:
        """rehydrate_subagent_session detects fatal crash / failed subagent session."""
        conv_dir = self.isolated_path / "conv-failed-789"
        log_dir = conv_dir / ".system_generated" / "logs"
        log_dir.mkdir(parents=True)
        t_file = log_dir / "transcript.jsonl"

        lines = [
            json.dumps({
                "step_index": 1,
                "type": "USER_INPUT",
                "content": "You are `harness_auditor`.\n<USER_REQUEST>Audit suite</USER_REQUEST>",
            }),
            json.dumps({
                "step_index": 2,
                "type": "MODEL_TURN",
                "status": "FAILED",
                "error": "SyntaxError: invalid syntax",
                "content": "Traceback (most recent call last):\n  File 'test.py', line 12",
            }),
        ]
        t_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

        res = rehydrate_subagent_session("conv-failed-789", brain_dir=self.isolated_path)
        self.assertEqual(res["status"], "REHYDRATED_FAILED")
        self.assertIn("SyntaxError", res["error"])
        self.assertEqual(res["last_step"], 2)

    def test_rehydrate_subagent_not_found(self) -> None:
        """rehydrate_subagent_session raises FileNotFoundError for missing sessions."""
        with self.assertRaises(FileNotFoundError):
            rehydrate_subagent_session("non-existent-session-id", brain_dir=self.isolated_path)

    def test_cli_agents_rehydrate_command(self) -> None:
        """CLI invocation 'psl agents rehydrate --id <id> --json' executes cleanly."""
        from unittest.mock import patch
        import io
        from harness.cli import main as cli_main

        conv_dir = self.isolated_path / "conv-cli-test"
        log_dir = conv_dir / ".system_generated" / "logs"
        log_dir.mkdir(parents=True)
        t_file = log_dir / "transcript.jsonl"
        t_file.write_text(
            json.dumps({
                "step_index": 1,
                "type": "USER_INPUT",
                "content": "You are `harness_builder`.\n<USER_REQUEST>CLI rehydrate test</USER_REQUEST>",
                "status": "COMPLETED",
            }) + "\n",
            encoding="utf-8",
        )

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = cli_main([
                "agents",
                "rehydrate",
                "--id",
                "conv-cli-test",
                "--brain-dir",
                str(self.isolated_path),
                "--json",
            ])
            self.assertEqual(code, 0)
            data = json.loads(mock_out.getvalue())
            self.assertEqual(data["conversation_id"], "conv-cli-test")
            self.assertEqual(data["status"], "REHYDRATED_COMPLETED")

    def test_all_capability_bundles_include_send_message(self) -> None:
        """Every capability bundle in CAPABILITY_BUNDLES must include 'send_message'."""
        from harness.subagents import CAPABILITY_BUNDLES

        for bundle_name, tools in CAPABILITY_BUNDLES.items():
            self.assertIn(
                "send_message",
                tools,
                f"Capability bundle '{bundle_name}' must include 'send_message'",
            )

    def test_all_specialist_agents_include_send_message(self) -> None:
        """Every specialist agent must include 'send_message' in tools and allowed_tools."""
        agents = list_agent_specs()
        for agent in agents:
            self.assertIn(
                "send_message",
                agent.allowed_tools,
                f"Specialist agent '{agent.name}' must include 'send_message' in allowed_tools",
            )
            self.assertIn(
                "send_message",
                agent.tools,
                f"Specialist agent '{agent.name}' must include 'send_message' in tools",
            )

    def test_no_contradictory_write_permissions(self) -> None:
        """No agent may declare 'write: false' while 'enable_write_tools: true'."""
        agents = list_agent_specs()
        for agent in agents:
            self.assertFalse(
                not agent.permissions.write and agent.permissions.enable_write_tools,
                f"Agent '{agent.name}' has contradictory write: false and enable_write_tools: true",
            )

    def test_rehydrate_v234_write_edit_and_post_message(self) -> None:
        """rehydrate_subagent_session parses write_file/edit_file (Path/Target/Replacement/Content) and post_message/finish."""
        conv_dir = self.isolated_path / "conv-v234-rehydrate"
        log_dir = conv_dir / ".system_generated" / "logs"
        log_dir.mkdir(parents=True)
        t_file = log_dir / "transcript.jsonl"
        lines = [
            json.dumps({
                "step_index": 1,
                "type": "USER_INPUT",
                "content": "You are `agyis_builder` (executioner).\n<USER_REQUEST>Patch foo.py</USER_REQUEST>",
            }),
            json.dumps({
                "step_index": 2,
                "type": "MODEL_TURN",
                "tool_calls": [
                    {
                        "name": "write_file",
                        "args": {"Path": "/repo/new_mod.py", "Content": "x = 1\n"},
                    },
                    {
                        "name": "edit_file",
                        "args": {"Path": "/repo/foo.py", "Target": "a = 1", "Replacement": "a = 2"},
                    },
                    {
                        "name": "post_message",
                        "args": {"text": "@coordinator [done] Patched foo.py"},
                    },
                ],
            }),
        ]
        t_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        res = rehydrate_subagent_session("conv-v234-rehydrate", brain_dir=self.isolated_path)
        self.assertEqual(res["status"], "REHYDRATED_COMPLETED")
        self.assertEqual(res["completed_files"], ["/repo/new_mod.py", "/repo/foo.py"])
        self.assertTrue(any("+++ /repo/new_mod.py" in d for d in res["diffs"]))
        self.assertTrue(any("- a = 1\n+ a = 2" in d for d in res["diffs"]))

    def test_agents_validate_json_and_inherit_mcp(self) -> None:
        """agyis agents validate --json emits structured JSON and validator accepts inheritMcp/mcpServers."""
        import io
        from unittest.mock import patch
        from harness.cli import build_parser
        from harness.commands.agents import cmd_agents
        from harness.subagents import load_agent_spec, validate_agent_spec

        parser = build_parser()
        args = parser.parse_args(["agents", "validate", "--json"])
        out = io.StringIO()
        with patch("sys.stdout", out):
            rc = cmd_agents(args)
        self.assertEqual(rc, 0)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["valid"])
        self.assertEqual(payload["total"], 0)
        self.assertEqual(payload["custom_agent_files"], 0)
        self.assertEqual(payload["playbooks"], 9)
        self.assertEqual(payload["dispatch_mode"], "builtin-role-pinned")
        self.assertNotIn("quota_mode", payload)

        agent_md = self.isolated_path / "mcp_agent.md"
        agent_md.write_text(
            "---\n"
            "name: mcp_agent\n"
            "archetype: planner\n"
            "description: Planner with inheritMcp and mcpServers\n"
            "inheritCustomizations: true\n"
            "inheritMcp: true\n"
            "mcpServers:\n"
            "  - rea\n"
            "permissions:\n"
            "  read: true\n"
            "  write: true\n"
            "  execute: true\n"
            "  subagents: true\n"
            "tools:\n"
            "  - read_file\n"
            "  - write_file\n"
            "  - run_command\n"
            "  - invoke_subagent\n"
            "---\n"
            "# Planner\n\n## Zero-Exploration Invariant\nRead target files directly.\n",
            encoding="utf-8",
        )
        self.assertEqual(validate_agent_spec(agent_md), [])
        spec = load_agent_spec(agent_md)
        self.assertTrue(spec.inherit_mcp)
        self.assertEqual(spec.mcp_servers, ("rea",))


if __name__ == "__main__":
    unittest.main()


