# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for zero-dependency YAML frontmatter parser (harness/utils/frontmatter.py)."""

from __future__ import annotations

import unittest

from harness.utils.frontmatter import _parse_inline_dict, _parse_scalar_or_inline, parse_frontmatter


class TestFrontmatterParser(unittest.TestCase):
    """Contract tests for _parse_inline_dict, _parse_scalar_or_inline, and parse_frontmatter."""

    def test_parse_scalar_or_inline_defaults_preserve_numeric_strings(self) -> None:
        """_parse_scalar_or_inline keeps numeric strings as str unless parse_int=True is passed."""
        raw_num = _parse_scalar_or_inline("42")
        self.assertIsInstance(raw_num, str)
        self.assertEqual(raw_num, "42")

        parsed_num = _parse_scalar_or_inline("42", parse_int=True)
        self.assertIsInstance(parsed_num, int)
        self.assertEqual(parsed_num, 42)

        self.assertIs(_parse_scalar_or_inline("true"), True)
        self.assertIs(_parse_scalar_or_inline("TRUE"), True)
        self.assertIs(_parse_scalar_or_inline("false"), False)
        self.assertEqual(_parse_scalar_or_inline('""'), "")
        self.assertEqual(_parse_scalar_or_inline("''"), "")

    def test_parse_inline_dict_empty_and_populated(self) -> None:
        """_parse_inline_dict returns {} on empty input and parses typed entries on populated input."""
        empty_res = _parse_inline_dict("{}")
        self.assertIsInstance(empty_res, dict)
        self.assertEqual(empty_res, {})

        ws_res = _parse_inline_dict("{   }")
        self.assertIsInstance(ws_res, dict)
        self.assertEqual(ws_res, {})

        pop_res = _parse_inline_dict("{a: 1, b: 'two', flag: true, off: FALSE, skipped}")
        self.assertEqual(
            pop_res,
            {"a": 1, "b": "two", "flag": True, "off": False},
        )

    def test_parse_frontmatter_inline_dicts_blocks_and_fallbacks(self) -> None:
        """parse_frontmatter handles empty/populated inline dicts, folded/literal blocks, lists, and missing fences."""
        doc = (
            "---\n"
            "name: demo-skill\n"
            "top_num: 42\n"
            "empty_meta: {}\n"
            "meta: {a: 1, b: 'two', active: true}\n"
            "empty_list: []\n"
            "tags: ['alpha', \"beta\"]\n"
            "indented_items:\n"
            "  - first-item\n"
            "  - second-item\n"
            "notes: |\n"
            "  first\n"
            "  second\n"
            "config:\n"
            "  retries: 3\n"
            "  items:\n"
            "    - 'one'\n"
            "    - two\n"
            "summary: >-\n"
            "  line one\n"
            "  line two\n"
            "---\n"
            "# Heading\n"
            "Body text.\n"
        )
        fm, body = parse_frontmatter(doc)
        self.assertEqual(fm["name"], "demo-skill")
        self.assertEqual(fm["top_num"], "42")
        self.assertIsInstance(fm["top_num"], str)
        self.assertEqual(fm["empty_meta"], {})
        self.assertEqual(fm["meta"], {"a": 1, "b": "two", "active": True})
        self.assertEqual(fm["empty_list"], [])
        self.assertEqual(fm["tags"], ["alpha", "beta"])
        self.assertEqual(fm["indented_items"], ["first-item", "second-item"])
        self.assertEqual(fm["summary"], "line one line two")
        self.assertEqual(fm["notes"], "first\nsecond")
        self.assertEqual(fm["config"], {"retries": 3, "items": ["one", "two"]})
        self.assertEqual(body, "# Heading\nBody text.\n")

        self.assertEqual(parse_frontmatter("plain markdown"), ({}, "plain markdown"))
        unclosed = "---\nname: broken\n"
        self.assertEqual(parse_frontmatter(unclosed), ({}, unclosed))

        eof_block_fm, _ = parse_frontmatter("---\nconfig:\n  retries: 3\n---\nbody\n")
        self.assertEqual(eof_block_fm, {"config": {"retries": 3}})
        eof_sublist_fm, _ = parse_frontmatter("---\nconfig:\n  items:\n    - one\n---\nbody\n")
        self.assertEqual(eof_sublist_fm, {"config": {"items": ["one"]}})


if __name__ == "__main__":
    unittest.main()
