# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Watchtower v2 — Zero-token live fleet telemetry, lineage, and health engine."""

from __future__ import annotations

from harness.watchtower.engine import (
    MAX_ENGINE_CACHE,
    MAX_MCP_STATE_BYTES,
    SCHEMA_VERSION,
    SLOW_SCAN_INTERVAL_S,
    WatchtowerEngine,
    get_default_engine,
)
from harness.watchtower.fleet_cloud import (
    FLEET_CLOUD_SCHEMA_VERSION,
    FLEET_EMPTY_GUIDANCE,
    collect_watchtower_fleet_cloud,
    probe_ring4a_sessions,
)
from harness.watchtower.local_intel import (
    detect_local_gemma_runtime,
    generate_personalized_fleet_brief,
)
from harness.watchtower.metrics import (
    MAX_TRANSCRIPT_CACHE,
    TranscriptMetricsCache,
    aggregate_24h_metrics,
    compute_3p_cache_ttl,
    compute_ai_psychosis,
    compute_vibe_score,
    estimate_fork_cold_prefill,
    fmt_tokens_m,
)
from harness.watchtower.scanners import (
    discover_repo_roots,
    resolve_watchtower_state_dir,
)

__all__ = [
    "FLEET_CLOUD_SCHEMA_VERSION",
    "FLEET_EMPTY_GUIDANCE",
    "MAX_ENGINE_CACHE",
    "MAX_MCP_STATE_BYTES",
    "MAX_TRANSCRIPT_CACHE",
    "SCHEMA_VERSION",
    "SLOW_SCAN_INTERVAL_S",
    "TranscriptMetricsCache",
    "WatchtowerEngine",
    "aggregate_24h_metrics",
    "collect_watchtower_fleet_cloud",
    "compute_3p_cache_ttl",
    "compute_ai_psychosis",
    "compute_vibe_score",
    "detect_local_gemma_runtime",
    "discover_repo_roots",
    "estimate_fork_cold_prefill",
    "fmt_tokens_m",
    "generate_personalized_fleet_brief",
    "get_default_engine",
    "probe_ring4a_sessions",
    "resolve_watchtower_state_dir",
]
