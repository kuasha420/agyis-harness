# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Harness Cross-Conversation & Cross-Project Baton Handoff (/crosstalk).
"""

from __future__ import annotations

from harness.crosstalk.autoheal import (
    ALLOWED_KINDS,
    DEFAULT_POLICY,
    LEDGER_FILENAME,
    POLICY_FILENAME,
    atomic_write_json,
    build_handoff_kwargs,
    default_handoff_runner,
    evaluate_gate,
    extract_preflight_summary,
    format_autoheal_report,
    is_eligible_item,
    load_ledger,
    load_policy,
    reconcile_resolved,
    resolve_ledger_path,
    resolve_policy_path,
    run_dispatch_cycle,
    save_policy,
    update_policy,
)
from harness.crosstalk.crosstalk_db import (
    find_conversation_transcripts,
    infer_surface_name,
    query_conversation_summaries,
    resolve_app_data_roots,
)
from harness.crosstalk.crosstalk import (
    CROSSTALK_LEDGER_SUBDIR,
    CROSSTALK_TAG_PREFIX,
    HARD_MAX_CROSSTALK_HOPS,
    MAX_CROSSTALK_HOPS,
    archive_conversation,
    call_conversation_service,
    call_ls_service,
    discover_conversations,
    get_conversation,
    handoff_conversation,
    inspect_conversation_steps,
    parse_crosstalk_envelope,
    read_inbound_baton,
    serialize_crosstalk_envelope,
    steer_conversation,
    validate_crosstalk_guards,
)

__all__ = [
    "ALLOWED_KINDS",
    "DEFAULT_POLICY",
    "LEDGER_FILENAME",
    "POLICY_FILENAME",
    "atomic_write_json",
    "build_handoff_kwargs",
    "default_handoff_runner",
    "evaluate_gate",
    "extract_preflight_summary",
    "format_autoheal_report",
    "is_eligible_item",
    "load_ledger",
    "load_policy",
    "reconcile_resolved",
    "resolve_ledger_path",
    "resolve_policy_path",
    "run_dispatch_cycle",
    "save_policy",
    "update_policy",
    "find_conversation_transcripts",
    "infer_surface_name",
    "query_conversation_summaries",
    "resolve_app_data_roots",
    "CROSSTALK_LEDGER_SUBDIR",
    "CROSSTALK_TAG_PREFIX",
    "HARD_MAX_CROSSTALK_HOPS",
    "MAX_CROSSTALK_HOPS",
    "archive_conversation",
    "call_conversation_service",
    "call_ls_service",
    "discover_conversations",
    "get_conversation",
    "handoff_conversation",
    "inspect_conversation_steps",
    "parse_crosstalk_envelope",
    "read_inbound_baton",
    "serialize_crosstalk_envelope",
    "steer_conversation",
    "validate_crosstalk_guards",
]
