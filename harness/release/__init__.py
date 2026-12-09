# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Harness Release Automation & Changelog Generation.

Note: ``sync_check`` and ``sync_check_site`` are intentionally omitted from
eager package imports to preserve the acyclic dependency graph (``sync_check``
imports ``cli_parsers_*``, ``subagents``, and ``skills``).
"""

from __future__ import annotations

from harness.release.release_notes import (
    CATEGORY_BREAKING,
    CATEGORY_DOCS,
    CATEGORY_FEATURES,
    CATEGORY_FIXES,
    CATEGORY_MAINTENANCE,
    CONVENTIONAL_COMMIT_REGEX,
    CommitInfo,
    DEFAULT_REPO_URL,
    ISSUE_EXTRACTION_REGEX,
    ReleaseNotesResult,
    SECTION_ORDER,
    TYPE_TO_CATEGORY,
    categorize_commits,
    collect_breaking_commits,
    collect_release_notes,
    extract_issue_references,
    find_previous_tag,
    format_markdown,
    format_section_bullets,
    generate_release_notes,
    get_repo_remote_url,
    get_tag_date,
    list_release_tags,
    parse_commit_record,
    parse_commits,
    parse_semver_tag,
    resolve_git_ref,
    sync_github_release,
)
from harness.release.changelog import (
    ChangelogResult,
    DEFAULT_CHANGELOG_PREAMBLE,
    KEEPACHANGELOG_MAP,
    KEEPACHANGELOG_ORDER,
    backfill_changelog,
    build_compare_url,
    format_changelog_section,
    generate_changelog,
    normalize_changelog_version,
    parse_changelog_document,
    upsert_changelog_document,
)
from harness.release.release_bump import (
    EXCLUDED_RELEASE_PATHS,
    ReleaseActionStatus,
    ReleaseBumpPlan,
    ReleaseBumpResult,
    ReleaseFileEdit,
    apply_release_bump,
    check_release_parity,
    format_release_bump_report,
    format_release_check_report,
    normalize_release_version,
    plan_release_bump,
)

__all__ = [
    "CATEGORY_BREAKING",
    "CATEGORY_DOCS",
    "CATEGORY_FEATURES",
    "CATEGORY_FIXES",
    "CATEGORY_MAINTENANCE",
    "CONVENTIONAL_COMMIT_REGEX",
    "CommitInfo",
    "DEFAULT_REPO_URL",
    "ISSUE_EXTRACTION_REGEX",
    "ReleaseNotesResult",
    "SECTION_ORDER",
    "TYPE_TO_CATEGORY",
    "categorize_commits",
    "collect_breaking_commits",
    "collect_release_notes",
    "extract_issue_references",
    "find_previous_tag",
    "format_markdown",
    "format_section_bullets",
    "generate_release_notes",
    "get_repo_remote_url",
    "get_tag_date",
    "list_release_tags",
    "parse_commit_record",
    "parse_commits",
    "parse_semver_tag",
    "resolve_git_ref",
    "sync_github_release",
    "ChangelogResult",
    "DEFAULT_CHANGELOG_PREAMBLE",
    "KEEPACHANGELOG_MAP",
    "KEEPACHANGELOG_ORDER",
    "backfill_changelog",
    "build_compare_url",
    "format_changelog_section",
    "generate_changelog",
    "normalize_changelog_version",
    "parse_changelog_document",
    "upsert_changelog_document",
    "EXCLUDED_RELEASE_PATHS",
    "ReleaseActionStatus",
    "ReleaseBumpPlan",
    "ReleaseBumpResult",
    "ReleaseFileEdit",
    "apply_release_bump",
    "check_release_parity",
    "format_release_bump_report",
    "format_release_check_report",
    "normalize_release_version",
    "plan_release_bump",
]
