# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Core CLI subparser registrations for Agyis harness."""

from __future__ import annotations

import argparse
from pathlib import Path

from harness.cli_parsers_core_ext import (
    register_harmonize_parser,
    register_init_parser,
    register_install_parser,
    register_onboard_parser,
    register_uninstall_parser,
    register_upgrade_parser,
    register_verify_parser,
)
from harness.hooks.runner import ALIASES, HOOK_MODULES
from harness.runtime.tool_checks_common import register_cua_flags, register_rea_flags

ROLE_CHOICES = (
    "backend",
    "frontend",
    "fullstack",
    "cli",
    "library",
    "mobile",
    "desktop_gui",
    "media",
    "audio",
    "infra",
    "re",
    "cleanroom",
    "none",
)


def _register_doctor_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'doctor' subparser."""
    p_doc = subparsers.add_parser(
        "doctor",
        help="Audit host workstation runtimes and auto-heal",
        description="Agyis Workstation Diagnostic & Runtime Guarantee (Antigravity Immune System)",
    )
    p_doc.add_argument("--matrix", type=Path, default=None, help="Path to matrix.json")
    p_doc.add_argument("--heal", action="store_true", help="Execute safe user-space auto-healing")
    p_doc.add_argument("--json", action="store_true", help="Output audit report in JSON format")
    p_doc.add_argument(
        "--workspace",
        "-w",
        type=Path,
        default=None,
        help="Target workspace path to inspect for config/RE activation",
    )
    p_doc.add_argument(
        "--config-dir",
        type=Path,
        default=None,
        help="Target configuration directory override (default: ~/.gemini/config)",
    )
    p_doc.add_argument(
        "--cache",
        action="store_true",
        help="Run Turn-0 prefix & KV-cache hygiene audit (delegates to prefix_audit)",
    )
    register_rea_flags(
        p_doc,
        help_text="Enable Reverse Engineer Anything (REA) diagnostics and provider audit",
    )
    register_cua_flags(p_doc)
    p_doc.add_argument(
        "--re",
        dest="re_toolchain",
        action="store_true",
        help="Audit reverse engineering & dirtyroom forensic toolchain (Ghidra, objdump, tshark, ydotool)",
    )
    p_doc.add_argument(
        "--anti-synthetic",
        action="store_true",
        help="Audit test files for synthetic, tautological, and fake test smells (Epic #51 R1)",
    )
    p_doc.add_argument(
        "--test-path",
        type=Path,
        default=None,
        metavar="PATH",
        help="Target directory or specific test file to audit (defaults to workspace test suites)",
    )


def _register_hook_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'hook' subparser."""
    p_hook = subparsers.add_parser("hook", help="Run a lifecycle hook handler directly")
    p_hook.add_argument(
        "hook_name",
        choices=sorted(set(HOOK_MODULES) | set(ALIASES)),
        help="Name of the lifecycle hook to invoke",
    )


def _register_test_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'test' subparser."""
    p_test = subparsers.add_parser("test", help="Run the test suite")
    p_test.add_argument("-v", "--verbose", action="store_true", help="Verbose test runner output")
    p_test.add_argument("-s", "--start-dir", type=Path, default=None, help="Start directory for tests")
    p_test.add_argument(
        "--diff",
        action="store_true",
        help="Run immediate related tests for uncommitted working tree changes (Tier 1A micro-scope)",
    )
    p_test.add_argument(
        "--use-index",
        action="store_true",
        help="Use lazy .agyis/code_index.db (`agyis code impacted`) for diff/affected test mapping",
    )
    p_test.add_argument(
        "--branch",
        type=str,
        default=None,
        metavar="REF",
        help="Compare against target branch base (e.g. origin/main or main)",
    )
    p_test.add_argument(
        "--affected",
        action="store_true",
        help="Run all tests affected by the modified diff graph (Tier 1B blast-radius)",
    )
    p_test.add_argument(
        "--pkg",
        type=str,
        default=None,
        metavar="NAME",
        help="Scope test execution to package boundaries in monorepos",
    )
    p_test.add_argument(
        "--full",
        action="store_true",
        help="Unfiltered macro test sweep for final commit gates (Tier 2B)",
    )
    p_test.add_argument(
        "--unit",
        action="store_true",
        help='Fast unit lane via pytest -n auto --dist loadfile -m "not integration and not cleanroom and not slow"',
    )
    p_test.add_argument(
        "--unittest",
        action="store_true",
        help="Force stdlib unittest discovery instead of parallel pytest-xdist",
    )
    p_test.add_argument(
        "--harmonize",
        action="store_true",
        help="Harmonize test manifests before executing tests",
    )
    p_test.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview test execution or harmonization without modifying files",
    )
    p_test.add_argument(
        "--mutation",
        action="store_true",
        help="Run diff-aware in-harness micro-mutation testing against modified code",
    )
    from harness.mutation.cli_flags import register_mutation_test_flags
    register_mutation_test_flags(p_test)
    p_test.add_argument(
        "--json",
        action="store_true",
        help="Output test or mutation results in structured JSON format",
    )
    p_test.add_argument(
        "--no-buffer",
        action="store_true",
        help="Do not buffer stdout/stderr during test execution (shows negative assertion output)",
    )
    p_test.add_argument(
        "--allow-no-tests",
        action="store_true",
        help="Exit cleanly with status 0 when no executable test runner or zero tests are discovered",
    )


def _register_audit_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'audit' subparser."""
    p_audit = subparsers.add_parser("audit", help="Run portable harness audit & verification stages")
    p_audit.add_argument(
        "stage",
        nargs="?",
        default="aff",
        choices=[
            "aff", "macro", "fitness",
            "certify", "verdict", "prune", "db-integrity", "deduplicate", "sync-check", "extract",
            "fleet-tokens", "inventory", "prefix", "score", "regent",
        ],
        help="Portable audit stage to run (default: aff)",
    )
    p_audit.add_argument(
        "--include-site",
        action="store_true",
        help="Include static website/*.html surface checks during audit sync-check",
    )
    p_audit.add_argument(
        "--tests",
        action="store_true",
        help="Include AST/JS Mock Density Index (MDI) and anti-synthetic test smell metrics in audit aff",
    )
    p_audit.add_argument(
        "--strict-no-baseline",
        action="store_true",
        help="Fail on all function complexity violations without grandfathering against .agyis/aff_baseline.json",
    )
    p_audit.add_argument(
        "--update-baseline",
        action="store_true",
        help="Initialize or shrink-ratchet .agyis/aff_baseline.json (rejects new violations or regressions)",
    )
    p_audit.add_argument("--db", type=str, default=None, help="Path to SQLite database")
    p_audit.add_argument("--backfill", action="store_true", help="Force volume backfill from JSONL transcripts")
    p_audit.add_argument("--limit", type=int, default=None, help="Limit number of transcripts processed during extract")
    p_audit.add_argument("--reset", action="store_true", help="Reset/rebuild telemetry database during extract")
    p_audit.add_argument("--force", action="store_true", help="Force re-extraction of all transcripts even if unchanged")
    p_audit.add_argument("--json", action="store_true", help="Output audit report in JSON format")
    p_audit.add_argument("--days", type=int, default=90, help="Days threshold for historical argument pruning (default: 90)")
    p_audit.add_argument("--dry-run", action="store_true", help="Simulate mutation without modifying database")
    p_audit.add_argument("--repair", action="store_true", help="Apply repairs during db-integrity audit")
    p_audit.add_argument("--task-id", type=str, default="DEFAULT", help="Task or issue ID for audit certification")
    p_audit.add_argument("--verdict", type=str, default="VICTORY CONFIRMED", help="Auditor verdict (VICTORY CONFIRMED, PASS, REJECTED)")
    p_audit.add_argument("--skip-tests", action="store_true", help="Skip test suite execution during audit certification")
    p_audit.add_argument("--workspace", "-w", type=Path, default=None, help="Target workspace path for audit certification")
    p_audit.add_argument("--config-dir", type=Path, default=None, help="Target config directory override for prefix/inventory audits")
    p_audit.add_argument("--cid", "--conversation-id", dest="cid", type=str, default=None, help="Root conversation ID for fleet-tokens audit")
    p_audit.add_argument("--db-dir", type=Path, default=None, help="Optional conversations DB directory override for fleet-tokens")
    p_audit.add_argument("--app-data-dir", type=Path, default=None, help="Optional Antigravity appDataDir override for fleet-tokens")
    p_audit.add_argument("--target", type=str, default=None, help="Transcript JSONL path or conversation ID for audit score")
    p_audit.add_argument("--backend", choices=["auto", "litert", "local_openai", "gemini_api", "heuristic"], default="auto", help="LLM backend for audit score (default: auto; gemini_api is opt-in Free Tier Gemma 4)")  # agyis: no-mutant (covered by tests/watchtower/test_local_intel.py, outside test_wave1_2_compat_and_guards)
    p_audit.add_argument("--model", type=str, default=None, help="Local/hosted Gemma model override for audit score")
    p_audit.add_argument("--url", type=str, default=None, help="Local LLM base URL override for audit score")
    p_audit.add_argument("--heuristic-only", action="store_true", help="Skip local LLM call and compute offline heuristic rubric")
    p_audit.add_argument("--require-llm", action="store_true", help="Exit 1 during audit score if local LLM endpoint is unreachable")
    p_audit.add_argument("--state-dir", type=Path, default=None, help="Harness state directory override for audit regent")


def _register_rules_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'rules' subparser (Issues #70 & #71)."""
    p_rules = subparsers.add_parser("rules", help="Audit, deduplicate, and harmonize agent rules")
    p_rules.add_argument("--dedup", action="store_true", help="Deduplicate workspace rules against global plugin")
    p_rules.add_argument("--lint", action="store_true", help="Scan workspace skills and personas for verbatim rule repetition")
    p_rules.add_argument("--dry-run", action="store_true", help="Simulate deduplicating rules without modifying disk")
    p_rules.add_argument("--workspace", "-w", type=Path, default=None, help="Target workspace path")
    p_rules.add_argument("--config-dir", type=Path, default=None, help="Target config directory")
    p_rules.add_argument("--json", action="store_true", help="Output in JSON format")


def _register_skills_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'skills' subparser."""
    p_skills = subparsers.add_parser("skills", help="List, inspect, and synchronize modular product skills")
    p_skills.add_argument("name", nargs="?", default=None, help="Name of specific skill to view or sync")
    p_skills.add_argument("--sync", action="store_true", help="Sync skills to .agents/skills")
    p_skills.add_argument("--group", "-g", type=str, default=None, help="Sync skills by group preset (stack, testing, runners, ops, workstation, workflow, ladder, resilience, continuity, pause-resume, re, cleanroom)")
    p_skills.add_argument("--stack", "-s", type=str, default=None, help="Sync skills tailored for stack preset (python, typescript, rust, go, systems, shell, auto)")
    p_skills.add_argument("--skills", type=str, default=None, help="Comma-separated skill names to sync")
    p_skills.add_argument("--override", action="store_true", help="Force overwrite existing skill files")
    p_skills.add_argument("--workspace", "-w", nargs="?", const=True, default=None, help="Sync to workspace (.agents/skills) instead of global/repo")
    p_skills.add_argument("--no-dedup", action="store_true", help="Disable deduplication when syncing skills")
    p_skills.add_argument("--prune-duplicates", action="store_true", help="Prune redundant workspace skills that shadow plugin skills")
    p_skills.add_argument("--dry-run", action="store_true", help="Simulate pruning duplicate skills without modifying disk")
    p_skills.add_argument("--config-dir", type=Path, default=None, help="Target configuration directory (default: ~/.gemini/config)")
    p_skills.add_argument("--json", action="store_true", help="Output skills in JSON format")


def _register_agents_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'agents' subparser."""
    p_agents = subparsers.add_parser("agents", help="List, prompt, inspect, validate, wipe, or rehydrate specialist roles")
    p_agents.add_argument("name", nargs="?", default=None, help="Role name to inspect, or action (prompt, validate, rehydrate, wipe, prune)")  # agyis: no-mutant (covered by test_cli.py, outside test_wave1_2_compat_and_guards)
    p_agents.add_argument("target_name", nargs="?", default=None, help="Target role name for prompt or file/name for validate/rehydrate")
    p_agents.add_argument("--task", type=str, default="", help="Task assignment for 'agents prompt <role>'")
    p_agents.add_argument("--scope-desc", type=str, default="", help="Owned scope description for 'agents prompt <role>'")
    p_agents.add_argument("--deliverables", type=str, default="", help="Expected deliverables for 'agents prompt <role>'")
    p_agents.add_argument("--pure-readonly", action="store_true", help="Recommend built-in TypeName='research' for pure read-only exploration")
    p_agents.add_argument("--wipe", "--prune", dest="wipe", action="store_true", help="Delete stale custom .md agent files from workspace, global config, and plugin caches")
    p_agents.add_argument("--dry-run", action="store_true", help="Simulate wipe/prune cleanup without mutating disk")
    p_agents.add_argument("--config-dir", type=Path, default=None, help="Target configuration directory (default: ~/.gemini/config)")
    p_agents.add_argument("--workspace", "-w", nargs="?", const=True, default=None, help="Workspace path for --wipe")  # agyis: no-mutant (covered by test_cli.py, outside test_wave1_2_compat_and_guards)
    p_agents.add_argument("--json", action="store_true", help="Output agents/roles in JSON format")
    p_agents.add_argument("--id", type=str, default=None, help="Conversation ID to rehydrate")
    p_agents.add_argument("--recent-hours", type=int, default=4, help="Recent hours window for subagent discovery")
    p_agents.add_argument("--brain-dir", type=Path, default=None, help="Custom brain directory path")
    p_agents.add_argument("--archetype", "-a", type=str, default=None, help="Role/archetype (architect, auditor, builder, coordinator, custodian, investigator, planner, reviewer, swarm_orchestrator)")


def _register_subagents_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'subagents' subparser."""
    p_subagents = subparsers.add_parser(
        "subagents", help="List active subagents, context health gauge, or run coalescing barrier"
    )
    p_subagents.add_argument(
        "action",
        nargs="?",
        choices=["list", "barrier"],
        default="list",
        help="Subagents action: 'list' (default) or 'barrier' (coalescing quiet-window wait)",
    )
    p_subagents.add_argument(
        "--json", action="store_true", help="Output subagents in JSON format"
    )
    p_subagents.add_argument(
        "--cids",
        nargs="+",
        action="extend",
        default=None,
        help="Target subagent conversation IDs for 'barrier' (comma- or space-separated)",
    )
    p_subagents.add_argument(
        "--quiet-window",
        type=str,
        default="15",
        help="Required quiet duration after all CIDs reach terminal/waiting state (e.g. 15 or 15s; default: 15)",
    )
    p_subagents.add_argument(
        "--timeout",
        type=str,
        default="300",
        help="Maximum barrier wait duration before timeout (e.g. 300 or 5m; default: 300)",
    )
    p_subagents.add_argument(
        "--poll-interval",
        type=str,
        default="1.0",
        help="Barrier polling interval in seconds (default: 1.0)",
    )
    p_subagents.add_argument(
        "--liveness", action="store_true", help="Switch output to subagent liveness and heartbeat table"
    )
    p_subagents.add_argument(
        "--stale-threshold",
        type=int,
        default=300,
        help="Staleness timeout in seconds (default: 300)",
    )
    p_subagents.add_argument(
        "--dead-threshold",
        type=int,
        default=1800,
        help="Dead timeout in seconds (default: 1800)",
    )
    p_subagents.add_argument(
        "-w",
        "--workspace",
        type=Path,
        default=None,
        help="Path to workspace root",
    )
    p_subagents.add_argument(
        "--brain-dir", type=Path, default=None, help="Custom brain directory path"
    )
    p_subagents.add_argument(
        "-a",
        "--all",
        action="store_true",
        help="Display all historical and cross-session subagents",
    )
    p_subagents.add_argument(
        "--session",
        "--conversation-id",
        type=str,
        default=None,
        help="Filter subagents to specific conversation session",
    )


def _register_status_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'status' subparser."""
    p_status = subparsers.add_parser("status", help="Print harness installation and health summary")
    p_status.add_argument("--json", action="store_true", help="Output status report in JSON format")
    p_status.add_argument("--widget", action="store_true", help="Render Generative UI <agent-embed> status board or CLI summary")
    p_status.add_argument("--surface", choices=["auto", "desktop", "cli"], default="auto", help="Target UX surface for --widget (default: auto)")
    p_status.add_argument("--artifact-dir", type=Path, default=None, help="Directory for rendered status_board.html artifact")
    p_status.add_argument("--write", action="store_true", help="Write rendered status_board.html file to --artifact-dir or .agents/artifacts")


def _register_remote_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'remote' subparser and its subcommands."""
    p_remote = subparsers.add_parser(
        "remote", help="Remote agentic execution, script streaming & triage (ADR-027)"
    )
    p_remote_subs = p_remote.add_subparsers(dest="remote_cmd", help="Remote subcommands")

    p_rexec = p_remote_subs.add_parser(
        "exec", help="Execute command on target over multiplexed SSH"
    )
    p_rexec.add_argument("target", help="Remote target (user@host or host)")
    p_rexec.add_argument("command", help="Command to execute remotely")
    p_rexec.add_argument("-p", "--port", type=int, default=None, help="SSH port")
    p_rexec.add_argument(
        "-l", "--login-shell", action="store_true", help="Wrap in login shell (bash -l -c)"
    )
    p_rexec.add_argument(
        "-t", "--timeout", type=int, default=30, help="Command timeout in seconds"
    )

    p_rscript = p_remote_subs.add_parser(
        "script", help="Stream or stage local script to remote target"
    )
    p_rscript.add_argument("target", help="Remote target (user@host or host)")
    p_rscript.add_argument("script", type=Path, help="Local script file to execute remotely")
    p_rscript.add_argument(
        "--stage", action="store_true", help="Stage file on remote target with trap cleanup"
    )
    p_rscript.add_argument("-p", "--port", type=int, default=None, help="SSH port")
    p_rscript.add_argument(
        "-t", "--timeout", type=int, default=60, help="Command timeout in seconds"
    )
    p_rscript.add_argument("args", nargs="*", default=[], help="Arguments to pass to script")

    p_rtriage = p_remote_subs.add_parser(
        "triage", help="Run bounded diagnostic audit on remote host"
    )
    p_rtriage.add_argument("target", help="Remote target (user@host or host)")
    p_rtriage.add_argument(
        "--profile",
        choices=["all", "ports", "services", "resources", "logs"],
        default="all",
        help="Diagnostic profile filter (default: all)",
    )
    p_rtriage.add_argument(
        "--service", type=str, default=None, help="Target service name for log inspection"
    )
    p_rtriage.add_argument("-n", "--lines", type=int, default=50, help="Log line count limit")
    p_rtriage.add_argument("-p", "--port", type=int, default=None, help="SSH port")
    p_rtriage.add_argument(
        "-t", "--timeout", type=int, default=30, help="Probe timeout in seconds"
    )
    p_rtriage.add_argument("--json", action="store_true", help="Output report in JSON format")

    p_rsock = p_remote_subs.add_parser(
        "socket", help="Inspect or clean up ControlMaster sockets"
    )
    p_rsock.add_argument(
        "socket_action",
        nargs="?",
        choices=["cleanup", "status"],
        default="status",
        help="Socket action to perform (default: status)",
    )


def _register_auth_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'auth' subparser and its subcommands."""
    p_auth = subparsers.add_parser("auth", help="Manage GitHub organization authentication for telemetry")
    auth_subs = p_auth.add_subparsers(dest="auth_cmd", help="Auth subcommands")

    p_auth_login = auth_subs.add_parser("login", help="Authenticate with GitHub Personal Access Token")
    p_auth_login.add_argument("--token", "-t", type=str, default=None, help="GitHub Personal Access Token")
    p_auth_login.add_argument("--gh", action="store_true", help="Lift token directly from GitHub CLI ('gh auth token')")
    p_auth_login.add_argument("--workspace", "-w", dest="workspace_scope", action="store_true", help="Store endpoint in workspace config (.agyis/config.json or .psl/config.json)")
    p_auth_login.add_argument("--endpoint", "-e", type=str, default=None, help="Central telemetry hub endpoint URL")
    p_auth_login.add_argument("--json", action="store_true", help="Output result in JSON format")

    p_auth_status = auth_subs.add_parser("status", help="Display current telemetry authentication status")
    p_auth_status.add_argument("--json", action="store_true", help="Output status in JSON format")

    p_auth_logout = auth_subs.add_parser("logout", help="Log out and clear stored telemetry credentials")
    p_auth_logout.add_argument("--json", action="store_true", help="Output result in JSON format")


def _register_sync_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'sync' subparser."""
    p_sync = subparsers.add_parser("sync", help="Synchronize telemetry with the central hub (bi-directional default)")
    p_sync.add_argument("--push", action="store_true", help="Push local unsynced telemetry to remote hub")
    p_sync.add_argument("--backfill", action="store_true", help="Re-push all eligible local sessions regardless of local_dirty/remote_synced_at to heal hub metadata")
    p_sync.add_argument("--pull", action="store_true", help="Pull remote telemetry deltas into local database")
    p_sync.add_argument("--remote", "-r", type=str, default=None, help="Central telemetry hub endpoint URL")
    p_sync.add_argument("--db", type=str, default=None, help="Path to SQLite telemetry database")
    p_sync.add_argument("--interactive", "-i", action="store_true", help="Interactively confirm batch push")
    p_sync.add_argument("--review", action="store_true", help="Interactively review and select candidate sessions to push")
    p_sync.add_argument("--watch", action="store_true", help="Continuously watch and sync telemetry in the background")
    p_sync.add_argument("--interval", type=float, default=5.0, help="Poll interval in seconds for watch mode (default: 5.0)")
    p_sync.add_argument("--pull-self", action="store_true", help="Enable periodic cross-device self-pull in watch mode (shorthand for --pull --include-self)")
    p_sync.add_argument("--pull-interval", type=float, default=60.0, help="Cross-device pull cadence in seconds for watch mode (default: 60.0)")
    p_sync.add_argument("--no-pull", action="store_true", help="Disable periodic cross-device pull in watch mode and generated systemd units")
    p_sync.add_argument("--systemd", action="store_true", help="Output systemd user service unit definition")
    p_sync.add_argument(
        "--service",
        choices=["install", "status", "start", "stop", "restart", "uninstall"],
        default=None,
        help="Manage background sync systemd user service (install, status, start, stop, restart, uninstall)",
    )
    p_sync.add_argument("--limit", "-l", type=int, default=None, help="Maximum number of sessions to push")
    p_sync.add_argument("--dry-run", action="store_true", help="Simulate synchronization without modifications")
    p_sync.add_argument("--session-id", "-s", type=str, default=None, help="Target session ID to ingest before syncing")
    p_sync.add_argument("--json", action="store_true", help="Output sync summary in JSON format")
    p_sync.add_argument("--all-developers", "--all", action="store_true", dest="all_developers", help="Pull telemetry across all developers and devices (bypasses anti-echo filter)")
    p_sync.add_argument("--include-self", action="store_true", help="Include own remote sessions from other machines when pulling")
    p_sync.add_argument("--developer", type=str, default=None, help="Filter pulled telemetry by specific developer username (or '*' for all)")
    p_sync.add_argument("--machine", type=str, default=None, help="Filter pulled telemetry by origin machine identifier")
    p_sync.add_argument("--batch-limit", type=int, default=None, help="Page size limit for pull requests")
    p_sync.add_argument("--since", type=str, default=None, help="Pull telemetry deltas since a specific ISO timestamp watermark")


def _register_flags_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'flags' subparser and its subcommands."""
    p_flags = subparsers.add_parser(
        "flags",
        help="Inspect and manage runtime feature flags (channel defaults & overrides)",
        description="Runtime Feature Flag Registry & Scope-Isolated Override Controller",
    )
    p_flags.add_argument("--json", action="store_true", help="Output feature flags in JSON format")
    p_flags.add_argument(
        "-w",
        "--workspace",
        type=Path,
        default=None,
        help="Target workspace directory path for .agyis/config.json resolution",
    )
    p_flags.add_argument(
        "--channel",
        choices=["auto", "stable", "rc", "dev"],
        default=None,
        help="Override release channel for default flag evaluation (auto, stable, rc, dev)",
    )
    flags_subs = p_flags.add_subparsers(
        dest="flags_action",
        title="actions",
        description="Feature flag management commands (list, status, enable, disable, reset)",
    )

    def _add_shared_flags(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Output result in JSON format")
        sub.add_argument(
            "-w",
            "--workspace",
            type=Path,
            default=argparse.SUPPRESS,
            help="Target workspace directory path for .agyis/config.json resolution",
        )
        sub.add_argument(
            "--channel",
            choices=["auto", "stable", "rc", "dev"],
            default=argparse.SUPPRESS,
            help="Override release channel for default flag evaluation",
        )

    p_flist = flags_subs.add_parser("list", help="List all registered feature flags and effective states")
    _add_shared_flags(p_flist)

    p_fstatus = flags_subs.add_parser("status", help="Inspect effective state of one or all feature flags")
    p_fstatus.add_argument("flag", nargs="?", default=None, help="Optional feature flag name to inspect")
    _add_shared_flags(p_fstatus)

    for action_name, help_txt in (
        ("enable", "Enable a feature flag in global or workspace config"),
        ("disable", "Disable a feature flag in global or workspace config"),
        ("reset", "Remove a feature flag override from global or workspace config"),
    ):
        p_mut = flags_subs.add_parser(action_name, help=help_txt)
        p_mut.add_argument("flag", help="Registered feature flag name")
        p_mut.add_argument(
            "--scope",
            choices=["global", "workspace"],
            default="global",
            help="Target config scope for persistence (default: global)",
        )
        _add_shared_flags(p_mut)


def register_core_parsers(subparsers: argparse._SubParsersAction) -> None:
    """Register runtime, telemetry, auth, sync, onboarding, and verification subparsers."""
    _register_doctor_parser(subparsers)
    _register_hook_parser(subparsers)
    _register_test_parser(subparsers)
    _register_audit_parser(subparsers)
    _register_rules_parser(subparsers)
    _register_skills_parser(subparsers)
    _register_agents_parser(subparsers)
    _register_subagents_parser(subparsers)
    _register_status_parser(subparsers)
    _register_remote_parser(subparsers)
    _register_auth_parser(subparsers)
    _register_sync_parser(subparsers)
    _register_flags_parser(subparsers)
    register_init_parser(subparsers, ROLE_CHOICES)
    register_harmonize_parser(subparsers, ROLE_CHOICES)
    register_onboard_parser(subparsers, ROLE_CHOICES)
    register_install_parser(subparsers, ROLE_CHOICES)
    register_uninstall_parser(subparsers)
    register_upgrade_parser(subparsers)
    register_verify_parser(subparsers)
