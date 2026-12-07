# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Core CLI subparser registrations for Agyis harness."""

from __future__ import annotations

import argparse
from pathlib import Path

from harness.hooks.runner import ALIASES, HOOK_MODULES
from harness.runtime.tool_checks_common import register_cua_flags, register_rea_flags


def register_core_parsers(subparsers: argparse._SubParsersAction) -> None:
    """Register runtime, telemetry, auth, sync, onboarding, and verification subparsers."""
    # doctor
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

    # hook
    p_hook = subparsers.add_parser("hook", help="Run a lifecycle hook handler directly")
    p_hook.add_argument(
        "hook_name",
        choices=sorted(set(HOOK_MODULES) | set(ALIASES)),
        help="Name of the lifecycle hook to invoke",
    )

    # test
    p_test = subparsers.add_parser("test", help="Run the test suite")
    p_test.add_argument("-v", "--verbose", action="store_true", help="Verbose test runner output")
    p_test.add_argument("-s", "--start-dir", type=Path, default=None, help="Start directory for tests")
    p_test.add_argument(
        "--diff",
        action="store_true",
        help="Run immediate related tests for uncommitted working tree changes (Tier 1A micro-scope)",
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

    # audit
    p_audit = subparsers.add_parser("audit", help="Run empirical telemetry laboratory pipelines")
    p_audit.add_argument(
        "stage",
        nargs="?",
        default="all",
        choices=[
            "all", "extract", "benchmark", "classify", "inventory", "dynamics",
            "traces", "interventions", "volume", "deep", "session", "live", "clusters",
            "artifacts", "configs", "project_configs", "project-configs", "prune",
            "db-integrity", "eras", "export-site",
            "certify", "verdict", "aff", "macro", "fitness", "sync-check",
        ],
        help="Audit pipeline stage to run (default: all)",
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
    p_audit.add_argument("--db", type=str, default=None, help="Path to SQLite database")
    p_audit.add_argument("--conv-dir", type=str, default=None, help="Path to conversations directory containing .db files")
    p_audit.add_argument("--backfill", action="store_true", help="Force volume backfill from transcripts")
    p_audit.add_argument("--session-id", "-s", type=str, default=None, help="Target session ID for session audit")
    p_audit.add_argument("--save-db", action="store_true", help="Sync audited session into data/telemetry.db")
    p_audit.add_argument("--out", type=Path, default=None, help="Export output path or directory")
    p_audit.add_argument("--json", action="store_true", help="Output session report in JSON format")
    p_audit.add_argument("--output-json", type=Path, default=None, help="Export analysis JSON path")
    p_audit.add_argument("--output-report", type=Path, default=None, help="Export analysis report Markdown path")
    p_audit.add_argument("--quiet", action="store_true", help="Suppress verbose stdout in pipeline stages")
    p_audit.add_argument("--days", type=int, default=90, help="Days threshold for historical argument pruning (default: 90)")
    p_audit.add_argument("--dry-run", action="store_true", help="Simulate mutation without modifying database")
    p_audit.add_argument("--repair", action="store_true", help="Apply repairs during db-integrity audit")
    p_audit.add_argument("--task-id", type=str, default="DEFAULT", help="Task or issue ID for audit certification")
    p_audit.add_argument("--verdict", type=str, default="VICTORY CONFIRMED", help="Auditor verdict (VICTORY CONFIRMED, PASS, REJECTED)")
    p_audit.add_argument("--skip-tests", action="store_true", help="Skip test suite execution during audit certification")
    p_audit.add_argument("--workspace", "-w", type=Path, default=None, help="Target workspace path for audit certification")

    # rules (Issues #70 & #71)
    p_rules = subparsers.add_parser("rules", help="Audit, deduplicate, and harmonize agent rules")
    p_rules.add_argument("--dedup", action="store_true", help="Deduplicate workspace rules against global plugin")
    p_rules.add_argument("--lint", action="store_true", help="Scan workspace skills and personas for verbatim rule repetition")
    p_rules.add_argument("--dry-run", action="store_true", help="Simulate deduplicating rules without modifying disk")
    p_rules.add_argument("--workspace", "-w", type=Path, default=None, help="Target workspace path")
    p_rules.add_argument("--config-dir", type=Path, default=None, help="Target config directory")
    p_rules.add_argument("--json", action="store_true", help="Output in JSON format")

    # skills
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

    # agents
    p_agents = subparsers.add_parser("agents", help="List, prompt, inspect, validate, wipe, or rehydrate specialist roles")
    p_agents.add_argument("name", nargs="?", default=None, help="Role name to inspect, or action (prompt, validate, create, rehydrate, wipe, prune)")
    p_agents.add_argument("target_name", nargs="?", default=None, help="Target role name for prompt/create or file/name for validate/rehydrate")
    p_agents.add_argument("--task", type=str, default="", help="Task assignment for 'agents prompt <role>'")
    p_agents.add_argument("--scope-desc", type=str, default="", help="Owned scope description for 'agents prompt <role>'")
    p_agents.add_argument("--deliverables", type=str, default="", help="Expected deliverables for 'agents prompt <role>'")
    p_agents.add_argument("--pure-readonly", action="store_true", help="Recommend built-in TypeName='research' for pure read-only exploration")
    p_agents.add_argument("--allow-custom-agent-4x-quota", action="store_true", help="Deprecated opt-in to scaffold a custom .md agent (triggers 2.6-4x quota overhead; antigravity-cli#1890)")
    p_agents.add_argument("--wipe", "--prune", dest="wipe", action="store_true", help="Delete stale quota-burning custom .md agent files from workspace, global config, and plugin caches")
    p_agents.add_argument("--dry-run", action="store_true", help="Simulate wipe/prune cleanup without mutating disk")
    p_agents.add_argument("--config-dir", type=Path, default=None, help="Target configuration directory (default: ~/.gemini/config)")
    p_agents.add_argument("--sync", action="store_true", help="Deprecated custom .md sync check/no-op (0 custom .md agents shipped)")
    p_agents.add_argument("--workspace", "-w", nargs="?", const=True, default=None, help="Workspace path for --wipe or legacy --sync")
    p_agents.add_argument("--agents", type=str, default=None, help="Comma-separated list of agent/role names")
    p_agents.add_argument("--override", action="store_true", help="Force overwrite existing custom files when explicitly opted in")
    p_agents.add_argument("--no-dedup", action="store_true", help="Disable deduplication")
    p_agents.add_argument("--json", action="store_true", help="Output agents/roles in JSON format")
    p_agents.add_argument("--id", type=str, default=None, help="Conversation ID to rehydrate")
    p_agents.add_argument("--recent-hours", type=int, default=4, help="Recent hours window for subagent discovery")
    p_agents.add_argument("--brain-dir", type=Path, default=None, help="Custom brain directory path")
    p_agents.add_argument("--archetype", "-a", type=str, default=None, help="Role/archetype (architect, auditor, builder, coordinator, custodian, investigator, planner, reviewer, swarm_orchestrator)")
    p_agents.add_argument("--bundle", "-b", type=str, default=None, help="Capability bundle (read_only, verifier, builder, orchestrator, full)")
    p_agents.add_argument("--scope", type=str, choices=["project", "global"], default="project", help="Target scope (project or global)")
    p_agents.add_argument("--model", "-m", type=str, default="inherit", help="Model specification (default: inherit)")

    # subagents
    p_subagents = subparsers.add_parser(
        "subagents", help="List active subagents and context health gauge"
    )
    p_subagents.add_argument(
        "--json", action="store_true", help="Output subagents in JSON format"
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

    # status / info
    p_status = subparsers.add_parser("status", help="Print harness installation and health summary")
    p_status.add_argument("--json", action="store_true", help="Output status report in JSON format")
    p_status.add_argument("--widget", action="store_true", help="Render Generative UI <agent-embed> status board or CLI summary")
    p_status.add_argument("--surface", choices=["auto", "desktop", "cli"], default="auto", help="Target UX surface for --widget (default: auto)")
    p_status.add_argument("--artifact-dir", type=Path, default=None, help="Directory for rendered status_board.html artifact")
    p_status.add_argument("--write", action="store_true", help="Write rendered status_board.html file to --artifact-dir or .agents/artifacts")

    # remote
    p_remote = subparsers.add_parser(
        "remote", help="Remote agentic execution, script streaming & triage (ADR-027)"
    )
    p_remote_subs = p_remote.add_subparsers(dest="remote_cmd", help="Remote subcommands")

    # remote exec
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

    # remote script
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

    # remote triage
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

    # remote socket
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

    # auth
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

    # sync
    p_sync = subparsers.add_parser("sync", help="Synchronize telemetry with the central hub (bi-directional default)")
    p_sync.add_argument("--push", action="store_true", help="Push local unsynced telemetry to remote hub")
    p_sync.add_argument("--pull", action="store_true", help="Pull remote telemetry deltas into local database")
    p_sync.add_argument("--remote", "-r", type=str, default=None, help="Central telemetry hub endpoint URL")
    p_sync.add_argument("--db", type=str, default=None, help="Path to SQLite telemetry database")
    p_sync.add_argument("--interactive", "-i", action="store_true", help="Interactively confirm batch push")
    p_sync.add_argument("--review", action="store_true", help="Interactively review and select candidate sessions to push")
    p_sync.add_argument("--watch", action="store_true", help="Continuously watch and sync telemetry in the background")
    p_sync.add_argument("--interval", type=float, default=5.0, help="Poll interval in seconds for watch mode (default: 5.0)")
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

    ROLE_CHOICES = [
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
    ]

    # init
    p_init = subparsers.add_parser(
        "init", help="Initialize workspace with stack-tailored skills and tagged rules"
    )
    p_init.add_argument("path", nargs="?", default=None, help="Target workspace path (defaults to current directory)")
    p_init.add_argument(
        "--stack",
        "--lang",
        "-s",
        dest="stack",
        type=str,
        default=None,
        help="Language runtime preset (typescript, node, javascript, python, rust, go, systems, shell, audit, all)",
    )
    p_init.add_argument(
        "--role",
        "-r",
        type=str,
        choices=ROLE_CHOICES,
        default=None,
        help="Architectural role preset (backend, frontend, fullstack, cli, library, mobile, desktop_gui, media, audio, infra, re, cleanroom)",
    )
    p_init.add_argument(
        "--subproject",
        type=str,
        default=None,
        help="Relative path to subproject within workspace for targeted detection",
    )
    p_init.add_argument("--skills", type=str, default=None, help="Comma-separated list of skills to install")
    p_init.add_argument("--agents", type=str, nargs="?", const=True, default=None, help="Install agent definitions locally into workspace (.agents/agents)")
    p_init.add_argument("--override", action="store_true", help="Force overwrite existing files")
    p_init.add_argument("--no-dedup", action="store_true", help="Disable content-hash deduplication")
    p_init.add_argument("--dry-run", action="store_true", help="Simulate workspace initialization without modifications")
    p_init.add_argument("--config-dir", type=str, default=None, help="Optional custom configuration directory (overrides ~/.gemini/config)")
    p_init.add_argument("--yes", "-y", action="store_true", help="Non-interactive mode, apply defaults")
    p_init.add_argument("--json", action="store_true", help="Output result in JSON format")
    register_rea_flags(
        p_init,
        help_text="Initialize workspace with Reverse Engineer Anything (REA) support",
    )

    # harmonize
    p_harm = subparsers.add_parser(
        "harmonize", help="Harmonize legacy .agent/ directories and PSL-HARNESS rules into modern .agents/ structure"
    )
    p_harm.add_argument("path", nargs="?", default=None, help="Target workspace path (or 'test' subcommand)")
    p_harm.add_argument("test_path", nargs="?", default=None, help="Optional test workspace path when target is 'test'")
    p_harm.add_argument("--dry-run", action="store_true", help="Preview harmonization actions without modifying files")
    p_harm.add_argument("--apply", action="store_true", help="Apply harmonization mutations to disk")
    p_harm.add_argument("--yes", "-y", action="store_true", help="Apply mutations non-interactively without prompt")
    p_harm.add_argument("--json", action="store_true", help="Output harmonization report in JSON format")
    p_harm.add_argument("--prune-legacy", action="store_true", help="Safely remove or git-rm legacy .agent/ directory after successful migration")
    p_harm.add_argument("--clean-agent-dir", action="store_true", help="Alias for --prune-legacy")
    p_harm.add_argument("--backup", action="store_true", default=True, help="Create compressed archive of legacy .agent/ before pruning (default: true)")
    p_harm.add_argument("--no-backup", action="store_true", help="Disable archival before pruning")
    p_harm.add_argument("--backup-dir", "--archive-dir", dest="backup_dir", type=Path, default=None, help="Destination directory for backup archive (default: <workspace>/.agents/archive/)")
    p_harm.add_argument("--stack", "--lang", dest="stack", type=str, default=None, help="Provision stack skills immediately following harmonization")
    p_harm.add_argument("--role", "-r", type=str, choices=ROLE_CHOICES, default=None, help="Architectural role preset for provisioned skills")
    p_harm.add_argument("--subproject", type=str, default=None, help="Target specific subproject within monorepo")
    p_harm.add_argument("--skills", type=str, default=None, help="Comma-separated list of explicit modular skills to install")

    # onboard
    p_onboard = subparsers.add_parser(
        "onboard", help="Unified workspace onboarding with topology probing, harmonization, skills, and PR delivery"
    )
    p_onboard.add_argument("path", nargs="?", default=None, help="Target workspace path (defaults to current directory)")
    p_onboard.add_argument(
        "--lang",
        "--stack",
        "-s",
        dest="lang",
        type=str,
        default=None,
        help="Language runtime preset (typescript, node, javascript, python, rust, go, systems, shell, auto)",
    )
    p_onboard.add_argument(
        "--role",
        "-r",
        type=str,
        choices=ROLE_CHOICES,
        default=None,
        help="Architectural role preset (backend, frontend, fullstack, cli, library, mobile, desktop_gui, media, audio, infra, re, cleanroom)",
    )
    p_onboard.add_argument(
        "--subproject",
        type=str,
        default=None,
        help="Subproject path for localized monorepo onboarding",
    )
    p_onboard.add_argument(
        "--skills",
        type=str,
        default=None,
        help="Comma-separated list of explicit skills to provision (overrides preset inference)",
    )
    p_onboard.add_argument(
        "--upstream-remote",
        type=str,
        default=None,
        help="Explicit upstream canonical remote name (e.g. upstream, canonical)",
    )
    p_onboard.add_argument(
        "--base-branch",
        type=str,
        default=None,
        help="Explicit base branch to target (default: auto-detected default/active branch)",
    )
    p_onboard.add_argument(
        "--prune-legacy",
        action="store_true",
        default=True,
        help="Prune legacy .agent/ directory after harmonization (default: True)",
    )
    p_onboard.add_argument(
        "--no-prune",
        action="store_true",
        dest="no_prune",
        help="Disable pruning of legacy .agent/ directory",
    )
    p_onboard.add_argument(
        "--create-branch",
        nargs="?",
        const="chore/agyis-harness-onboarding",
        default=None,
        help="Create and checkout dedicated onboarding branch (default: chore/agyis-harness-onboarding)",
    )
    p_onboard.add_argument(
        "--allow-dirty",
        action="store_true",
        default=False,
        help="Proceed with onboarding even if git working tree has uncommitted modifications",
    )
    p_onboard.add_argument(
        "--purge-caches",
        action="store_true",
        default=True,
        help="Purge build caches (.next/, .turbo/) before verification (default: True)",
    )
    p_onboard.add_argument(
        "--no-cache-purge",
        action="store_true",
        dest="no_cache_purge",
        help="Disable automatic build cache purging",
    )
    p_onboard.add_argument(
        "--config-dir",
        type=str,
        default=None,
        help="Optional custom configuration directory (overrides ~/.gemini/config)",
    )
    p_onboard.add_argument(
        "--pr",
        "--open-pr",
        "--create-pr",
        dest="pr",
        action="store_true",
        help="Open GitHub Pull Request using 'gh pr create' upon verification",
    )
    p_onboard.add_argument(
        "--verify",
        action="store_true",
        help="Run project native verification checks before commit or PR creation",
    )
    p_onboard.add_argument(
        "--no-verify",
        dest="no_verify",
        action="store_true",
        help="Skip automatic verification checks during --pr onboarding",
    )
    p_onboard.add_argument(
        "--commit",
        action="store_true",
        help="Create an atomic git commit for onboarded files",
    )
    p_onboard.add_argument(
        "--ensure-project",
        action="store_true",
        default=False,
        help="Ensure the workspace is registered in <config_dir>/projects/*.json for Antigravity desktop discovery",
    )
    p_onboard.add_argument(
        "--update-project",
        action="store_true",
        default=False,
        help="Update existing Antigravity project registry metadata (implies --ensure-project)",
    )
    p_onboard.add_argument(
        "--diagnose",
        action="store_true",
        default=False,
        help="Collect onboarding diagnostics (version, runtime, doctor checks, topology, test manifest) without mutating workspace",
    )
    p_onboard.add_argument(
        "--report",
        action="store_true",
        default=False,
        help="Generate visibility-aware redacted GitHub issue report preview (dry-run by default)",
    )
    p_onboard.add_argument(
        "--visibility",
        choices=["private", "oss"],
        default=None,
        help="Explicit repository visibility tier (default: auto-detect via gh repo view, fail-closed to private)",
    )
    p_onboard.add_argument(
        "--mre",
        action="store_true",
        default=False,
        help="Synthesize standalone tempfile.TemporaryDirectory() MRE snippet in --report",
    )
    p_onboard.add_argument(
        "--submit-issue",
        action="store_true",
        default=False,
        help="Submit redacted onboarding issue via 'gh issue create' when preflight shield passes",
    )
    p_onboard.add_argument(
        "--issue-title",
        type=str,
        default=None,
        help="Custom GitHub issue title for --report / --submit-issue",
    )
    p_onboard.add_argument(
        "--target-repo",
        type=str,
        default="kuasha420/agyis-harness",
        help="Target GitHub repository for --report / --submit-issue (default: kuasha420/agyis-harness)",
    )
    p_onboard.add_argument(
        "--widget",
        action="store_true",
        default=False,
        help="Render Onboarding Preflight Generative UI widget (or CLI fallback)",
    )
    p_onboard.add_argument(
        "--surface",
        choices=["auto", "desktop", "cli"],
        default="auto",
        help="Target UX surface for --widget output (default: auto)",
    )
    p_onboard.add_argument(
        "--artifact-dir",
        type=Path,
        default=None,
        help="Directory to write rendered onboard_preflight.html widget artifact",
    )
    p_onboard.add_argument(
        "--refresh",
        "--maintenance",
        dest="refresh",
        action="store_true",
        default=False,
        help="Re-run onboarding in maintenance/refresh mode with compact diff-only output when unchanged",
    )
    p_onboard.add_argument(
        "--last-failure-trace",
        type=str,
        default=None,
        help="Optional failure trace or stderr tail to attach to --report / --diagnose",
    )
    p_onboard.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview all onboarding actions without filesystem or remote mutation",
    )
    p_onboard.add_argument(
        "--json",
        action="store_true",
        help="Output structured JSON summary",
    )
    register_rea_flags(
        p_onboard,
        help_text="Onboard repository with Reverse Engineer Anything (REA) support",
    )

    # install
    p_install = subparsers.add_parser(
        "install", help="Install Agyis harness globally as Google Antigravity plugin or initialize workspace"
    )
    p_install.add_argument("--global", "-g", dest="global_install", action="store_true", help="Install globally into user plugins directory (frozen wheel from source checkout, copy mode from wheel)")
    p_install.add_argument("--bin-dir", type=Path, default=None, help="Custom binary directory for standalone CLI executable")
    p_install.add_argument("--copy", action="store_true", help="Install via copy mode (default in packaged wheel installs)")
    p_install.add_argument("--symlink", action="store_true", help="Install via symlink mode (default in source checkouts)")
    p_install.add_argument("--wheel", action="store_true", help="Build and install frozen release wheel via uv build (source checkout only)")
    p_install.add_argument("--dry-run", action="store_true", help="Simulate installation without writing to disk")
    p_install.add_argument("--no-restart", action="store_true", help="Do not restart agyis-sync.service after upgrading the live plugin")
    p_install.add_argument("--all-surfaces", action="store_true", help="Sync all Antigravity surfaces to canonical config")
    p_install.add_argument("--target", type=Path, default=None, help="Custom target installation directory")
    p_install.add_argument("--workspace", "-w", nargs="?", const=True, default=None, help="Initialize workspace project instead of global plugin")
    p_install.add_argument(
        "--stack",
        "--lang",
        "-s",
        dest="stack",
        type=str,
        default=None,
        help="Language runtime preset for workspace (typescript, node, javascript, python, rust, go, systems, shell, audit, all)",
    )
    p_install.add_argument(
        "--role",
        "-r",
        type=str,
        choices=ROLE_CHOICES,
        default=None,
        help="Architectural role preset for workspace (backend, frontend, fullstack, cli, library, mobile, desktop_gui, media, audio, infra, re, cleanroom)",
    )
    p_install.add_argument(
        "--subproject",
        type=str,
        default=None,
        help="Relative path to subproject within workspace for targeted detection",
    )
    p_install.add_argument("--skills", type=str, default=None, help="Comma-separated list of skills for workspace")
    p_install.add_argument("--agents", type=str, nargs="?", const=True, default=None, help="Include agent definitions in workspace (.agents/agents)")
    p_install.add_argument("--override", action="store_true", help="Force overwrite existing workspace files")
    p_install.add_argument("--no-dedup", action="store_true", help="Disable content deduplication for workspace")
    p_install.add_argument("--json", action="store_true", help="Output result in JSON format")
    register_rea_flags(
        p_install,
        help_text="Install global plugins with Reverse Engineer Anything (REA) MCP wiring",
    )

    # uninstall
    p_uninstall = subparsers.add_parser(
        "uninstall", help="Uninstall Agyis harness global plugin"
    )
    p_uninstall.add_argument("--bin-dir", type=Path, default=None, help="Custom binary directory for standalone CLI executable")
    p_uninstall.add_argument("--dry-run", action="store_true", help="Simulate uninstallation without removing files")
    p_uninstall.add_argument("--target", type=Path, default=None, help="Custom target installation directory")
    p_uninstall.add_argument("--json", action="store_true", help="Output result in JSON format")

    # verify
    p_verify = subparsers.add_parser(
        "verify",
        help="Verify cleanroom specifications and reconstruction manifest (ADR-028)",
        description="Verify cleanroom specifications and reconstruction manifest against formal obligations.",
    )
    p_verify.add_argument(
        "--spec",
        action="store_true",
        help="Verify cleanroom specifications in docs/specs/**",
    )
    p_verify.add_argument(
        "--scaffold",
        action="store_true",
        help="Scaffold a typed .agents/ledger/obligation_ledger.json adhering to REA 6.9.0 schema",
    )
    p_verify.add_argument(
        "--anti-synthetic",
        action="store_true",
        help="Verify test suites against anti-synthetic AST smells (SM001-SM005) and diff assertion evasion (SM006)",
    )
    p_verify.add_argument(
        "--workspace",
        "-w",
        type=Path,
        default=None,
        help="Target workspace root path (default: current working directory)",
    )
    p_verify.add_argument(
        "--json",
        action="store_true",
        help="Output verification report in JSON format",
    )
