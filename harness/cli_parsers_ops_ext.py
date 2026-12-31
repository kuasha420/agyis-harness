# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Extended operational CLI subparser registrations (checkpoint, cockpit, clean)."""

from __future__ import annotations

import argparse
from pathlib import Path


def _register_checkpoint_generate(cp_subparsers: argparse._SubParsersAction) -> None:
    """Register the 'checkpoint generate' subcommand."""
    p_cp_gen = cp_subparsers.add_parser(
        "generate",
        aliases=["create"],
        help="Generate compaction checkpoint artifact",
        description="Capture runtime ground truth into compaction checkpoint artifact",
    )
    p_cp_gen.add_argument(
        "--plan",
        type=Path,
        default=argparse.SUPPRESS,
        help="Path to implementation plan markdown file",
    )
    p_cp_gen.add_argument(
        "--out",
        type=Path,
        default=argparse.SUPPRESS,
        help="Custom output markdown file path",
    )
    p_cp_gen.add_argument(
        "--workspace", "-w",
        type=Path,
        default=argparse.SUPPRESS,
        help="Path to workspace directory (default: current directory)",
    )
    p_cp_gen.add_argument(
        "--role",
        type=str,
        default=argparse.SUPPRESS,
        help="Orchestrator role identifier",
    )
    p_cp_gen.add_argument(
        "--trigger-tokens",
        type=int,
        default=argparse.SUPPRESS,
        help="Context tokens trigger threshold (default: auto-scaled at 90%% of active model context window)",
    )
    p_cp_gen.add_argument(
        "--brain-dir",
        type=Path,
        default=argparse.SUPPRESS,
        help="Path to conversation brain directory (default: from env or ~/.gemini/antigravity/brain/<conv_id>)",
    )
    p_cp_gen.add_argument(
        "--cid", "--session-id",
        dest="session_id",
        type=str,
        default=argparse.SUPPRESS,
        help="Target conversation/session ID",
    )
    p_cp_gen.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Output result in JSON format",
    )


def _register_checkpoint_prep(cp_subparsers: argparse._SubParsersAction) -> None:
    """Register the 'checkpoint prep' subcommand."""
    p_cp_prep = cp_subparsers.add_parser(
        "prep",
        help="Prepare checkpoint artifact and atomic wake-up envelope before /compact",
        description="Capture checkpoint state, note, and live subagents into .wakeup_<cid>.json with zero /pause",
    )
    p_cp_prep.add_argument(
        "--note",
        type=str,
        default=argparse.SUPPRESS,
        help="Operator wake-up note to preserve across compaction",
    )
    p_cp_prep.add_argument(
        "--cid", "--session-id",
        dest="session_id",
        type=str,
        default=argparse.SUPPRESS,
        help="Target conversation/session ID",
    )
    p_cp_prep.add_argument(
        "--plan",
        type=Path,
        default=argparse.SUPPRESS,
        help="Path to implementation plan markdown file",
    )
    p_cp_prep.add_argument(
        "--out",
        type=Path,
        default=argparse.SUPPRESS,
        help="Custom output markdown file path",
    )
    p_cp_prep.add_argument(
        "--workspace", "-w",
        type=Path,
        default=argparse.SUPPRESS,
        help="Path to workspace directory (default: current directory)",
    )
    p_cp_prep.add_argument(
        "--role",
        type=str,
        default=argparse.SUPPRESS,
        help="Orchestrator role identifier",
    )
    p_cp_prep.add_argument(
        "--trigger-tokens",
        type=int,
        default=argparse.SUPPRESS,
        help="Context tokens trigger threshold (default: auto-scaled at 90%% of active model context window)",
    )
    p_cp_prep.add_argument(
        "--brain-dir",
        type=Path,
        default=argparse.SUPPRESS,
        help="Path to conversation brain directory (default: from env or ~/.gemini/antigravity/brain/<conv_id>)",
    )
    p_cp_prep.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Output result in JSON format",
    )


def _register_checkpoint_ops(cp_subparsers: argparse._SubParsersAction) -> None:
    """Register 'checkpoint verify', 'checkpoint status', and 'checkpoint prune' subcommands."""
    p_cp_ver = cp_subparsers.add_parser(
        "verify",
        help="Verify latest checkpoint presence and freshness",
        description="Assert compaction_checkpoint_latest.md exists and is within max-age",
    )
    p_cp_ver.add_argument(
        "--max-age-mins",
        type=float,
        default=argparse.SUPPRESS,
        help="Maximum allowable checkpoint age in minutes (default: 60)",
    )
    p_cp_ver.add_argument(
        "--workspace", "-w",
        type=Path,
        default=argparse.SUPPRESS,
        help="Path to workspace directory (default: current directory)",
    )
    p_cp_ver.add_argument(
        "--cid", "--session-id",
        dest="session_id",
        type=str,
        default=argparse.SUPPRESS,
        help="Target conversation/session ID",
    )
    p_cp_ver.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Output result in JSON format",
    )

    p_cp_stat = cp_subparsers.add_parser(
        "status",
        help="Display token, subagent, git, and checkpoint status",
        description="Display runtime status overview of compaction checkpoint parameters",
    )
    p_cp_stat.add_argument(
        "--workspace", "-w",
        type=Path,
        default=argparse.SUPPRESS,
        help="Path to workspace directory (default: current directory)",
    )
    p_cp_stat.add_argument(
        "--trigger-tokens",
        type=int,
        default=argparse.SUPPRESS,
        help="Context tokens trigger threshold (default: auto-scaled at 90%% of active model context window)",
    )
    p_cp_stat.add_argument(
        "--cid", "--session-id",
        dest="session_id",
        type=str,
        default=argparse.SUPPRESS,
        help="Target conversation/session ID",
    )
    p_cp_stat.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Output result in JSON format",
    )

    p_cp_prune = cp_subparsers.add_parser(
        "prune",
        help="Prune stale historical compaction checkpoints",
        description="Retain top N historical checkpoints while preserving compaction_checkpoint_latest.md",
    )
    p_cp_prune.add_argument(
        "--retention",
        "--keep",
        dest="retention",
        type=int,
        default=None,
        help="Number of historical checkpoints to retain (default: AGYIS_CHECKPOINT_RETENTION or 5)",
    )
    p_cp_prune.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview candidate stale checkpoints without deleting files",
    )
    p_cp_prune.add_argument(
        "--workspace", "-w",
        type=Path,
        default=argparse.SUPPRESS,
        help="Path to workspace directory (default: current directory)",
    )
    p_cp_prune.add_argument(
        "--cid", "--session-id",
        dest="session_id",
        type=str,
        default=argparse.SUPPRESS,
        help="Target conversation/session ID",
    )
    p_cp_prune.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Output result in JSON format",
    )


def register_checkpoint_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'checkpoint' subparser and its subcommands."""
    p_checkpoint = subparsers.add_parser(
        "checkpoint",
        help="Pre-compaction state capture, verification, and checkpoint status (ADR-031)",
        description="Compaction Checkpoint Engine & Pre-Compaction Handoff Automation",
    )
    p_checkpoint.add_argument(
        "--plan",
        type=Path,
        default=None,
        help="Path to implementation plan markdown file",
    )
    p_checkpoint.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Custom output markdown file path",
    )
    p_checkpoint.add_argument(
        "--workspace", "-w",
        type=Path,
        default=None,
        help="Path to workspace directory (default: current directory)",
    )
    p_checkpoint.add_argument(
        "--role",
        type=str,
        default=None,
        help="Orchestrator role identifier (default: from env or coordinator)",
    )
    p_checkpoint.add_argument(
        "--trigger-tokens",
        type=int,
        default=None,
        help="Context tokens trigger threshold (default: auto-scaled at 90%% of active model context window)",
    )
    p_checkpoint.add_argument(
        "--max-age-mins",
        type=float,
        default=60.0,
        help="Maximum allowable checkpoint age in minutes for verify (default: 60)",
    )
    p_checkpoint.add_argument(
        "--json",
        action="store_true",
        help="Output result in JSON format",
    )
    p_checkpoint.add_argument(
        "--brain-dir",
        type=Path,
        default=None,
        help="Path to conversation brain directory (default: from env or ~/.gemini/antigravity/brain/<conv_id>)",
    )
    p_checkpoint.add_argument(
        "--cid", "--session-id",
        dest="session_id",
        type=str,
        default=None,
        help="Target conversation/session ID",
    )
    p_checkpoint.add_argument(
        "--note",
        type=str,
        default=None,
        help="Optional operator wake-up note for pre-compaction continuation",
    )

    cp_subparsers = p_checkpoint.add_subparsers(
        dest="checkpoint_action",
        help="Checkpoint action (default: generate)",
    )
    _register_checkpoint_generate(cp_subparsers)
    _register_checkpoint_prep(cp_subparsers)
    _register_checkpoint_ops(cp_subparsers)


def register_cockpit_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'cockpit' subparser and its subcommands."""
    p_cockpit = subparsers.add_parser(
        "cockpit",
        help="Flight deck pairing, workflow routing, and invariant audit (Issue #92)",
        description="Agyis Cockpit Flight Director Suite",
    )
    p_cockpit.add_argument(
        "--workspace", "-w",
        type=Path,
        default=None,
        help="Path to workspace directory (default: current directory)",
    )
    p_cockpit.add_argument(
        "--json",
        action="store_true",
        help="Output result in JSON format",
    )
    cockpit_subparsers = p_cockpit.add_subparsers(
        dest="cockpit_action",
        title="actions",
        description="Flight director commands",
    )

    p_cp_stat_cmd = cockpit_subparsers.add_parser(
        "status",
        help="Display flight deck status, attention horizon, git, and subagents",
        description="Display runtime status overview of flight deck parameters",
    )
    p_cp_stat_cmd.add_argument(
        "--workspace", "-w",
        type=Path,
        default=None,
        help="Path to workspace directory (default: current directory)",
    )
    p_cp_stat_cmd.add_argument(
        "--json",
        action="store_true",
        help="Output result in JSON format",
    )

    p_cp_route = cockpit_subparsers.add_parser(
        "route",
        help="Display dispatch briefing & payload template for a canonical workflow",
        description="Display dispatch briefing and agyis_stage_transition_payload.json template",
    )
    p_cp_route.add_argument(
        "workflow",
        type=str,
        help="Workflow route letter (A-L) or alias (e.g. rca, feature, builder, overhaul, victory)",
    )
    p_cp_route.add_argument(
        "--task-id",
        type=str,
        default="TASK-001",
        help="Task or phase identifier (default: TASK-001)",
    )
    p_cp_route.add_argument(
        "--workspace", "-w",
        type=Path,
        default=None,
        help="Path to workspace directory (default: current directory)",
    )
    p_cp_route.add_argument(
        "--json",
        action="store_true",
        help="Output dispatch briefing in JSON format",
    )

    p_cp_verify = cockpit_subparsers.add_parser(
        "verify",
        help="Audit active session against the 5 flight director invariants",
        description="Audit flight deck invariants (clean product code, clean scratchpads, no orphaned worktrees)",
    )
    p_cp_verify.add_argument(
        "--allow-dirty",
        action="store_true",
        help="Permit in-flight uncommitted product code modifications",
    )
    p_cp_verify.add_argument(
        "--workspace", "-w",
        type=Path,
        default=None,
        help="Path to workspace directory (default: current directory)",
    )
    p_cp_verify.add_argument(
        "--json",
        action="store_true",
        help="Output audit result in JSON format",
    )


def register_clean_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'clean' subparser."""
    p_clean = subparsers.add_parser(
        "clean",
        help="Clean workspace debris, stale checkpoints, worktrees, and scratchpads",
        description="Agyis Workspace & File Management Hygiene (Issue #90)",
    )
    p_clean.add_argument(
        "--checkpoints",
        action="store_true",
        help="Prune historical compaction checkpoints in .agents/artifacts/",
    )
    p_clean.add_argument(
        "--worktrees",
        action="store_true",
        help="Prune dead git worktrees and orphaned subagent directories",
    )
    p_clean.add_argument(
        "--branches",
        action="store_true",
        help="Delete merged ephemeral subagent-* git branches",
    )
    p_clean.add_argument(
        "--scratch",
        action="store_true",
        help="Clean expired ephemeral files in scratch/ directories",
    )
    p_clean.add_argument(
        "--dist",
        action="store_true",
        help="Remove build/distribution artifacts in dist/ (opt-in; preserves .git*)",
    )
    p_clean.add_argument(
        "--caches",
        action="store_true",
        help="Purge stale build caches (.next, .turbo, node_modules/.cache)",
    )
    p_clean.add_argument(
        "--state",
        action="store_true",
        help="Prune expired transient state files and excess compacted outputs in Agyis state dir",
    )
    p_clean.add_argument(
        "--all",
        action="store_true",
        help="Execute all standard cleanup actions (checkpoints, worktrees, branches, scratch, state; excludes dist/ unless --dist is passed)",
    )
    p_clean.add_argument(
        "--retention",
        type=int,
        default=5,
        help="Number of historical checkpoints to retain (default: 5)",
    )
    p_clean.add_argument(
        "--scratch-hours",
        type=float,
        default=24.0,
        help="Age threshold in hours for scratchpad expiration (default: 24.0)",
    )
    p_clean.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview files and branches to be removed without modifying disk",
    )
    p_clean.add_argument(
        "--force",
        "-f",
        action="store_true",
        help="Force removal of worktrees with untracked or modified files",
    )
    p_clean.add_argument(
        "--workspace",
        "-w",
        type=Path,
        default=None,
        help="Path to workspace root (default: current working directory)",
    )
    p_clean.add_argument(
        "--json",
        action="store_true",
        help="Output structured cleanup report in JSON format",
    )
