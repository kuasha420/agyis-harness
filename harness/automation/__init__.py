# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Native Antigravity scheduled automation templates (`sidecar.json`)."""

from __future__ import annotations

from harness.automation.templates import (
    AUTOMATION_TEMPLATES,
    build_sidecar_config,
    default_config_dir,
    detect_local_iana_timezone,
    scaffold_automation,
    validate_sidecar_config,
)

__all__ = [
    "AUTOMATION_TEMPLATES",
    "build_sidecar_config",
    "default_config_dir",
    "detect_local_iana_timezone",
    "scaffold_automation",
    "validate_sidecar_config",
]
