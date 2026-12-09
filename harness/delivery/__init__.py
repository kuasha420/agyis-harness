# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Harness Delivery & Global Plugin Installer (ADR-030).
"""

from __future__ import annotations

from harness.delivery.constants import (
    DEFAULT_PLUGIN_DIR,
    DEFAULT_SURFACE_NAMES,
    DISTRIBUTABLE_ITEMS,
    EXCLUDED_PACKAGING_NAMES,
    GIT_EXCLUDE_PATTERNS,
    REPO_ROOT,
    SYNC_SURFACE_ITEMS,
    DeliveryMode,
    DeliveryResult,
    is_packaged_wheel_install,
)
from harness.delivery.git_hygiene import (
    GitTopology,
    GitTopologyProbe,
    RemoteInfo,
    configure_git_exclude,
    create_pull_request,
    verify_zero_git_pollution,
)
from harness.delivery.surfaces import (
    enforce_single_source_rules,
    enforce_single_source_skills,
    get_plugin_provided_skills,
    lint_rule_echo,
    find_workspace_root,
    sync_surfaces,
)
from harness.delivery.installer import PluginInstaller
from harness.delivery.coexistence import CoexistenceEngine
from harness.delivery.workspace import (
    LEGACY_TAG_END,
    LEGACY_TAG_START,
    STACK_SKILL_PRESETS,
    TAG_END,
    TAG_START,
    TAGGED_BLOCK_PATTERN,
    WorkspaceInstallResult,
    adapt_spdx_license,
    detect_repository_license,
    detect_test_command,
    extract_command_descriptions,
    extract_command_dictionary,
    format_command_dictionary,
    install_workspace,
    normalize_tagged_rules,
    resolve_skills_for_workspace,
)
from harness.delivery.cache import (
    DEFAULT_CACHE_TARGETS,
    purge_workspace_build_caches,
)
from harness.delivery.harmonize import (
    HarmonizeResult,
    harmonize_workspace,
    sanitize_workspace_links,
)
from harness.delivery.compaction_checkpoint import (
    ArtifactLink,
    CheckpointResult,
    GitState,
    PlanState,
    PlanStatus,
    SubagentEntry,
    SubagentState,
    assemble_compaction_checkpoint,
    collect_active_artifacts,
    collect_active_subagents,
    generate_compaction_checkpoint,
    inspect_git_state,
    parse_implementation_plan,
    prune_stale_checkpoints,
    resolve_checkpoint_retention,
)
from harness.delivery.projects import (
    ensure_project_registered,
    extract_project_folder_uris,
    list_registered_projects,
    normalize_folder_uri,
    resolve_project_target,
    resolve_projects_config_dir,
)

purge_build_caches = purge_workspace_build_caches

__all__ = [
    "DEFAULT_PLUGIN_DIR",
    "DEFAULT_SURFACE_NAMES",
    "DISTRIBUTABLE_ITEMS",
    "EXCLUDED_PACKAGING_NAMES",
    "GIT_EXCLUDE_PATTERNS",
    "REPO_ROOT",
    "SYNC_SURFACE_ITEMS",
    "DeliveryMode",
    "DeliveryResult",
    "is_packaged_wheel_install",
    "PluginInstaller",
    "CoexistenceEngine",
    "GitTopology",
    "GitTopologyProbe",
    "RemoteInfo",
    "configure_git_exclude",
    "create_pull_request",
    "verify_zero_git_pollution",
    "sync_surfaces",
    "find_workspace_root",
    "enforce_single_source_rules",
    "enforce_single_source_skills",
    "get_plugin_provided_skills",
    "lint_rule_echo",
    "LEGACY_TAG_END",
    "LEGACY_TAG_START",
    "STACK_SKILL_PRESETS",
    "TAG_END",
    "TAG_START",
    "TAGGED_BLOCK_PATTERN",
    "WorkspaceInstallResult",
    "adapt_spdx_license",
    "detect_repository_license",
    "detect_test_command",
    "extract_command_descriptions",
    "extract_command_dictionary",
    "format_command_dictionary",
    "install_workspace",
    "normalize_tagged_rules",
    "resolve_skills_for_workspace",
    "DEFAULT_CACHE_TARGETS",
    "purge_workspace_build_caches",
    "purge_build_caches",
    "HarmonizeResult",
    "harmonize_workspace",
    "sanitize_workspace_links",
    "GitState",
    "SubagentEntry",
    "SubagentState",
    "ArtifactLink",
    "PlanStatus",
    "PlanState",
    "CheckpointResult",
    "inspect_git_state",
    "collect_active_subagents",
    "collect_active_artifacts",
    "parse_implementation_plan",
    "generate_compaction_checkpoint",
    "assemble_compaction_checkpoint",
    "prune_stale_checkpoints",
    "resolve_checkpoint_retention",
    "ensure_project_registered",
    "extract_project_folder_uris",
    "list_registered_projects",
    "normalize_folder_uri",
    "resolve_project_target",
    "resolve_projects_config_dir",
]
