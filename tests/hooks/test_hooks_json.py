# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unit tests for hooks.json configuration contracts (DEF-04 / ADR-028).
"""

from __future__ import annotations

import json
from pathlib import Path
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestHooksJson(unittest.TestCase):
    def test_post_tool_use_matcher_includes_call_mcp_tool(self) -> None:
        """Asserts that hooks.json PostToolUse matcher includes call_mcp_tool (DEF-04)."""
        hooks_path = REPO_ROOT / "harness" / "hooks" / "hooks.json"
        self.assertTrue(hooks_path.is_file(), f"Missing hooks.json at {hooks_path}")

        with open(hooks_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)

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


if __name__ == "__main__":
    unittest.main()
