# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""CLI subparser registration for `agyis regent` (ADR-037, subcommand #35)."""

from __future__ import annotations

import argparse
from pathlib import Path


def _add_common_io_args(parser: argparse.ArgumentParser, *, include_workspace: bool = False, include_brain: bool = False) -> None:
    if include_workspace:
        parser.add_argument("--workspace", "-w", type=Path, default=None, help="Workspace root override")
    if include_brain:
        parser.add_argument("--brain-dir", type=Path, default=None, help="Antigravity brain directory override")
    parser.add_argument("--state-dir", type=Path, default=None, help="Harness state directory override")
    parser.add_argument("--force", action="store_true", help="Bypass non-safety gates (e.g. disabled feature flag)")
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Output structured JSON")


def _register_control_subparser(regent_sub: argparse._SubParsersAction, action: str, help_text: str) -> None:
    p = regent_sub.add_parser(action, help=help_text)
    p.add_argument("target_cid", help="Target conversation ID")
    p.add_argument("--note", type=str, default="", help="Optional operator note recorded in state")
    _add_common_io_args(p)


def register_regent_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'agyis regent' subcommand (#35) and its actions."""
    p_regent = subparsers.add_parser(
        "regent",
        help="Conversation-Level Regent Governor: probe, attach, watch, steer, status, control",
        description="Conversation-Level Regent Governor (ADR-037)",
    )
    p_regent.add_argument("--json", action="store_true", help="Output structured JSON")
    regent_sub = p_regent.add_subparsers(
        dest="regent_action",
        title="actions",
        description="Regent Governor commands",
    )

    p_probe = regent_sub.add_parser("probe", help="Run a <1.5s $0 read-only Regent telemetry probe")
    p_probe.add_argument("target_cid", nargs="?", default=None, help="Target conversation ID (auto-resolved from lineage if omitted)")
    p_probe.add_argument("--compact", action="store_true", help="Render compact <=3500-char probe summary")
    p_probe.add_argument("--no-advance", action="store_true", help="Do not advance persisted board cursor")
    _add_common_io_args(p_probe, include_workspace=True, include_brain=True)

    p_attach = regent_sub.add_parser("attach", help="Mode A: Attach a Hot /btw Regent side-thread")
    p_attach.add_argument("target_cid", nargs="?", default=None, help="Target conversation ID (auto-resolved from parent lineage if omitted)")
    att_mode = p_attach.add_mutually_exclusive_group()
    att_mode.add_argument("--arm", action="store_true", help="Set autonomy override to armed")
    att_mode.add_argument("--advisory", action="store_true", help="Set autonomy override to advisory (default)")
    _add_common_io_args(p_attach, include_workspace=True, include_brain=True)

    p_watch = regent_sub.add_parser("watch", help="Mode B: Preview or launch a Cold Sovereign Regent")
    p_watch.add_argument("target_cid", help="Target conversation ID")
    p_watch.add_argument("--model", type=str, default="Gemini Helium (Medium)", help="Watchman model alias or ID")
    w_mode = p_watch.add_mutually_exclusive_group()
    w_mode.add_argument("--arm", action="store_true", help="Set autonomy override to armed")
    w_mode.add_argument("--advisory", action="store_true", help="Set autonomy override to advisory (default)")
    w_send = p_watch.add_mutually_exclusive_group()
    w_send.add_argument("--dry-run", action="store_true", help="Preview CreateConversation payload (default)")
    w_send.add_argument("--send", action="store_true", help="Dispatch ConversationService/CreateConversation")
    _add_common_io_args(p_watch, include_workspace=True, include_brain=True)

    p_steer = regent_sub.add_parser("steer", help="Send a D6-guarded [REGENT-V1] steering envelope")
    p_steer.add_argument("target_cid", help="Target conversation ID")
    p_steer.add_argument("--kind", required=True, choices=["MACRO", "RUNWAY", "OPS", "CONVERGE"], help="Steer kind")
    p_steer.add_argument("--severity", required=True, choices=["MED", "HIGH", "CRITICAL"], help="Steer severity")
    p_steer.add_argument("--message", required=True, help="Concise steering directive")
    p_steer.add_argument("--tier", choices=["coordinator", "direct_worker", "fleet_board"], default="coordinator", help="Steering tier (default: coordinator)")
    p_steer.add_argument("--worker-cid", type=str, default=None, help="Target worker CID for direct_worker escalation")
    p_steer.add_argument("--fleet-id", type=str, default=None, help="Fleet board ID for fleet_board escalation")
    s_send = p_steer.add_mutually_exclusive_group()
    s_send.add_argument("--dry-run", action="store_true", help="Preview steer without sending (default)")
    s_send.add_argument("--send", action="store_true", help="Dispatch live steer")
    _add_common_io_args(p_steer, include_workspace=True)

    p_status = regent_sub.add_parser("status", help="Show active Regent watches and Hot-vs-Cold A/B ROI table")
    p_status.add_argument("target_cid", nargs="?", default=None, help="Optional single target conversation ID")
    p_status.add_argument("--all", action="store_true", help="Include retired watches")
    _add_common_io_args(p_status)

    _register_control_subparser(regent_sub, "arm", "Arm autonomous D6-guarded [REGENT-V1] steering")
    _register_control_subparser(regent_sub, "disarm", "Disarm Regent steering (hard read-only)")
    _register_control_subparser(regent_sub, "pause", "Temporarily pause Regent steering")
    _register_control_subparser(regent_sub, "resume", "Resume paused Regent steering")

    p_retire = regent_sub.add_parser("retire", help="Mark a Regent watch retired and optionally write regent_summary.md")
    p_retire.add_argument("target_cid", help="Target conversation ID")
    p_retire.add_argument("--write-summary", type=Path, default=None, help="Write concise markdown summary to PATH")
    _add_common_io_args(p_retire)

    p_succeed = regent_sub.add_parser("succeed", help="Prepare or execute 70%% Regent self-succession handoff")
    p_succeed.add_argument("target_cid", help="Target conversation ID")
    sc_send = p_succeed.add_mutually_exclusive_group()
    sc_send.add_argument("--dry-run", action="store_true", help="Preview [REGENT-HANDOFF-V1] baton (default)")
    sc_send.add_argument("--send", action="store_true", help="Dispatch live succession handoff")
    _add_common_io_args(p_succeed, include_workspace=True, include_brain=True)

    p_follow = regent_sub.add_parser("follow", help="Detect or follow target coordinator lineage handoff")
    p_follow.add_argument("target_cid", help="Target conversation ID")
    p_follow.add_argument("--apply", action="store_true", help="Transfer watch state & ledger to successor CID")
    _add_common_io_args(p_follow, include_workspace=True)

    p_escalate = regent_sub.add_parser("escalate", help="Evaluate Hybrid Neon Strategist escalation and build prompt")
    p_escalate.add_argument("target_cid", help="Target conversation ID")
    _add_common_io_args(p_escalate, include_workspace=True, include_brain=True)


__all__ = ["register_regent_parser"]
