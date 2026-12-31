# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Constants and data models for Agyis harness delivery (ADR-014, ADR-030).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def get_default_plugin_dir() -> Path:
    """Resolve the default global plugin directory dynamically at call time."""
    env_dir = os.environ.get("AGYIS_PLUGINS_DIR")
    if env_dir and env_dir.strip():
        return Path(env_dir.strip())
    return Path.home() / ".gemini" / "config" / "plugins" / "agyis-harness"


_resolve_default_plugin_dir = get_default_plugin_dir


def is_packaged_wheel_install(source_dir: Optional[Path] = None) -> bool:
    """Returns True when running from an installed wheel (site-packages) rather than a source checkout."""
    root = (Path(source_dir) if source_dir is not None else REPO_ROOT).resolve()
    has_pyproject = (root / "pyproject.toml").is_file()
    if has_pyproject:
        return False
    if not (root / "plugin.json").is_file() and (root / "harness" / "plugin.json").is_file():
        return True
    if root.name in ("site-packages", "dist-packages"):
        return True
    return False


def is_agyis_source_checkout(path: Path) -> bool:
    """Return True when path is an agyis-harness source repository checkout."""
    try:
        resolved = Path(path).expanduser().resolve()
    except OSError:
        return False
    pyproj = resolved / "pyproject.toml"
    if not pyproj.is_file() or not (resolved / "harness" / "cli.py").is_file():
        return False
    try:
        text = pyproj.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return '"agyis-harness"' in text or "'agyis-harness'" in text or "psl-agy-harness" in text


def detect_cwd_source_checkout(start_dir: Optional[Path] = None) -> Optional[Path]:
    """Walk start_dir (or CWD) and its parents to find an agyis-harness source checkout."""
    try:
        cur = Path(start_dir).expanduser().resolve() if start_dir is not None else Path.cwd().resolve()
    except OSError:
        return None
    for cand in (cur, *cur.parents):
        if is_agyis_source_checkout(cand):
            return cand
    return None


DEFAULT_PLUGIN_DIR = get_default_plugin_dir()

DEFAULT_SURFACE_NAMES: tuple[str, ...] = (
    "antigravity",
    "antigravity-cli",
    "antigravity-ide",
)

SYNC_SURFACE_ITEMS: tuple[str, ...] = (
    "skills",
    "plugins",
    "rules",
    "hooks.json",
    "mcp_config.json",
    "AGENTS.md",
)

GIT_EXCLUDE_PATTERNS: tuple[str, ...] = (
    ".agents/artifacts/",
    ".agents/artifacts/crosstalk/",
    ".agents/teamwork/",
    ".agents/archive/",
    ".agents/scratch/",
    "*.patch",
    ".agyis/",
    ".psl/",
    ".cache/",
    "scratch/",
    "*.env",
    "*.env.*",
    "*.token",
    "*.key",
    "*.pem",
    "ORIGINAL_REQUEST.md",
    "COMPLETION_LEDGER.md",
    "PARKED_STATE.md",
    "pause_gate.json",
    "agyis_stage_transition_payload.json",
    "*stage_transition*.json",
    "audit_verdict.json",
    "*verdict*.json",
    "implementation_plan*.md",
    "victory_audit_report*.md",
    "rca_report*.md",
    "heisenbug_rca*.md",
    "research_synthesis*.md",
    "ladder_heartbeat.json",
    "ladder_telemetry.log",
)

DISTRIBUTABLE_ITEMS: frozenset[str] = frozenset({
    "plugin.json",
    "assets",
    "themes",
    "harness",
    "matrix.json",
    "hooks.json",
    "mcp_config.json",
    "skills",
    "sidecars",
    "rules",
})

EXCLUDED_PACKAGING_NAMES: frozenset[str] = frozenset({
    "pipeline",
    "data",
    "tests",
    "docs",
    "scratch",
    ".git",
    "artifacts",
    "__pycache__",
})


class DeliveryMode(str, Enum):
    """Plugin installation modes."""

    SYMLINK = "symlink"
    COPY = "copy"
    WHEEL = "wheel"


@dataclass
class DeliveryResult:
    """Outcome report for plugin installation or uninstallation."""

    success: bool
    mode: str
    target_dir: Path
    source_dir: Path
    items_installed: List[str] = field(default_factory=list)
    duplicates_removed: List[str] = field(default_factory=list)
    surfaces_synced: List[Dict[str, Any]] = field(default_factory=list)
    message: str = ""
