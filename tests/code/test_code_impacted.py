# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic tests for `test_map`, `query_impacted`, and `agyis test --diff` index integration.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from harness.cli import main as cli_main
from harness.code.index import default_db_path, is_code_test_file, open_code_index, refresh_index
from harness.code.queries import query_impacted


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


class TestCodeImpactedAndTestDiff(unittest.TestCase):
    """Validates transitive impact mapping, multi-language test_map, and `agyis test --diff` integration."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_is_code_test_file_respects_source_roots(self) -> None:
        self.assertFalse(is_code_test_file("harness/commands/test_runners.py"))
        self.assertFalse(is_code_test_file("harness/test_smells/test_smells.py"))
        self.assertTrue(is_code_test_file("tests/code/test_code_index.py"))
        self.assertTrue(is_code_test_file("test_root_script.py"))
        self.assertTrue(is_code_test_file("src/utils/math.test.ts"))
        self.assertTrue(is_code_test_file("src/utils/math.spec.tsx"))
        self.assertTrue(is_code_test_file("pkg/store/store_test.go"))
        self.assertTrue(is_code_test_file("tests/integration.rs"))

    def test_test_map_and_transitive_impacted_across_languages(self) -> None:
        (self.root / "pkg").mkdir()
        (self.root / "tests").mkdir()
        (self.root / "web").mkdir()

        (self.root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
        (self.root / "pkg" / "core.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        (self.root / "pkg" / "service.py").write_text(
            "from pkg.core import add\n\ndef double_add(a, b):\n    return add(a, b) * 2\n",
            encoding="utf-8",
        )
        (self.root / "pkg" / "solo.py").write_text("def solo():\n    return 1\n", encoding="utf-8")
        (self.root / "tests" / "test_service.py").write_text(
            "import unittest\nfrom pkg.service import double_add\n\n"
            "class S(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(double_add(1, 2), 6)\n",
            encoding="utf-8",
        )
        (self.root / "tests" / "test_solo.py").write_text(
            "import unittest\n\nclass T(unittest.TestCase):\n    def test_stub(self):\n        self.assertEqual(1, 1)\n",
            encoding="utf-8",
        )
        (self.root / "web" / "fmt.ts").write_text("export function fmt(s: string) { return s.trim(); }\n", encoding="utf-8")
        (self.root / "web" / "fmt.test.ts").write_text(
            'import { fmt } from "./fmt";\nexport function runTest() { return fmt("x"); }\n',
            encoding="utf-8",
        )

        refresh_index(self.root)
        conn = open_code_index(self.root)
        try:
            edges = {
                (str(r[0]), str(r[1])): str(r[2])
                for r in conn.execute("SELECT source_path, test_path, relation FROM test_map").fetchall()
            }
        finally:
            conn.close()

        self.assertIn(("pkg/service.py", "tests/test_service.py"), edges)
        self.assertEqual(edges[("pkg/solo.py", "tests/test_solo.py")], "filename")
        self.assertIn(("web/fmt.ts", "web/fmt.test.ts"), edges)

        # Transitive Python impact: pkg/core.py -> pkg/service.py -> tests/test_service.py
        imp = query_impacted(self.root, files=["pkg/core.py"])
        self.assertEqual(imp["v"], 1)
        self.assertEqual(imp["affected_sources"], ["pkg/core.py", "pkg/service.py"])
        self.assertEqual(imp["affected_tests"], ["tests/test_service.py"])

        # Filename-convention impact: pkg/solo.py -> tests/test_solo.py
        imp_solo = query_impacted(self.root, files=["pkg/solo.py"])
        self.assertEqual(imp_solo["affected_tests"], ["tests/test_solo.py"])

        # TS impact: web/fmt.ts -> web/fmt.test.ts
        imp_ts = query_impacted(self.root, files=["web/fmt.ts"])
        self.assertEqual(imp_ts["affected_tests"], ["web/fmt.test.ts"])

    def test_agyis_test_diff_uses_code_index_and_falls_back_cleanly(self) -> None:
        (self.root / "pkg").mkdir()
        (self.root / "tests").mkdir()
        (self.root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
        (self.root / "pkg" / "leaf.py").write_text("def val():\n    return 1\n", encoding="utf-8")
        (self.root / "pkg" / "mid.py").write_text(
            "from pkg.leaf import val\n\ndef compute():\n    return val() + 1\n",
            encoding="utf-8",
        )
        (self.root / "tests" / "test_mid.py").write_text(
            "import unittest\nfrom pkg.mid import compute\n\n"
            "class M(unittest.TestCase):\n    def test_compute(self):\n        self.assertEqual(compute(), 2)\n",
            encoding="utf-8",
        )

        _git(self.root, "init", "-b", "main")
        _git(self.root, "config", "user.name", "Test")
        _git(self.root, "config", "user.email", "test@example.com")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-m", "init")

        # Modify pkg/leaf.py (only transitively tested by tests/test_mid.py!)
        (self.root / "pkg" / "leaf.py").write_text("def val():\n    return 2\n", encoding="utf-8")

        orig_cwd = os.getcwd()
        os.chdir(self.root)
        try:
            # 1. Without code_index.db and without --use-index: preserves legacy discovery & creates NO DB
            with patch("sys.stdout", new_callable=io.StringIO) as out_legacy, \
                 patch("harness.commands.test._record_verification_all"):
                rc_legacy = cli_main(["test", "--diff", "--dry-run", "--json"], prog="agyis")
            self.assertEqual(rc_legacy, 0)
            self.assertFalse(default_db_path(self.root).exists())
            legacy_payload = json.loads(out_legacy.getvalue())
            self.assertTrue(legacy_payload["passed"])

            # 2. With --use-index: lazily builds index and resolves transitive tests/test_mid.py
            with patch("sys.stdout", new_callable=io.StringIO) as out_idx, \
                 patch("harness.commands.test._record_verification_all"):
                rc_idx = cli_main(["test", "--diff", "--use-index", "--dry-run", "--json"], prog="agyis")
            self.assertEqual(rc_idx, 0)
            self.assertTrue(default_db_path(self.root).is_file())
            idx_payload = json.loads(out_idx.getvalue())
            self.assertIn("tests/test_mid.py", idx_payload["command"])

            # 3. With existing .agyis/code_index.db (no explicit --use-index flag): auto-uses index
            with patch("sys.stdout", new_callable=io.StringIO) as out_auto, \
                 patch("harness.commands.test._record_verification_all"):
                rc_auto = cli_main(["test", "--diff", "--dry-run", "--json"], prog="agyis")
            self.assertEqual(rc_auto, 0)
            auto_payload = json.loads(out_auto.getvalue())
            self.assertIn("tests/test_mid.py", auto_payload["command"])

            # 4. Corrupt DB falls back 100% cleanly to existing discovery_py_imports
            default_db_path(self.root).write_bytes(b"corrupt sqlite header bytes")
            with patch("sys.stdout", new_callable=io.StringIO) as out_fb, \
                 patch("harness.commands.test._record_verification_all"):
                rc_fb = cli_main(["test", "--diff", "--dry-run", "--json"], prog="agyis")
            self.assertEqual(rc_fb, 0)
            fb_payload = json.loads(out_fb.getvalue())
            self.assertTrue(fb_payload["passed"])
            self.assertTrue(bool(fb_payload["command"]))

            # 5. Commit change and verify git_ref="HEAD~1" impact resolution
            default_db_path(self.root).unlink()
            _git(self.root, "add", "pkg/leaf.py")
            _git(self.root, "commit", "-m", "update leaf")
            imp_ref = query_impacted(self.root, git_ref="HEAD~1")
            self.assertEqual(imp_ref["changed_files"], ["pkg/leaf.py"])
            self.assertEqual(imp_ref["affected_tests"], ["tests/test_mid.py"])
        finally:
            os.chdir(orig_cwd)


if __name__ == "__main__":
    unittest.main()
