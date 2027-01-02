# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit tests for tests._ci_timing."""

from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import patch

from tests._ci_timing import ci_budget, is_ci, is_xdist_worker

import pytest

pytestmark = pytest.mark.unit


class TestCiTiming(unittest.TestCase):
    """Verify strict local Linux budgets and deterministic CI/OS/xdist scaling."""

    def test_is_ci_detects_env_vars(self) -> None:
        with patch.dict(os.environ, {"CI": "", "GITHUB_ACTIONS": ""}, clear=False):
            self.assertFalse(is_ci())
        with patch.dict(os.environ, {"CI": "0", "GITHUB_ACTIONS": "false"}, clear=False):
            self.assertFalse(is_ci())
        with patch.dict(os.environ, {"CI": "true", "GITHUB_ACTIONS": ""}, clear=False):
            self.assertTrue(is_ci())
        with patch.dict(os.environ, {"CI": "", "GITHUB_ACTIONS": "true"}, clear=False):
            self.assertTrue(is_ci())

    def test_is_xdist_worker_detects_env_var(self) -> None:
        with patch.dict(os.environ, {"PYTEST_XDIST_WORKER": ""}, clear=False):
            self.assertFalse(is_xdist_worker())
        with patch.dict(os.environ, {"PYTEST_XDIST_WORKER": "gw3"}, clear=False):
            self.assertTrue(is_xdist_worker())

    def test_local_linux_serial_is_strict_and_ignores_floor(self) -> None:
        with (
            patch.dict(os.environ, {"CI": "", "GITHUB_ACTIONS": "", "PYTEST_XDIST_WORKER": ""}, clear=False),
            patch.object(sys, "platform", "linux"),
            patch.object(os, "name", "posix"),
        ):
            self.assertEqual(ci_budget(0.25), 0.25)
            self.assertEqual(ci_budget(200.0, floor=500.0), 200.0)
            self.assertIsInstance(ci_budget(50), float)

    def test_ci_macos_windows_and_xdist_scaling(self) -> None:
        with (
            patch.dict(os.environ, {"CI": "true", "GITHUB_ACTIONS": "", "PYTEST_XDIST_WORKER": ""}, clear=False),
            patch.object(sys, "platform", "linux"),
            patch.object(os, "name", "posix"),
        ):
            self.assertAlmostEqual(ci_budget(0.20), 0.80)
            self.assertAlmostEqual(ci_budget(0.20, floor=1.5), 1.5)

        with (
            patch.dict(os.environ, {"CI": "", "GITHUB_ACTIONS": "", "PYTEST_XDIST_WORKER": ""}, clear=False),
            patch.object(sys, "platform", "darwin"),
            patch.object(os, "name", "posix"),
        ):
            self.assertAlmostEqual(ci_budget(0.20), 0.60)

        with (
            patch.dict(os.environ, {"CI": "", "GITHUB_ACTIONS": "", "PYTEST_XDIST_WORKER": ""}, clear=False),
            patch.object(sys, "platform", "win32"),
            patch.object(os, "name", "nt"),
        ):
            self.assertAlmostEqual(ci_budget(0.20), 1.60)

        with (
            patch.dict(os.environ, {"CI": "true", "GITHUB_ACTIONS": "", "PYTEST_XDIST_WORKER": "gw0"}, clear=False),
            patch.object(sys, "platform", "darwin"),
            patch.object(os, "name", "posix"),
        ):
            self.assertAlmostEqual(ci_budget(0.20), 1.60)

        with (
            patch.dict(os.environ, {"CI": "true", "GITHUB_ACTIONS": "", "PYTEST_XDIST_WORKER": "gw1"}, clear=False),
            patch.object(sys, "platform", "win32"),
            patch.object(os, "name", "nt"),
        ):
            self.assertAlmostEqual(ci_budget(0.20), 3.20)

        with (
            patch.dict(os.environ, {"CI": "", "GITHUB_ACTIONS": "", "PYTEST_XDIST_WORKER": "gw2"}, clear=False),
            patch.object(sys, "platform", "linux"),
            patch.object(os, "name", "posix"),
        ):
            self.assertAlmostEqual(ci_budget(0.20), 0.40)


if __name__ == "__main__":
    unittest.main()
