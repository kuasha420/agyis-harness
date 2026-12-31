# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Centralized Telemetry Hub Gateway (ADR-030).

Provides ingestion, aggregation, GitHub organization authentication,
and delta replication for distributed agent telemetry.
"""

__version__ = "2.2.0"
SCHEMA_VERSION = 2
CAPABILITIES = (
    "adr030_additive_columns",
    "server_seq_cursor",
    "subagent_lineage",
    "workspace_slug_and_429",
)
