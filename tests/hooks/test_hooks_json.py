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


if __name__ == "__main__":
    unittest.main()
