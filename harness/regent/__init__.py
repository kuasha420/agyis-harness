# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Conversation-Level Regent Governor package (ADR-037)."""

from __future__ import annotations

from harness.regent.briefing import build_mission_briefing
from harness.regent.custom_probes import evaluate_custom_probes
from harness.regent.escalation import build_strategist_prompt, should_escalate_to_strategist
from harness.regent.launcher import attach_hot_btw, launch_cold_sovereign
from harness.regent.probe import format_compact_probe, run_regent_probe
from harness.regent.roi import (
    aggregate_regent_roi,
    execute_cmd_audit_regent,
    format_regent_roi_table,
)
from harness.regent.signals import (
    RegentSignal,
    evaluate_regent_signals,
    resolve_effective_autonomy,
)
from harness.regent.state import (
    DEFAULT_QUOTA_CACHE_TTL_S,
    MAX_LEDGER_ENTRIES,
    MAX_WATCH_LIST,
    REGENT_STATE_SUBDIR,
    append_ledger_entry,
    list_regent_watches,
    load_quota_cache,
    load_regent_ledger,
    load_regent_state,
    resolve_regent_state_dir,
    save_quota_cache,
    save_regent_ledger,
    save_regent_state,
    update_ledger_metrics,
)
from harness.regent.steer import (
    dispatch_regent_steer,
    evaluate_steer_gates,
    format_regent_v1_envelope,
    set_regent_control,
)
from harness.regent.succession import (
    REGENT_HANDOFF_PREFIX,
    execute_regent_succession,
    follow_target_lineage,
    prepare_regent_succession,
)

__all__ = [
    "DEFAULT_QUOTA_CACHE_TTL_S",
    "MAX_LEDGER_ENTRIES",
    "MAX_WATCH_LIST",
    "REGENT_HANDOFF_PREFIX",
    "REGENT_STATE_SUBDIR",
    "RegentSignal",
    "aggregate_regent_roi",
    "append_ledger_entry",
    "attach_hot_btw",
    "build_mission_briefing",
    "build_strategist_prompt",
    "dispatch_regent_steer",
    "evaluate_custom_probes",
    "evaluate_regent_signals",
    "evaluate_steer_gates",
    "execute_cmd_audit_regent",
    "execute_regent_succession",
    "follow_target_lineage",
    "format_compact_probe",
    "format_regent_roi_table",
    "format_regent_v1_envelope",
    "launch_cold_sovereign",
    "list_regent_watches",
    "load_quota_cache",
    "load_regent_ledger",
    "load_regent_state",
    "prepare_regent_succession",
    "resolve_effective_autonomy",
    "resolve_regent_state_dir",
    "run_regent_probe",
    "save_quota_cache",
    "save_regent_ledger",
    "save_regent_state",
    "set_regent_control",
    "should_escalate_to_strategist",
    "update_ledger_metrics",
]
