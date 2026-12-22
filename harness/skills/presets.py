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
        "agyis-stack-typescript",
        "agyis-test-node",
    ],
    "node": [
        "agyis-stack-typescript",
        "agyis-test-node",
    ],
    "javascript": [
        "agyis-stack-typescript",
        "agyis-test-node",
    ],
    "python": [
        "agyis-stack-python",
        "agyis-test-python",
    ],
    "rust": [
        "agyis-test-cargo",
        "agyis-stack-systems",
        "agyis-stack-shell",
    ],
    "cargo": [
        "agyis-test-cargo",
        "agyis-stack-systems",
        "agyis-stack-shell",
    ],
    "go": [
        "agyis-test-go",
    ],
    "systems": [
        "agyis-stack-systems",
        "agyis-stack-shell",
    ],
    "shell": [
        "agyis-stack-shell",
    ],
}

ARCHITECTURAL_ROLE_PRESETS: Dict[str, List[str]] = {
    "backend": [
        "agyis-stack-backend",
        "db-ops",
    ],
    "frontend": [],
    "fullstack": [
        "agyis-stack-backend",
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
        "agyis-stack-backend",
        "db-ops",
    ],
}

GROUP_PRESETS: Dict[str, List[str]] = {
    "stack": [
        "agyis-stack-python",
        "agyis-stack-typescript",
        "agyis-stack-shell",
        "agyis-stack-systems",
        "agyis-stack-backend",
    ],
    "testing": [
        "agyis-test-python",
        "agyis-test-node",
        "agyis-test-cargo",
        "agyis-test-go",
        "agyis-test-harmonize",
    ],
    "runners": [
        "agyis-test-python",
        "agyis-test-node",
        "agyis-test-cargo",
        "agyis-test-go",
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
        "re-ops",
        "telemetry-sync",
        "computer-use-ops",
        "watchtower",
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
