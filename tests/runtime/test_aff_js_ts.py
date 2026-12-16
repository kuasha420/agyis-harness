# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic tests for JS/TS source discovery and GOD_COMPONENT detection in AFF."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest

from harness.runtime.aff import audit_architectural_fitness


class TestAffJsTsDiscovery(unittest.TestCase):
    """Verify JS/TS source discovery, declaration/build exclusions, and >800L GOD_COMPONENT checks."""

    def test_nextjs_ts_discovery_and_god_component(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            old_state = os.environ.get("AGYIS_HARNESS_STATE_DIR")
            os.environ["AGYIS_HARNESS_STATE_DIR"] = str(Path(td) / ".state")
            try:
                repo = Path(td) / "nextjs-app"
                (repo / "src" / "app").mkdir(parents=True)
                (repo / "src" / "lib").mkdir(parents=True)
                (repo / "src" / "types").mkdir(parents=True)
                (repo / ".next" / "server").mkdir(parents=True)

                (repo / "src" / "app" / "page.tsx").write_text(
                    "export default function Page() { return <main>ok</main>; }\n",
                    encoding="utf-8",
                )
                (repo / "src" / "lib" / "util.ts").write_text(
                    "export const add = (a: number, b: number) => a + b;\n",
                    encoding="utf-8",
                )
                (repo / "src" / "types" / "global.d.ts").write_text(
                    "declare global { interface Window { __x?: number; } }\nexport {};\n",
                    encoding="utf-8",
                )
                (repo / ".next" / "server" / "chunk.js").write_text(
                    "console.log('ignored');\n",
                    encoding="utf-8",
                )

                report = audit_architectural_fitness(workspace_root=repo, strict_no_baseline=True)
                self.assertEqual(report.scanned_assets_count, 2)
                self.assertEqual(report.status, "PASS")

                # Exceeding 800 lines in a .ts module triggers GOD_COMPONENT
                (repo / "src" / "lib" / "util.ts").write_text(
                    "\n".join(f"export const v{i} = {i};" for i in range(805)) + "\n",
                    encoding="utf-8",
                )
                god_report = audit_architectural_fitness(workspace_root=repo, strict_no_baseline=True)
                self.assertEqual(god_report.scanned_assets_count, 2)
                self.assertEqual(god_report.status, "FAIL")
                self.assertTrue(
                    any(
                        d.smell_type == "GOD_COMPONENT" and d.file == "src/lib/util.ts"
                        for d in god_report.smell_defects
                    )
                )
            finally:
                if old_state is None:
                    os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
                else:
                    os.environ["AGYIS_HARNESS_STATE_DIR"] = old_state


if __name__ == "__main__":
    unittest.main()
