# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Workspace lifecycle CLI subparser registrations (init, harmonize, onboard, install, uninstall, verify)."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Sequence

from harness.runtime.tool_checks_common import register_rea_flags


def register_init_parser(
    subparsers: argparse._SubParsersAction,
    role_choices: Sequence[str],
) -> None:
    """Register the 'init' subparser."""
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
        choices=role_choices,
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


def register_harmonize_parser(
    subparsers: argparse._SubParsersAction,
    role_choices: Sequence[str],
) -> None:
    """Register the 'harmonize' subparser."""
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
    p_harm.add_argument("--role", "-r", type=str, choices=role_choices, default=None, help="Architectural role preset for provisioned skills")
    p_harm.add_argument("--subproject", type=str, default=None, help="Target specific subproject within monorepo")
    p_harm.add_argument("--skills", type=str, default=None, help="Comma-separated list of explicit modular skills to install")


def _add_onboard_workspace_flags(
    p_onboard: argparse.ArgumentParser,
    role_choices: Sequence[str],
) -> None:
    """Add workspace targeting, stack/role preset, and git branch flags to 'onboard'."""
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
        choices=role_choices,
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


def _add_onboard_delivery_flags(p_onboard: argparse.ArgumentParser) -> None:
    """Add PR, verification, project registration, and issue reporting flags to 'onboard'."""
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


def _add_onboard_output_flags(p_onboard: argparse.ArgumentParser) -> None:
    """Add widget, refresh, output, and REA flags to 'onboard'."""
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


def register_onboard_parser(
    subparsers: argparse._SubParsersAction,
    role_choices: Sequence[str],
) -> None:
    """Register the 'onboard' subparser."""
    p_onboard = subparsers.add_parser(
        "onboard", help="Unified workspace onboarding with topology probing, harmonization, skills, and PR delivery"
    )
    _add_onboard_workspace_flags(p_onboard, role_choices)
    _add_onboard_delivery_flags(p_onboard)
    _add_onboard_output_flags(p_onboard)


def register_install_parser(
    subparsers: argparse._SubParsersAction,
    role_choices: Sequence[str],
) -> None:
    """Register the 'install' subparser."""
    p_install = subparsers.add_parser(
        "install", help="Install Agyis harness globally as Google Antigravity plugin or initialize workspace"
    )
    p_install.add_argument("--global", "-g", dest="global_install", action="store_true", help="Install globally into user plugins directory (frozen wheel from source checkout, copy mode from wheel)")
    p_install.add_argument("--bin-dir", type=Path, default=None, help="Custom binary directory for standalone CLI executable")
    p_install.add_argument("--copy", action="store_true", help="Install via copy mode (default in packaged wheel installs)")
    p_install.add_argument("--symlink", action="store_true", help="Install via symlink mode (default in source checkouts)")
    p_install.add_argument("--source-dir", type=Path, default=None, help="Explicit agyis-harness source checkout path (for --symlink from packaged wheel)")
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
        choices=role_choices,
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


def register_uninstall_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'uninstall' subparser."""
    p_uninstall = subparsers.add_parser(
        "uninstall", help="Uninstall Agyis harness global plugin"
    )
    p_uninstall.add_argument("--bin-dir", type=Path, default=None, help="Custom binary directory for standalone CLI executable")
    p_uninstall.add_argument("--dry-run", action="store_true", help="Simulate uninstallation without removing files")
    p_uninstall.add_argument("--target", type=Path, default=None, help="Custom target installation directory")
    p_uninstall.add_argument("--json", action="store_true", help="Output result in JSON format")


def register_verify_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'verify' subparser."""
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
        "--sync",
        action="store_true",
        help="Promote cleanroom docs/specs/** and fixtures into a validated REA 6.9.0 obligation ledger",
    )
    p_verify.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview --sync ledger promotion without writing to disk",
    )
    p_verify.add_argument(
        "--fixtures-dir",
        type=Path,
        default=None,
        help="Optional golden fixtures directory for --sync (default: <workspace>/tests/fixtures if present)",
    )
    p_verify.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output path for --sync (default: <workspace>/.agents/ledger/obligation_ledger.json)",
    )
    p_verify.add_argument(
        "--scaffold",
        action="store_true",
        help="Scaffold a typed .agents/ledger/obligation_ledger.json adhering to REA 6.9.0 schema",
    )
    p_verify.add_argument(
        "--ci-static",
        action="store_true",
        help="Run bundled static governance gates (spec, agents validate, rules lint, AFF + cached test smells, optional --include-site) in one process",
    )
    p_verify.add_argument(
        "--include-site",
        action="store_true",
        help="Include website SSOT sync-check when running --ci-static",
    )
    p_verify.add_argument(
        "--anti-synthetic",
        action="store_true",
        help="Verify test suites against anti-synthetic AST smells (SM001-SM005) and diff assertion evasion (SM006)",
    )
    p_verify.add_argument(
        "--test-path",
        type=Path,
        default=None,
        metavar="PATH",
        help="Target directory or specific test file to audit with --anti-synthetic",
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


def register_upgrade_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'upgrade' subparser."""
    p_upg = subparsers.add_parser(
        "upgrade",
        help="Self-upgrade Agyis harness from verified GitHub releases or clean dev checkouts",
        description="Channel-aware self-upgrade with SHA256SUMS verification, dev symlink guard, and cloned plugin updates.",
    )
    p_upg.add_argument(
        "--check",
        action="store_true",
        help="Check for available updates without installing or pulling",
    )
    p_upg.add_argument(
        "--channel",
        choices=["auto", "stable", "rc", "dev"],
        default="auto",
        help="Release channel to track (default: auto)",
    )
    p_upg.add_argument(
        "--version",
        type=str,
        default=None,
        help="Explicit release version or tag to install (e.g., 2.0.0 or v2.0.0-rc1)",
    )
    p_upg.add_argument(
        "--plugins",
        action="store_true",
        help="Also audit or fast-forward pull clean git-cloned plugins under ~/.gemini/config/plugins/*",
    )
    p_upg.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview planned upgrade actions without mutating disk",
    )
    p_upg.add_argument(
        "--no-restart",
        action="store_true",
        help="Do not restart agyis-sync.service after upgrading",
    )
    p_upg.add_argument(
        "--auto",
        action="store_true",
        help="Non-interactive auto-upgrade mode (skips if active session < 600s or dirty dev checkout)",
    )
    p_upg.add_argument(
        "--rollback",
        action="store_true",
        help="Roll back to the most recent prior known-good version or git ref in upgrade_history.json",
    )
    p_upg.add_argument(
        "--service",
        choices=["install", "status", "start", "stop", "restart", "uninstall"],
        default=None,
        help="Manage opt-in daily background upgrade systemd user timer",
    )
    p_upg.add_argument(
        "--json",
        action="store_true",
        help="Output upgrade result in JSON format",
    )
