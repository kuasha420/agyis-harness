# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared fast probe mocks for hermetic doctor integration tests."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from typing import Any, Iterator
from unittest.mock import MagicMock, patch


@contextmanager
def fast_doctor_probes(
    *,
    skip_rea: bool = False,
    skip_forensic: bool = False,
    rea_state: dict[str, Any] | None = None,
    forensic_state: dict[str, Any] | None = None,
) -> Iterator[None]:
    """Patch slow external probes in harness.runtime.doctor for <0.05s tests."""
    mock_tool = {
        "name": "mock",
        "binary": "mock",
        "status": "OK",
        "path": "/usr/bin/mock",
        "version": "99.0.0",
        "min_version": "1.0.0",
        "is_shim": False,
        "shim_details": None,
        "is_collision": False,
        "collision_details": None,
        "spec": {},
    }
    mock_cli = {
        "status": "OK",
        "path": "/usr/bin/agyis",
        "collision": False,
    }
    patches = {
        "check_tool": MagicMock(return_value=mock_tool),
        "check_cli_binary": MagicMock(return_value=mock_cli),
        "check_telemetry_daemon": MagicMock(return_value={"status": "OK"}),
        "check_database_port_conflicts": MagicMock(return_value={"status": "PASS"}),
        "check_hooks_health": MagicMock(return_value={"status": "OK", "checked_hooks": []}),
    }
    if not skip_rea:
        patches["check_rea_tooling"] = MagicMock(
            return_value=rea_state if rea_state is not None else {"status": "ok", "fast_path": False}
        )
    if not skip_forensic:
        patches["audit_forensic_toolchain"] = MagicMock(
            return_value=forensic_state
            if forensic_state is not None
            else {
                "profile": "static-cleanroom",
                "tools": [{"name": "ghidra", "category": "core", "status": "PASS"}],
                "missing_packages": [],
                "summary": {"pass": 1, "warn": 0, "info": 0},
            }
        )
    with ExitStack() as stack:
        stack.enter_context(patch.multiple("harness.runtime.doctor", **patches))
        yield
