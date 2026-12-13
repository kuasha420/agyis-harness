# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Bounded upgrade history ledger (`upgrade_history.json`) for atomic `--rollback`.
"""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any, Dict, List, Optional

from harness import __version__
from harness.utils.state import atomic_write_json, get_state_dir

MAX_UPGRADE_HISTORY = 10


def get_upgrade_history_path(state_dir: Optional[Path] = None) -> Path:
    """Return path to the bounded upgrade_history.json file."""
    base = Path(state_dir) if state_dir is not None else get_state_dir()
    return base / "upgrade_history.json"


def read_upgrade_history(state_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Read bounded upgrade history list from disk, returning [] on missing/corrupt data."""
    hist_path = get_upgrade_history_path(state_dir)
    if not hist_path.is_file():
        return []
    try:
        data = json.loads(hist_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def record_upgrade_event(entry: Dict[str, Any], state_dir: Optional[Path] = None) -> Path:
    """Append an upgrade or rollback event and keep at most MAX_UPGRADE_HISTORY entries."""
    hist_path = get_upgrade_history_path(state_dir)
    history = read_upgrade_history(state_dir=state_dir)
    record = dict(entry)
    record.setdefault("timestamp", time.time())
    history.append(record)
    bounded = history[-MAX_UPGRADE_HISTORY:]
    atomic_write_json(hist_path, bounded)
    return hist_path


def get_latest_rollback_target(
    state_dir: Optional[Path] = None,
    *,
    current_version: str = __version__,
) -> Optional[Dict[str, Any]]:
    """Return the most recent valid prior upgrade target for rollback, or None if unavailable."""
    history = read_upgrade_history(state_dir=state_dir)
    for entry in reversed(history):
        action = str(entry.get("action") or "upgrade")
        if action != "upgrade":
            continue
        mode = str(entry.get("mode") or "")
        if mode == "dev_symlink":
            from_ref = str(entry.get("from_ref") or "").strip()
            checkout_dir = str(entry.get("checkout_dir") or "").strip()
            if from_ref and checkout_dir:
                return entry
        elif mode == "release":
            from_ver = str(entry.get("from_version") or "").strip()
            if from_ver and from_ver != current_version:
                return entry
    return None


__all__ = [
    "MAX_UPGRADE_HISTORY",
    "get_latest_rollback_target",
    "get_upgrade_history_path",
    "read_upgrade_history",
    "record_upgrade_event",
]
