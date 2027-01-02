# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Sole-owner unit tests for hooks.json schema, matcher, and registration contracts (DEF-04 / ADR-028).
"""

from __future__ import annotations

import json
from pathlib import Path
import unittest

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOKS_JSON_PATH = REPO_ROOT / "harness" / "hooks" / "hooks.json"


def _load_hooks_json() -> dict:
    assert HOOKS_JSON_PATH.is_file(), f"Missing hooks.json at {HOOKS_JSON_PATH}"
    return json.loads(HOOKS_JSON_PATH.read_text(encoding="utf-8"))


class TestHooksJson(unittest.TestCase):
    def test_hooks_json_consolidates_pre_and_post_tool_use(self) -> None:
        cfg = _load_hooks_json()
        self.assertEqual(len(cfg), 5)
        self.assertEqual(set(cfg.keys()), {
            "agyis-pre-tool-use",
            "agyis-post-tool-use",
            "agyis-stop-verification-fence",
            "agyis-compaction-advisory",
            "agyis-post-invocation",
        })
        pre_entries = [name for name, spec in cfg.items() if "PreToolUse" in spec]
        post_entries = [name for name, spec in cfg.items() if "PostToolUse" in spec]
        self.assertEqual(pre_entries, ["agyis-pre-tool-use"])
        self.assertEqual(post_entries, ["agyis-post-tool-use"])
        self.assertEqual(
            cfg["agyis-pre-tool-use"]["PreToolUse"][0]["hooks"][0]["command"],
            'PYTHONPATH="${PLUGIN_ROOT:-.}${PYTHONPATH:+:$PYTHONPATH}" python3 -m harness.hooks.runner pre-tool-use',
        )
        self.assertEqual(
            cfg["agyis-post-tool-use"]["PostToolUse"][0]["hooks"][0]["command"],
            'PYTHONPATH="${PLUGIN_ROOT:-.}${PYTHONPATH:+:$PYTHONPATH}" python3 -m harness.hooks.runner post-tool-use',
        )
        self.assertIn("Stop", cfg["agyis-stop-verification-fence"])
        self.assertIn("PreInvocation", cfg["agyis-compaction-advisory"])
        self.assertIn("SessionStart", cfg["agyis-compaction-advisory"])

    def test_post_tool_use_matcher_includes_call_mcp_tool(self) -> None:
        """Asserts that hooks.json PostToolUse matcher includes call_mcp_tool and all core tools (DEF-04)."""
        cfg = _load_hooks_json()

        post_block = cfg.get("agyis-post-tool-use")
        self.assertIsNotNone(post_block, "agyis-post-tool-use hook configuration missing")

        post_tool_use = post_block.get("PostToolUse", [])
        self.assertTrue(len(post_tool_use) > 0, "agyis-post-tool-use has empty PostToolUse")

        matchers = [entry.get("matcher", "") for entry in post_tool_use]
        self.assertTrue(
            any("call_mcp_tool" in m for m in matchers),
            f"Expected 'call_mcp_tool' in PostToolUse matcher, got: {matchers}",
        )
        combined_matcher = "|".join(matchers)
        for token in (
            "grep_search",
            "find_by_name",
            "list_dir",
            "read_board",
            "search_web",
            "mcp_cua-driver_.*",
            "mcp_chrome-devtools_.*",
            "mcp_google_workspace_.*",
            "edit_file",
            "write_file",
            "replace_file_content",
            "write_to_file",
        ):
            self.assertIn(token, combined_matcher, f"Missing '{token}' in hooks.json PostToolUse matcher")

    def test_pre_invocation_session_start_stop_and_post_invocation_blocks(self) -> None:
        """Asserts PreInvocation, SessionStart, Stop, and PostInvocation registration & wire keys."""
        from harness.hooks.composite_dispatch import COMPOSITE_HOOK_MEMBERS
        from harness.hooks.wire_compat import POST_INVOCATION_WIRE_KEYS

        cfg = _load_hooks_json()

        # PreInvocation & SessionStart (compaction advisory)
        self.assertIn("agyis-compaction-advisory", cfg)
        advisory_config = cfg["agyis-compaction-advisory"]
        for event in ("PreInvocation", "SessionStart"):
            self.assertIn(event, advisory_config)
            entries = advisory_config[event]
            self.assertIsInstance(entries, list)
            self.assertGreater(len(entries), 0)
            self.assertEqual(entries[0].get("type"), "command")
            self.assertIn("runner pre-invocation", entries[0].get("command", ""))
            self.assertEqual(entries[0].get("timeout"), 5)

        # token-proximity dispatched via consolidated pre-tool-use
        pre_tool = cfg["agyis-pre-tool-use"]["PreToolUse"]
        self.assertGreater(len(pre_tool), 0)
        self.assertEqual(pre_tool[0].get("matcher"), ".*")
        self.assertIn("pre-tool-use", pre_tool[0]["hooks"][0]["command"])
        self.assertIn("token-proximity", COMPOSITE_HOOK_MEMBERS["pre-tool-use"])
        self.assertIn("anti-drift", COMPOSITE_HOOK_MEMBERS["pre-tool-use"])

        # Stop verification fence
        stop_list = cfg["agyis-stop-verification-fence"]["Stop"]
        self.assertIsInstance(stop_list, list)
        self.assertEqual(len(stop_list), 1)
        self.assertEqual(stop_list[0].get("type"), "command")
        self.assertIn("verification-fence", stop_list[0].get("command", ""))
        self.assertEqual(stop_list[0].get("timeout"), 5)

        # PostInvocation block & wire keys
        self.assertIn("agyis-post-invocation", cfg)
        post_list = cfg["agyis-post-invocation"]["PostInvocation"]
        self.assertIsInstance(post_list, list)
        self.assertEqual(len(post_list), 1)
        self.assertEqual(post_list[0]["type"], "command")
        self.assertIn("post-invocation", post_list[0]["command"])
        self.assertEqual(post_list[0].get("timeout"), 5)
        self.assertEqual(POST_INVOCATION_WIRE_KEYS, frozenset({"injectSteps", "terminationBehavior"}))


# ── Migrated W2B-1 tests ─────────────────────────────────────────────────────
import argparse
import io
import os
import tempfile
from unittest import mock
from unittest.mock import patch
from harness.cli_parsers_core import register_core_parsers
from harness.hooks import runner
from harness.hooks.runner import ALIASES, HOOK_MODULES
from harness.release.sync_check import run_sync_check
from harness.runtime.aff import MAX_AFF_DISK_CACHE, _AFF_CACHE_VERSION, _collect_pkg_facts, audit_architectural_fitness
from harness.runtime.hygiene_checks import check_hooks_health
from harness.subagents.tool_registry import (
    ANTIGRAVITY_PLATFORM_TOOLS,
    CANONICAL_PLATFORM_TOOLS,
    MAX_AGENT_TOOLS,
    ROOT_PLAN_MODE_TOOLS,
)
from harness.subagents.validator import validate_agent_spec

class TestHooksJsonSymlinkAndMatchers(unittest.TestCase):
    """Root hooks.json symlink and composite matcher contracts (migrated from test_hooks_v2_34_compat)."""

    def test_hooks_json_symlink_and_matchers(self) -> None:
        root_hooks = Path(__file__).resolve().parents[2] / "hooks.json"
        self.assertTrue(root_hooks.is_symlink(), "Root hooks.json must be a symlink")
        self.assertEqual(os.readlink(root_hooks).replace("\\", "/"), "harness/hooks/hooks.json")

        from harness.hooks.composite_dispatch import POST_TOOL_HOOK_SPECS, PRE_TOOL_HOOK_SPECS

        hooks_target = Path(__file__).resolve().parents[2] / "harness" / "hooks" / "hooks.json"
        cfg = json.loads(hooks_target.read_text(encoding="utf-8"))
        self.assertEqual(cfg["agyis-pre-tool-use"]["PreToolUse"][0]["matcher"], ".*")
        self.assertIn("call_mcp_tool", cfg["agyis-post-tool-use"]["PostToolUse"][0]["matcher"])
        self.assertIn("mcp_.*", cfg["agyis-post-tool-use"]["PostToolUse"][0]["matcher"])
        self.assertIn("read_file", cfg["agyis-post-tool-use"]["PostToolUse"][0]["matcher"])

        pre_map = {name: pat.pattern for name, _, pat in PRE_TOOL_HOOK_SPECS}
        post_map = {name: pat.pattern for name, _, pat in POST_TOOL_HOOK_SPECS}

        drift_matcher = pre_map["anti-drift"]
        self.assertIn("write_file", drift_matcher)
        self.assertIn("edit_file", drift_matcher)
        self.assertIn("run_command", drift_matcher)

        loop_matcher = pre_map["anti-loop"]
        self.assertIn("read_file", loop_matcher)
        self.assertIn("swarm", loop_matcher)
        self.assertIn("run_workflow", loop_matcher)

        cmd_matcher = pre_map["command-safety"]
        self.assertIn("swarm", cmd_matcher)
        self.assertIn("run_workflow", cmd_matcher)
        self.assertIn("mcp_.*", cmd_matcher)

        compactor_matcher = post_map["compactor"]
        self.assertIn("read_file", compactor_matcher)

        fence_pre = pre_map["verification-fence"]
        self.assertIn("write_file", fence_pre)
        fence_post = post_map["post-verification-fence"]
        self.assertIn("mcp_.*", fence_post)



class TestCliChoicesV235ToolsAndHooksHealth(unittest.TestCase):
    """CLI choices, v2.35 tool registry, hooks health, AFF cache bounds, and sync-check contracts."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)


    def tearDown(self) -> None:
        self.tmp.cleanup()


    def test_cli_choices_v235_tools_hooks_health_aff_and_sync_check(self) -> None:
        import argparse
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest="command")
        register_core_parsers(sub)
        hook_choices = sub._name_parser_map["hook"]._actions[1].choices
        self.assertEqual(set(hook_choices), set(HOOK_MODULES) | set(ALIASES))
        audit_choices = sub._name_parser_map["audit"]._actions[1].choices
        self.assertIn("sync-check", audit_choices)
        aff_args = parser.parse_args(["audit", "aff", "--strict-no-baseline", "--update-baseline"])
        self.assertIs(aff_args.strict_no_baseline, True)
        self.assertIs(aff_args.update_baseline, True)

        self.assertEqual(len(CANONICAL_PLATFORM_TOOLS), 19)
        self.assertLessEqual(len(CANONICAL_PLATFORM_TOOLS), MAX_AGENT_TOOLS)
        self.assertTrue({"update_focus", "update_steps", "manage_subagents"}.issubset(CANONICAL_PLATFORM_TOOLS))
        self.assertEqual(ROOT_PLAN_MODE_TOOLS, frozenset({"enter_plan_mode", "exit_plan_mode"}))
        self.assertTrue(ROOT_PLAN_MODE_TOOLS.issubset(ANTIGRAVITY_PLATFORM_TOOLS))

        bad_agent = self.root / "bad_agent.md"
        bad_agent.write_text(
            "---\nname: x\narchetype: executioner\ntools: [read_file, enter_plan_mode]\n---\nZero-Exploration Invariant\n",
            encoding="utf-8",
        )
        errs = validate_agent_spec(bad_agent)
        self.assertTrue(any("root-session-only" in e for e in errs))

        script_hook = self.root / "my_custom_hook.py"
        script_hook.write_text("import json\nprint(json.dumps({'decision': 'allow'}))\n", encoding="utf-8")
        hooks_json = self.root / "hooks.json"
        hooks_json.write_text(
            json.dumps({"custom": {"PreToolUse": [{"matcher": "read_file", "hooks": [{"type": "command", "command": f"python3 {script_hook}"}]}]}}),
            encoding="utf-8",
        )
        hh = check_hooks_health(hooks_path=hooks_json)
        self.assertEqual(hh["status"], "OK")
        self.assertIn("audited_paths", hh)
        self.assertIn(str(hooks_json), hh["audited_paths"])

        # JS unbounded cache smell + bounded AFF disk cache + sync-check parity
        pkg = self.root / "pkg"
        (pkg / "assets").mkdir(parents=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "assets" / "leaky.js").write_text("const resultCache = new Map();\nfunction add(k, v) { resultCache.set(k, v); }\n", encoding="utf-8")
        aff_rep = audit_architectural_fitness(workspace_root=self.root, target_pkg="pkg")
        self.assertTrue(any(d.smell_type == "UNBOUNDED_CACHE" and "leaky.js" in d.file for d in aff_rep.smell_defects))

        oversized_cache = {f"k{i}": {"total_lines": 1, "top_level_defs": 0, "class_methods": [], "imports": [], "smells": []} for i in range(MAX_AFF_DISK_CACHE + 25)}
        with patch.dict(os.environ, {"AGYIS_HARNESS_STATE_DIR": str(self.root / "aff_state")}, clear=False):
            cfile = self.root / "aff_state" / f"aff_facts_v{_AFF_CACHE_VERSION}.json"
            cfile.parent.mkdir(parents=True, exist_ok=True)
            cfile.write_text(json.dumps(oversized_cache), encoding="utf-8")
            py_files = [self.root / "pkg" / f"m{i}.py" for i in range(16)]
            for pf in py_files:
                pf.write_text("x = 1\n", encoding="utf-8")
            _collect_pkg_facts(py_files)
            reloaded = json.loads(cfile.read_text(encoding="utf-8"))
            self.assertLessEqual(len(reloaded), MAX_AFF_DISK_CACHE)

        (self.root / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "1.0.0"\n', encoding="utf-8")
        (self.root / "plugin.json").write_text('{"name": "x", "version": "1.0.0"}', encoding="utf-8")
        (self.root / "website").mkdir()
        (self.root / "website" / "index.html").write_text("<p>2,000 tests</p>", encoding="utf-8")
        tdir = self.root / "tests"
        tdir.mkdir()
        (tdir / "test_sample.py").write_text(
            "import unittest\nclass S(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(1, 1)\n",
            encoding="utf-8",
        )
        sc_default = run_sync_check(workspace_root=self.root, include_site=False)
        sc_site = run_sync_check(workspace_root=self.root, include_site=True)
        self.assertEqual(sc_default["status"], "PASS")
        self.assertEqual(sc_site["status"], "FAIL")



class TestHooksJsonSessionStartSupport(unittest.TestCase):
    """SessionStart hook registration and runner support (migrated from test_crosstalk_hooks)."""

    def test_hooks_json_and_runner_support_session_start(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        hooks_path = repo_root / "harness" / "hooks" / "hooks.json"
        hooks_map = json.loads(hooks_path.read_text(encoding="utf-8"))
        self.assertEqual(len(hooks_map), 5)
        self.assertIn("SessionStart", hooks_map["agyis-compaction-advisory"])
        self.assertEqual(
            hooks_map["agyis-compaction-advisory"]["SessionStart"][0]["command"],
            'PYTHONPATH="${PLUGIN_ROOT:-.}${PYTHONPATH:+:$PYTHONPATH}" python3 -m harness.hooks.runner pre-invocation',
        )
        self.assertTrue(runner.is_pre_invocation_context("session-start"))
        self.assertTrue(runner.is_pre_invocation_context("SessionStart"))
        self.assertTrue(runner.is_pre_invocation_context("unknown", json.dumps({"hookEventName": "SessionStart"})))

        health = check_hooks_health(hooks_path)
        self.assertEqual(health["status"], "OK")
        self.assertEqual(health["failures"], [])
        self.assertIn("pre-invocation", health["checked_hooks"])
        self.assertIn("pre-tool-use", health["checked_hooks"])
        self.assertIn("post-tool-use", health["checked_hooks"])

        buf = io.StringIO()
        with mock.patch("sys.stdout", buf), mock.patch.dict(os.environ, {}, clear=True):
            rc = runner.run_hook("session-start", "{bad json")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue()), {"injectSteps": []})


if __name__ == "__main__":
    unittest.main()
