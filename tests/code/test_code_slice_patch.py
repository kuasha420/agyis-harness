# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic tests for `harness.code.slice_patch` (opt-in 4-char hash slice & atomic patch).
"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from harness.code.slice_patch import format_slice_text, line_hash, patch_file, slice_file


class TestCodeSlicePatch(unittest.TestCase):
    """Validates deterministic 4-char blake2b hashes, slices, atomic patches, and stale rejection."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.sample = self.root / "app.py"
        self.sample.write_text(
            "def greet(name):\n"
            "    msg = f'hi {name}'\n"
            "    return msg\n"
            "\n"
            "VALUE = 10\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_line_hash_deterministic_and_slice_formats(self) -> None:
        h1 = line_hash("def greet(name):\n")
        h2 = line_hash("def greet(name):")
        self.assertEqual(len(h1), 4)
        self.assertEqual(h1, h2)
        self.assertNotEqual(h1, line_hash("def greet(other):"))

        plain = slice_file(self.root, "app.py", 1, 3, include_hashes=False)
        self.assertEqual(plain["v"], 1)
        self.assertEqual(plain["total"], 3)
        self.assertTrue(plain["truncated"])
        self.assertNotIn("hash", plain["items"][0])
        plain_txt = format_slice_text(plain)
        self.assertIn("L1| def greet(name):", plain_txt)
        self.assertIn("L3|     return msg", plain_txt)

        hashed = slice_file(self.root, "app.py", 1, 5, include_hashes=True)
        self.assertFalse(hashed["truncated"])
        self.assertEqual(hashed["items"][0]["hash"], h1)
        hashed_txt = format_slice_text(hashed)
        self.assertIn(f"L1:{h1}| def greet(name):", hashed_txt)

    def test_atomic_patch_single_range_insert_and_delete(self) -> None:
        sl = slice_file(self.root, "app.py", 1, 5, include_hashes=True)
        h = {item["line"]: item["hash"] for item in sl["items"]}

        res = patch_file(
            self.root,
            "app.py",
            {
                "edits": [
                    {
                        "start_line": 2,
                        "end_line": 3,
                        "hashes": [h[2], h[3]],
                        "replacement": ["    greeting = f'hello {name}'", "    return greeting"],
                    },
                    {
                        "line": 5,
                        "hash": h[5],
                        "op": "replace",
                        "replacement": "VALUE = 42",
                    },
                ]
            },
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["applied"])
        self.assertEqual(res["edits_applied"], 2)

        updated = self.sample.read_text(encoding="utf-8")
        self.assertEqual(
            updated,
            "def greet(name):\n"
            "    greeting = f'hello {name}'\n"
            "    return greeting\n"
            "\n"
            "VALUE = 42\n",
        )

        # Insert after and delete on the updated file
        sl2 = slice_file(self.root, "app.py", 1, 5, include_hashes=True)
        h2 = {item["line"]: item["hash"] for item in sl2["items"]}
        res2 = patch_file(
            self.root,
            "app.py",
            [
                {"line": 4, "hash": h2[4], "op": "delete"},
                {"line": 5, "hash": h2[5], "op": "insert_after", "replacement": "EXTRA = True"},
            ],
        )
        self.assertTrue(res2["ok"])
        self.assertEqual(
            self.sample.read_text(encoding="utf-8"),
            "def greet(name):\n"
            "    greeting = f'hello {name}'\n"
            "    return greeting\n"
            "VALUE = 42\n"
            "EXTRA = True\n",
        )

    def test_stale_hash_refuses_with_exact_diff_and_zero_partial_writes(self) -> None:
        original = self.sample.read_text(encoding="utf-8")
        sl = slice_file(self.root, "app.py", 1, 5, include_hashes=True)
        h = {item["line"]: item["hash"] for item in sl["items"]}

        # Edit #1 has valid hash, edit #2 has stale hash -> ZERO writes permitted!
        bad_hash = "0000" if h[5] != "0000" else "ffff"
        res = patch_file(
            self.root,
            "app.py",
            {
                "edits": [
                    {"line": 1, "hash": h[1], "replacement": "def changed(name):"},
                    {"line": 5, "hash": bad_hash, "replacement": "VALUE = 99"},
                ]
            },
        )
        self.assertFalse(res["ok"])
        self.assertFalse(res["applied"])
        self.assertEqual(len(res["mismatches"]), 1)
        self.assertEqual(res["mismatches"][0]["line"], 5)
        self.assertEqual(res["mismatches"][0]["expected_hash"], bad_hash)
        self.assertEqual(res["mismatches"][0]["actual_hash"], h[5])
        self.assertIn(f"L5:{h[5]}| VALUE = 10", res["diff"])
        self.assertEqual(self.sample.read_text(encoding="utf-8"), original)

    def test_rejects_overlapping_or_missing_hashes(self) -> None:
        sl = slice_file(self.root, "app.py", 1, 5, include_hashes=True)
        h = {item["line"]: item["hash"] for item in sl["items"]}

        with self.assertRaises(ValueError):
            patch_file(
                self.root,
                "app.py",
                [
                    {"start_line": 1, "end_line": 3, "hashes": [h[1], h[2], h[3]], "replacement": "x"},
                    {"line": 2, "hash": h[2], "replacement": "y"},
                ],
            )

        with self.assertRaises(ValueError):
            patch_file(
                self.root,
                "app.py",
                [{"start_line": 1, "end_line": 3, "start_hash": h[1], "end_hash": h[3], "replacement": "x"}],
            )


if __name__ == "__main__":
    unittest.main()
