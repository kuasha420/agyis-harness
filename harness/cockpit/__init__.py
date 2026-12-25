# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
4-Ring Concentric Orchestration Topology & Operational Route Briefings (v2.2 D5).

Pure CPython standard-library leaf package defining Ring 1 (Inward), Ring 2
(Workstation `crosstalk`), Ring 3 (Local 3-Device `fleet`), Ring 4 (Dual-Surface
Cloud Burst + `/ultra` offload), and Zero-Token Efficiency Plane aliases.
"""

from __future__ import annotations

from harness.cockpit.rings import (
    CONCENTRIC_RINGS,
    OPERATIONAL_RING_ROUTES,
    ConcentricRing,
    RingRoute,
    build_ring_route_payload,
    format_ring_route_briefing,
    get_ring_route,
    get_rings_summary,
    list_ring_routes,
    list_rings,
)

__all__ = [
    "CONCENTRIC_RINGS",
    "OPERATIONAL_RING_ROUTES",
    "ConcentricRing",
    "RingRoute",
    "build_ring_route_payload",
    "format_ring_route_briefing",
    "get_ring_route",
    "get_rings_summary",
    "list_ring_routes",
    "list_rings",
]
