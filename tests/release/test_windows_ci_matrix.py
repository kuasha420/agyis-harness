#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Contract tests for GitHub Actions Windows CI matrix parity."""

from __future__ import annotations

import importlib
import re
import unittest
from pathlib import Path

import pytest

from harness.delivery.constants import REPO_ROOT

pytestmark = pytest.mark.unit


def _try_yaml_load(text: str) -> dict[str, object] | None:
    """Parse YAML via PyYAML when installed; otherwise return None."""
    try:
        yaml_mod = importlib.import_module("yaml")
    except ImportError:
        return None
    loaded = yaml_mod.safe_load(text)
    if not isinstance(loaded, dict):
        raise AssertionError(f"Expected YAML mapping root, got {type(loaded).__name__}")
    return loaded


def _extract_job_block(workflow_text: str, job_name: str) -> str:
    """Extract a top-level job block indented by 2 spaces under ``jobs:``."""
    lines = workflow_text.splitlines()
    in_jobs = False
    start_idx: int | None = None
    for idx, line in enumerate(lines):
        if re.match(r"^jobs:\s*$", line):
            in_jobs = True
            continue
        if in_jobs and start_idx is None:
            if re.match(rf"^  {re.escape(job_name)}:\s*$", line):
                start_idx = idx
            elif line and not line.startswith(" ") and not line.startswith("#"):
                break
        elif start_idx is not None:
            if re.match(r"^  [A-Za-z0-9_-]+:\s*$", line):
                return "\n".join(lines[start_idx:idx])
            if line and not line.startswith(" ") and not line.startswith("#"):
                return "\n".join(lines[start_idx:idx])
    if start_idx is None:
        raise AssertionError(f"Job {job_name!r} not found under jobs:")
    return "\n".join(lines[start_idx:])


class TestWindowsCIMatrix(unittest.TestCase):
    """Ensure ci.yml and _verify.yml include windows-latest without dropping Unix runners."""

    ci_path: Path
    verify_path: Path
    ci_text: str
    verify_text: str

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.ci_path = REPO_ROOT / ".github" / "workflows" / "ci.yml"
        cls.verify_path = REPO_ROOT / ".github" / "workflows" / "_verify.yml"
        cls.ci_text = cls.ci_path.read_text(encoding="utf-8")
        cls.verify_text = cls.verify_path.read_text(encoding="utf-8")

    def _assert_basic_yaml_hygiene(self, path: Path, text: str) -> None:
        self.assertTrue(text.strip(), f"{path} is empty")
        for lineno, line in enumerate(text.splitlines(), start=1):
            leading = line[: len(line) - len(line.lstrip(" \t"))]
            self.assertNotIn("\t", leading, f"{path}:{lineno} uses tab indentation")
        for key in ("name", "on", "jobs"):
            self.assertRegex(
                text,
                rf"(?m)^{key}:",
                f"{path} missing top-level '{key}:' mapping",
            )
        parsed = _try_yaml_load(text)
        if parsed is not None:
            self.assertIn("jobs", parsed, f"{path} parsed YAML missing 'jobs'")

    def test_workflows_parse_and_ci_delegates_to_verify(self) -> None:
        self._assert_basic_yaml_hygiene(self.ci_path, self.ci_text)
        self._assert_basic_yaml_hygiene(self.verify_path, self.verify_text)
        self.assertIn("./.github/workflows/_verify.yml", self.ci_text)

    def test_unix_matrix_preserved(self) -> None:
        self.assertIn('default: \'["3.14"]\'', self.verify_text)
        unix_job = _extract_job_block(self.verify_text, "verify")
        self.assertIn("ubuntu-latest", unix_job)
        self.assertIn("macos-latest", unix_job)
        self.assertIn("astral-sh/setup-uv", unix_job)
        self.assertIn("harness.cli verify --ci-static --include-site", unix_job)
        self.assertIn('uv run --frozen pytest -n auto --dist loadfile -m "not cleanroom and not slow"', unix_job)

        wheel_job = _extract_job_block(self.verify_text, "wheel-smoke")
        self.assertIn("inputs.run_wheel_smoke", wheel_job)
        self.assertIn("runs-on: ubuntu-latest", wheel_job)
        self.assertIn("uv run --frozen pytest -n auto --dist loadfile -m cleanroom", wheel_job)

        arch_job = _extract_job_block(self.verify_text, "verify-archlinux")
        self.assertIn("archlinux:latest", arch_job)
        self.assertIn("pacman -Syu", arch_job)
        self.assertIn("actions/cache@v4", arch_job)
        self.assertIn("/home/ci/.cache/uv", arch_job)
        self.assertIn("runuser -u ci", arch_job)
        self.assertIn("uv sync --frozen --extra dev --python 3.14", arch_job)
        self.assertIn("harness.cli verify --ci-static --include-site", arch_job)
        self.assertIn('uv run --frozen pytest -n auto --dist loadfile -m "not cleanroom and not slow"', arch_job)

    def test_python_312_retired_from_workflows_but_kept_in_pyproject(self) -> None:
        release_text = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        pages_text = (REPO_ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
        pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")

        self.assertRegex(release_text, r'python-version:\s*"3\.14"')
        self.assertRegex(pages_text, r'python-version:\s*"3\.14"')

        self.assertIn('requires-python = ">=3.12"', pyproject_text)
        self.assertIn("pytest-xdist>=3.6.0", pyproject_text)

    def test_windows_job_has_required_setup_and_gates(self) -> None:
        win_job = _extract_job_block(self.verify_text, "verify-windows")
        self.assertIn("runs-on: windows-latest", win_job)
        self.assertIn("shell: pwsh", win_job)

        symlinks_pos = win_job.find("git config --global core.symlinks true")
        autocrlf_pos = win_job.find("git config --global core.autocrlf input")
        checkout_pos = win_job.find("uses: actions/checkout")
        self.assertGreaterEqual(symlinks_pos, 0, "Missing core.symlinks true")
        self.assertGreaterEqual(autocrlf_pos, 0, "Missing core.autocrlf input")
        self.assertGreater(checkout_pos, symlinks_pos, "core.symlinks must run before checkout")
        self.assertGreater(checkout_pos, autocrlf_pos, "core.autocrlf must run before checkout")

        self.assertIn("astral-sh/setup-uv", win_job)
        self.assertRegex(win_job, r'python-version:\s*"3\.14"')
        self.assertIn("uv sync --frozen --extra dev --python 3.14", win_job)
        self.assertIn("actions/setup-node", win_job)
        self.assertIn('uv run --frozen pytest -n auto --dist loadfile -m "not cleanroom and not slow"', win_job)
        self.assertIn("agyis audit aff --tests", win_job)
        self.assertIn("agyis install --global --copy --all-surfaces", win_job)
        self.assertIn("Test-Path -LiteralPath $rootPath", win_job)
        self.assertIn("Test-Path -LiteralPath $sitePath", win_job)
        self.assertIn("Test-Path -LiteralPath $probePath", win_job)
        self.assertIn("harness/fleet/assets/win_node_probe.ps1", win_job)
        self.assertIn('Write-Error "install.ps1 missing"', win_job)
        self.assertIn("Parser]::ParseFile", win_job)
        self.assertIn("Get-FileHash", win_job)
        self.assertNotIn("skipping AST check", win_job)
        self.assertIn("agyis.cmd", win_job)
        self.assertIn("--version", win_job)
        self.assertIn("Remove-Item Env:PYTHONUTF8, Env:PYTHONIOENCODING", win_job)
        self.assertIn("& $agyisCmd doctor", win_job)
        self.assertIn("hooks.json", win_job)
        self.assertIn("PYTHONPATH=", win_job)


if __name__ == "__main__":
    unittest.main()
