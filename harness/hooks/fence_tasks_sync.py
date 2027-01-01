# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Compatibility shim for retired transcript regex scraper (ADR-022).

Non-scraper helpers moved to ``harness.hooks.fence_tasks``. This shim preserves
legacy import paths until full removal in v3.0.
"""

from __future__ import annotations

from harness.hooks.fence_tasks import (  # noqa: F401 - compatibility re-exports
    _EXIT_CODE_RE,
    _MAX_PROCESSED_TASK_IDS,
    _collect_transcript_commands,
    _extract_shell_mutation_targets,
    _find_shell_mutation_target,
    _parse_iso_timestamp,
    _parse_tc_args,
    _resolve_transcript_path,
    _unwrap_arg_str,
    check_background_task_detachment,
    check_command_verification,
    sync_transcript_test_evidence,
)

__all__ = [
    "_EXIT_CODE_RE",
    "_MAX_PROCESSED_TASK_IDS",
    "_collect_transcript_commands",
    "_extract_shell_mutation_targets",
    "_find_shell_mutation_target",
    "_parse_iso_timestamp",
    "_parse_tc_args",
    "_resolve_transcript_path",
    "_unwrap_arg_str",
    "check_background_task_detachment",
    "check_command_verification",
    "sync_transcript_test_evidence",
]
