# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Contract test ensuring harness/skills/**/*.md only reference real `agyis audit` stages."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import unittest

from harness.cli_parsers_core import _register_audit_parser

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS_ROOT = REPO_ROOT / "harness" / "skills"
AUDIT_CMD_RE = re.compile(r"\bagyis\s+audit\s+([a-z][a-z0-9-]*)")


def _registered_audit_stages() -> set[str]:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command")
    _register_audit_parser(subparsers)
    p_audit = subparsers.choices["audit"]
    for action in p_audit._actions:
        if action.dest == "stage" and action.choices:
            return set(action.choices)
    raise AssertionError("Could not discover 'stage' choices from _register_audit_parser()")


class TestSkillAuditCliContract(unittest.TestCase):
    def test_all_skills_reference_only_registered_audit_stages(self) -> None:
        valid_stages = _registered_audit_stages()
        self.assertGreaterEqual(len(valid_stages), 10)

        offenders: list[str] = []
        skill_md_files = sorted(SKILLS_ROOT.rglob("*.md"))
        self.assertGreater(len(skill_md_files), 0)

        for md_path in skill_md_files:
            rel = md_path.relative_to(REPO_ROOT).as_posix()
            for lineno, line in enumerate(md_path.read_text(encoding="utf-8").splitlines(), start=1):
                for match in AUDIT_CMD_RE.finditer(line):
                    stage = match.group(1)
                    if stage not in valid_stages:
                        offenders.append(f"{rel}:{lineno}: phantom stage 'agyis audit {stage}'")

        self.assertEqual(
            offenders,
            [],
            "Found unregistered `agyis audit <stage>` references in harness/skills/:\n"
            + "\n".join(offenders)
            + f"\nValid stages: {sorted(valid_stages)}",
        )


if __name__ == "__main__":
    unittest.main()
