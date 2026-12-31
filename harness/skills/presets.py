# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Modular Skills Preset Dictionaries & Runtime Configurations.
"""

from __future__ import annotations

from typing import Dict, List

LANGUAGE_RUNTIME_PRESETS: Dict[str, List[str]] = {
    "typescript": [
        "agyis-stack-standards",
        "agyis-test-contracts",
    ],
    "node": [
        "agyis-stack-standards",
        "agyis-test-contracts",
    ],
    "javascript": [
        "agyis-stack-standards",
        "agyis-test-contracts",
    ],
    "python": [
        "agyis-stack-standards",
        "agyis-test-contracts",
    ],
    "rust": [
        "agyis-test-contracts",
        "agyis-stack-standards",
    ],
    "cargo": [
        "agyis-test-contracts",
        "agyis-stack-standards",
    ],
    "go": [
        "agyis-test-contracts",
    ],
    "systems": [
        "agyis-stack-standards",
    ],
    "shell": [
        "agyis-stack-standards",
    ],
}

ARCHITECTURAL_ROLE_PRESETS: Dict[str, List[str]] = {
    "backend": [
        "agyis-stack-standards",
        "db-ops",
    ],
    "frontend": [],
    "fullstack": [
        "agyis-stack-standards",
        "db-ops",
    ],
    "mobile": [],
    "desktop_gui": [
        "display-ops",
    ],
    "cli": [],
    "library": [],
    "media": [
        "media-ops",
    ],
    "audio": [
        "audio-ops",
    ],
    "infra": [
        "remote-ops",
        "sec-forensics",
        "storage-ops",
    ],
    "re": [
        "re-ops",
    ],
    "cleanroom": [
        "re-ops",
    ],
}

# Backward compatibility mapping for STACK_PRESETS
STACK_PRESETS: Dict[str, List[str]] = {
    **LANGUAGE_RUNTIME_PRESETS,
    "backend": [
        "agyis-stack-standards",
        "db-ops",
    ],
}

GROUP_PRESETS: Dict[str, List[str]] = {
    "stack": [
        "agyis-stack-standards",
    ],
    "testing": [
        "agyis-test-contracts",
        "agyis-test-harmonize",
    ],
    "runners": [
        "agyis-test-contracts",
        "agyis-test-harmonize",
    ],
    "ops": [
        "storage-ops",
        "audio-ops",
        "display-ops",
        "sec-forensics",
        "media-ops",
        "db-ops",
        "git-worktree-ops",
        "remote-ops",
        "fleet-ops",
        "re-ops",
        "telemetry-sync",
        "computer-use-ops",
        "watchtower",
    ],
    "fleet": [
        "fleet",
        "fleet-monitor",
        "fleet-ops",
        "remote-ops",
        "crosstalk",
    ],
    "workstation": [
        "storage-ops",
        "audio-ops",
        "display-ops",
        "sec-forensics",
        "media-ops",
        "db-ops",
        "git-worktree-ops",
        "computer-use-ops",
    ],
    "workflow": [
        "specialist-roles",
        "agent-builder",
        "cockpit-director",
        "subagent-router",
        "milestone-handoff",
        "code-review",
        "agyis-audit-toolkit",
        "agyis-harmonize",
        "summarize",
        "crosstalk",
        "fleet",
        "fleet-monitor",
        "fleet-ops",
        "onboard",
        "watchtower",
    ],
    "ladder": [
        "specialist-roles",
        "agent-builder",
        "subagent-router",
        "milestone-handoff",
        "code-review",
    ],
    "resilience": [
        "resume",
        "db-ops",
        "storage-ops",
    ],
    "continuity": [
        "specialist-roles",
        "pause",
        "milestone-handoff",
        "git-worktree-ops",
        "crosstalk",
        "onboard",
        "watchtower",
    ],
    "pause-resume": [
        "pause",
        "resume",
    ],
    "re": [
        "re-ops",
    ],
    "cleanroom": [
        "re-ops",
    ],
}
