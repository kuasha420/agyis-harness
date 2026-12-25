# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Fleet Engine: Ring 3 Local 3-Device Fleet & Ring 4 Dual-Surface Cloud Agents (v2.2).
"""

from __future__ import annotations

from harness.fleet.cloud import (
    CleanroomCheckResult,
    CleanroomViolation,
    check_cloud_cleanroom,
    dispatch_cloud_4b,
    get_cloud_status,
    poll_cloud_4b_job,
)
from harness.fleet.dispatch import (
    dispatch_task,
    exec_on_node,
    fanout_tasks,
    handoff_to_node,
    wait_for_jobs,
)
from harness.fleet.harvest import harvest_cloud_artifact
from harness.fleet.jobs_db import FleetJobsDB, resolve_jobs_db_path
from harness.fleet.manifest import (
    FleetManifest,
    FleetManifestError,
    FleetNode,
    VirtualTarget,
    init_manifest,
    load_manifest,
    resolve_manifest_path,
    save_manifest,
)
from harness.fleet.ops import (
    keepawake_node,
    recover_node,
    route_task,
    sidecar_install,
    sidecar_status,
)
from harness.fleet.quota import (
    QuotaGateResult,
    QuotaPoolSnapshot,
    evaluate_quota_gate,
    poll_agy_usage,
)
from harness.fleet.status import collect_fleet_status, probe_node_status
from harness.fleet.sync_git import sync_node_git

__all__ = [
    "CleanroomCheckResult",
    "CleanroomViolation",
    "FleetJobsDB",
    "FleetManifest",
    "FleetManifestError",
    "FleetNode",
    "QuotaGateResult",
    "QuotaPoolSnapshot",
    "VirtualTarget",
    "check_cloud_cleanroom",
    "collect_fleet_status",
    "dispatch_cloud_4b",
    "dispatch_task",
    "evaluate_quota_gate",
    "exec_on_node",
    "fanout_tasks",
    "get_cloud_status",
    "handoff_to_node",
    "harvest_cloud_artifact",
    "init_manifest",
    "keepawake_node",
    "load_manifest",
    "poll_agy_usage",
    "poll_cloud_4b_job",
    "probe_node_status",
    "recover_node",
    "resolve_jobs_db_path",
    "resolve_manifest_path",
    "route_task",
    "save_manifest",
    "sidecar_install",
    "sidecar_status",
    "sync_node_git",
    "wait_for_jobs",
]
