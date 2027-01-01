# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Operational CLI subparser registrations for Agyis harness."""

from __future__ import annotations

import argparse
from pathlib import Path

from harness.cli_parsers_crosstalk import register_crosstalk_parser
from harness.cli_parsers_ops_ext import (
    register_checkpoint_parser,
    register_clean_parser,
    register_cockpit_parser,
)
from harness.cli_parsers_project import register_project_parser
from harness.cli_parsers_regent import register_regent_parser


def _register_gui_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'gui' subparser."""
    p_gui = subparsers.add_parser(
        "gui",
        help="Launch standalone Trajectory Playback server (:40624) or stdio MCP App (--mcp)",
        description="Standalone localhost Trajectory Playback server (:40624) and Antigravity stdio MCP App",
    )
    p_gui.add_argument(
        "--server",
        action="store_true",
        help="Start standalone Trajectory HTTP API playback server (default mode)",
    )
    p_gui.add_argument(
        "--server-port",
        type=int,
        default=40624,
        help="Port for Trajectory HTTP API server (default: 40624)",
    )
    p_gui.add_argument(
        "--mcp",
        action="store_true",
        help="Run zero-dependency stdio MCP App server for Antigravity 2.40.0+ HUD",
    )
    p_gui.add_argument(
        "--watchtower",
        action="store_true",
        help="Run Watchtower v2 server mode, or emit live watchtower.v2 JSON state with --json",
    )
    p_gui.add_argument(
        "--gemma-brief",
        action="store_true",
        help="Generate a $0-cost personalized Watchtower fleet brief (Local Gemma LiteRT / local LLM / opt-in gemini_api / heuristic)",
    )
    p_gui.add_argument(
        "--backend",
        choices=["auto", "litert", "local_openai", "gemini_api", "heuristic"],
        default="auto",
        help="Backend for --gemma-brief (default: auto; gemini_api is opt-in Google AI Studio Free Tier Gemma 4)",
    )
    p_gui.add_argument(
        "--model",
        type=str,
        default=None,
        help="Optional model override for --gemma-brief (e.g. gemma-4-26b-a4b-it or gemma-4-31b-it with --backend gemini_api)",
    )
    p_gui.add_argument(
        "--watchtower-service",
        choices=["install", "remove", "uninstall", "status", "start", "stop", "restart"],
        default=None,
        help="Manage opt-in agyis-watchtower.service user systemd unit",
    )
    p_gui.add_argument(
        "--brain-dir",
        type=Path,
        default=None,
        help="Override Antigravity brain directory for --mcp mode",
    )
    p_gui.add_argument(
        "--mcp-dev-html",
        type=Path,
        default=None,
        help="Override mcp_app_hud.html path for --mcp live development",
    )
    p_gui.add_argument(
        "--json",
        action="store_true",
        help="Output result in JSON format",
    )
    p_gui.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Print verbose diagnostics to stderr",
    )


def _register_release_notes_subparser(release_subparsers: argparse._SubParsersAction) -> None:
    """Register the nested 'release notes' subparser."""
    p_rel_notes = release_subparsers.add_parser(
        "notes",
        help="Generate conventional release notes from git commits and PR references",
        description="Conventional Release Notes Generator & GitHub Release Synchronizer",
    )
    p_rel_notes.add_argument(
        "--tag",
        type=str,
        default=None,
        help="Target release tag or ref (default: HEAD or latest tag)",
    )
    p_rel_notes.add_argument(
        "--base",
        type=str,
        default=None,
        help="Base release tag or ref to compare against (default: auto-detected predecessor tag)",
    )
    p_rel_notes.add_argument(
        "--rev",
        type=str,
        default=None,
        help="Target git revision to inspect (defaults to --tag if valid ref, else HEAD)",
    )
    p_rel_notes.add_argument(
        "--output", "-o",
        type=str,
        default=None,
        help="Output markdown file path",
    )
    p_rel_notes.add_argument(
        "--gh-release",
        type=str,
        default=None,
        help="Create or edit GitHub release using gh CLI",
    )
    p_rel_notes.add_argument(
        "--title",
        type=str,
        default=None,
        help="GitHub release title override when syncing via --gh-release",
    )
    rel_pre_group = p_rel_notes.add_mutually_exclusive_group()
    rel_pre_group.add_argument(
        "--prerelease",
        dest="prerelease",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Mark GitHub release as prerelease when syncing via --gh-release",
    )
    rel_pre_group.add_argument(
        "--no-prerelease",
        dest="prerelease",
        action="store_false",
        default=argparse.SUPPRESS,
        help="Mark GitHub release as stable (non-prerelease) when syncing via --gh-release",
    )
    p_rel_notes.set_defaults(prerelease=None)
    p_rel_notes.add_argument(
        "--workspace", "-w",
        type=Path,
        default=argparse.SUPPRESS,
        help="Path to git repository workspace (default: current directory)",
    )
    p_rel_notes.add_argument(
        "--repo-url",
        type=str,
        default=None,
        help="GitHub repository URL override for changelog compare links",
    )
    p_rel_notes.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Output release notes and structured categories in JSON format",
    )


def _register_changelog_subparser(release_subparsers: argparse._SubParsersAction) -> None:
    """Register the nested 'release changelog' subparser."""
    p_rel_changelog = release_subparsers.add_parser(
        "changelog",
        help="Generate, update, or backfill Keep-a-Changelog entries in CHANGELOG.md",
        description="Native Keep-a-Changelog Generator & Idempotent CHANGELOG.md Manager",
    )
    p_rel_changelog.add_argument(
        "--tag",
        "--version",
        dest="tag",
        type=str,
        default=None,
        help="Target release tag or version (default: Unreleased)",
    )
    p_rel_changelog.add_argument(
        "--base",
        type=str,
        default=None,
        help="Base release tag or ref to compare against (default: latest/predecessor tag)",
    )
    p_rel_changelog.add_argument(
        "--rev",
        type=str,
        default=None,
        help="Target git revision to inspect (defaults to --tag if valid ref, else HEAD)",
    )
    p_rel_changelog.add_argument(
        "--date",
        type=str,
        default=None,
        help="Release date override in YYYY-MM-DD format (default: git tag date or today UTC)",
    )
    p_rel_changelog.add_argument(
        "--file", "-f",
        type=Path,
        default=Path("CHANGELOG.md"),
        help="Target changelog file path (default: CHANGELOG.md)",
    )
    p_rel_changelog.add_argument(
        "--write",
        action="store_true",
        help="Write/upsert the generated changelog into --file",
    )
    p_rel_changelog.add_argument(
        "--backfill",
        action="store_true",
        help="Backfill missing SemVer release tags plus [Unreleased] into --file",
    )
    p_rel_changelog.add_argument(
        "--style",
        choices=["canonical", "keepachangelog"],
        default="canonical",
        help="Section heading style (default: canonical)",
    )
    p_rel_changelog.add_argument(
        "--workspace", "-w",
        type=Path,
        default=argparse.SUPPRESS,
        help="Path to git repository workspace (default: current directory)",
    )
    p_rel_changelog.add_argument(
        "--repo-url",
        type=str,
        default=None,
        help="GitHub repository URL override for compare reference links",
    )
    p_rel_changelog.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Output structured changelog result in JSON format",
    )


def _register_release_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'release' subparser and its subcommands."""
    p_release = subparsers.add_parser(
        "release",
        help="Unified release automation: SemVer bump, parity check, notes, and changelog",
        description="Atomic Release Version Bump, Parity Check, Release Notes & Changelog Controller (bump, check, notes, changelog)",
    )
    p_release.add_argument("--workspace", "-w", type=Path, default=None, help="Path to repository workspace (default: current directory)")
    p_release.add_argument("--json", action="store_true", help="Output structured result in JSON format")
    release_subparsers = p_release.add_subparsers(
        dest="release_action",
        title="actions",
        description="Release automation commands (bump, check, notes, changelog)",
    )

    p_rel_bump = release_subparsers.add_parser(
        "bump",
        help="Plan or apply an atomic SemVer release bump across manifests, changelog, OG card, website, and docs",
    )
    p_rel_bump.add_argument("version", type=str, help="Target SemVer release version (e.g., 1.1.1 or v1.1.1)")
    rel_mode_group = p_rel_bump.add_mutually_exclusive_group()
    rel_mode_group.add_argument("--dry-run", action="store_true", help="Preview planned release mutations without modifying disk (default)")
    rel_mode_group.add_argument("--apply", action="store_true", help="Atomically write planned release changes and run toolchain actions")
    p_rel_bump.add_argument("--skip-og", action="store_true", help="Skip OG SVG edit and rsvg-convert/magick raster recomposition")
    p_rel_bump.add_argument("--skip-lock", action="store_true", help="Skip running 'uv lock' during --apply")
    p_rel_bump.add_argument("--skip-changelog", action="store_true", help="Skip CHANGELOG.md upsert")
    p_rel_bump.add_argument("--date", type=str, default=None, help="Release date override in YYYY-MM-DD format (default: today UTC)")
    p_rel_bump.add_argument("--repo-url", type=str, default=None, help="GitHub repository URL override for changelog compare links")
    p_rel_bump.add_argument("--workspace", "-w", type=Path, default=argparse.SUPPRESS, help="Path to repository workspace")
    p_rel_bump.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Output structured bump result in JSON format")

    p_rel_check = release_subparsers.add_parser(
        "check",
        help="Verify release version parity across manifests, uv.lock, OG SVG, CHANGELOG, docs, and website",
    )
    p_rel_check.add_argument("--version", type=str, default=None, help="Expected SemVer release version to verify against")
    p_rel_check.add_argument("--workspace", "-w", type=Path, default=argparse.SUPPRESS, help="Path to repository workspace")
    p_rel_check.add_argument("--include-site", action="store_true", help="Include all website/**/*.html routes in parity verification")
    p_rel_check.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Output parity verification report in JSON format")

    _register_release_notes_subparser(release_subparsers)
    _register_changelog_subparser(release_subparsers)


def _register_summarize_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'summarize' subparser."""
    p_summarize = subparsers.add_parser(
        "summarize",
        help="Summarize conversation checkpoints and step ranges with selective hydration",
        description="Ranged Streaming Checkpoint & Step Summarizer (/summarize)",
    )
    p_summarize.add_argument("conversation_id", nargs="?", default=None, help="Target conversation ID, .db, .jsonl, or .pb path")
    p_summarize.add_argument("--cid", "--conversation-id", dest="cid", type=str, default=None, help="Target conversation ID, .db, .jsonl, or .pb path")
    p_summarize.add_argument("--range", type=str, default=None, help="Inclusive step index range (e.g., 5..20, 10:, ..15, 7)")
    p_summarize.add_argument("--checkpoint", type=str, default="all", help="Checkpoint epoch selector: all (default), latest, or 0-based index")
    p_summarize.add_argument("--format", choices=["summary", "timeline", "brief"], default="summary", help="Output density format (default: summary)")
    p_summarize.add_argument("--max-chars", type=int, default=4000, help="Hard character ceiling for summary output (default: 4000)")
    p_summarize.add_argument("--surface", choices=["auto", "desktop", "cli"], default="auto", help="UX surface adaptation mode (default: auto)")
    p_summarize.add_argument("--widget", action="store_true", help="Render Generative UI <agent-embed> card (Desktop) or CLI fallback")
    p_summarize.add_argument("--artifact-dir", type=Path, default=None, help="Directory for rendered HTML widget artifact")
    p_summarize.add_argument("--write", action="store_true", help="Write widget HTML artifact to --artifact-dir or .agents/artifacts/")
    p_summarize.add_argument("--redact", action="store_true", help="Redact secrets, tokens, and user/workspace paths")
    p_summarize.add_argument("--strict", action="store_true", help="Apply strict cross-project redaction")
    p_summarize.add_argument("--tokens", action="store_true", help="Include Fleet Token-ROI & prompt-cache audit section")
    p_summarize.add_argument("--workspace", "-w", type=Path, default=None, help="Workspace root override")
    p_summarize.add_argument("--config-dir", type=Path, default=None, help="Optional configuration directory override")
    p_summarize.add_argument("--db-dir", type=Path, default=None, help="Optional conversations DB directory override")
    p_summarize.add_argument("--brain-dir", type=Path, default=None, help="Optional brain directory override")
    p_summarize.add_argument("--json", action="store_true", help="Output structured summary result in JSON format")


def _register_re_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 're' subparser."""
    p_re = subparsers.add_parser(
        "re",
        add_help=False,
        help="Cleanroom reverse engineering & dirty-room toolsuite (ADR-028, PSL-RE-001)",
        description="Unified RE pipeline, sub-2s Ghidra project acceleration, and dirtyroom governance",
    )
    p_re.add_argument("re_args", nargs=argparse.REMAINDER, help="Arguments passed to 'agyis re'")


def _register_ext_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'ext' subparser."""
    p_ext = subparsers.add_parser(
        "ext",
        add_help=False,
        help="Workspace CLI command extensions (ADR-034)",
        description="Run, list, or scaffold project-specific CLI extension commands",
    )
    p_ext.add_argument("ext_args", nargs=argparse.REMAINDER, help="Arguments passed to 'agyis ext'")


def _register_automation_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'automation' subparser for disabled-by-default sidecar.json templates."""
    p_auto = subparsers.add_parser("automation", help="List, scaffold, or validate disabled-by-default scheduled automations")
    auto_sub = p_auto.add_subparsers(dest="automation_action", help="Automation action")
    p_list = auto_sub.add_parser("list", help="List built-in automation templates")
    p_list.add_argument("--json", action="store_true", help="Output JSON")
    p_scaf = auto_sub.add_parser("scaffold", help="Scaffold sidecar.json DISABLED (never enables)")
    p_scaf.add_argument("template", help="Template name (telemetry-sync, dirtyroom-hygiene, cleanroom-verify, or all)")
    p_scaf.add_argument("--config-dir", type=Path, default=None, help="Override config directory")
    p_scaf.add_argument("--workspace", "-w", type=Path, default=None, help="Workspace path")
    p_scaf.add_argument("--tz", type=str, default=None, help="IANA timezone override")
    p_scaf.add_argument("--cron", type=str, default=None, help="5-field cron override")
    p_scaf.add_argument("--overwrite", action="store_true", help="Overwrite existing sidecar.json")
    p_scaf.add_argument("--dry-run", action="store_true", help="Preview without writing")
    p_scaf.add_argument("--json", action="store_true", help="Output JSON")
    p_val = auto_sub.add_parser("validate", help="Validate sidecar.json schema and permission grants")
    p_val.add_argument("path", nargs="?", default=None, help="Optional sidecar.json path")
    p_val.add_argument("--config-dir", type=Path, default=None, help="Override config directory")
    p_val.add_argument("--json", action="store_true", help="Output JSON")


def _register_workflow_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the 'workflow' subparser for run_workflow templates and barrier manifests."""
    p_wf = subparsers.add_parser("workflow", help="List, render, inspect, or validate run_workflow templates and manifests")
    wf_sub = p_wf.add_subparsers(dest="workflow_command", help="Workflow action")
    p_wlist = wf_sub.add_parser("list", help="List built-in workflow templates")
    p_wlist.add_argument("--json", action="store_true", help="Output JSON")
    p_wren = wf_sub.add_parser("render", help="Render a .py.tmpl workflow script")
    p_wren.add_argument("name", help="Template name")
    p_wren.add_argument("--out", type=Path, default=None, help="Output file path")
    p_wren.add_argument("--json", action="store_true", help="Output JSON")
    p_wstat = wf_sub.add_parser("status", help="Inspect .agents/teamwork/manifest.json barrier status")
    p_wstat.add_argument("--workspace", "-w", type=Path, default=None, help="Workspace path")
    p_wstat.add_argument("--json", action="store_true", help="Output JSON")
    p_wval = wf_sub.add_parser("validate-manifest", help="Validate task DAG and disjoint ownership in manifest.json")
    p_wval.add_argument("path", nargs="?", default=None, help="Optional manifest.json path")
    p_wval.add_argument("--workspace", "-w", type=Path, default=None, help="Workspace path")
    p_wval.add_argument("--json", action="store_true", help="Output JSON")


def register_ops_parsers(subparsers: argparse._SubParsersAction) -> None:
    """Register GUI, release, checkpoint, cockpit, clean, project, crosstalk, automation, workflow, RE, and extension subparsers."""
    _register_gui_parser(subparsers)
    _register_release_parser(subparsers)
    register_checkpoint_parser(subparsers)
    register_cockpit_parser(subparsers)
    register_clean_parser(subparsers)
    register_project_parser(subparsers)
    register_crosstalk_parser(subparsers)
    _register_summarize_parser(subparsers)
    _register_automation_parser(subparsers)
    _register_workflow_parser(subparsers)
    register_regent_parser(subparsers)
    _register_re_parser(subparsers)
    _register_ext_parser(subparsers)
