# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared test fixtures: strict node check, fast doctor probes, and cross-OS fs helpers."""

from __future__ import annotations

import shutil
from typing import Any
from unittest.mock import MagicMock, patch

from tests.helpers.fs import cleanup_sqlite_tmpdir, symlink_or_skip


def require_node() -> str:
    """Return the path to `node` or hard-fail with AssertionError (never skip).

    Locked Decision A1: JS/DOM contract tests MUST hard-fail both locally and in
    CI when Node.js is absent rather than silently skipping.
    """
    node_bin = shutil.which("node")
    if not node_bin:
        raise AssertionError(
            "Node.js binary ('node') is required for this test suite but was not found on PATH. "
            "Install Node.js >= 18 and ensure 'node' is available on PATH (never skipTest)."
        )
    return node_bin


def fast_doctor_probes(**overrides: Any):
    """Patch slow live probes in `harness.runtime.doctor` for hermetic unit tests.

    Matches the SSOT probe set in `tests/runtime/test_doctor.py:60-91` and works
    both as a context manager (`with fast_doctor_probes():`) and as a decorator
    (`@fast_doctor_probes()`).
    """
    defaults: dict[str, Any] = {
        "_probe_antigravity_surface_versions": lambda *_a, **_kw: {
            "desktop_version": None,
            "cli_version": None,
            "ide_version": None,
        },
        "check_architectural_fitness": MagicMock(return_value={"status": "OK", "score": 100.0}),
        "check_database_port_conflicts": MagicMock(return_value={"status": "PASS"}),
        "check_duplicate_agents": MagicMock(return_value={"status": "OK"}),
        "check_duplicate_skills": MagicMock(return_value={"status": "OK"}),
        "check_feature_flags": MagicMock(
            return_value={
                "status": "OK",
                "channel": "stable",
                "enabled_count": 0,
                "total_flags": 5,
                "unknown_flags": [],
                "invalid_values": [],
                "details": "channel=stable | 0/5 enabled",
                "remediation": None,
            }
        ),
        "check_hooks_health": MagicMock(return_value={"status": "OK"}),
        "check_node_script_hygiene": MagicMock(return_value={"status": "OK"}),
        "check_package_engines": MagicMock(
            return_value={"status": "SKIPPED", "checks": [], "issues": [], "fix_hints": []}
        ),
        "check_rea_tooling": MagicMock(return_value={"status": "optional_missing", "fast_path": True}),
        "check_telemetry_daemon": MagicMock(return_value={"status": "OK", "message": "ok"}),
        "check_telemetry_db_split_brain": MagicMock(
            return_value={"status": "OK", "divergent_dbs": [], "details": "ok"}
        ),
        "check_telemetry_hub_capabilities": MagicMock(
            return_value={"status": "SKIPPED", "details": "hermetic"}
        ),
    }
    defaults.update(overrides)
    return patch.multiple("harness.runtime.doctor", **defaults)


__all__ = [
    "cleanup_sqlite_tmpdir",
    "fast_doctor_probes",
    "require_node",
    "symlink_or_skip",
]
