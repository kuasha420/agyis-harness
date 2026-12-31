# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Bounded upgrade history ledger (`upgrade_history.json`) for atomic `--rollback`.
"""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import subprocess
import time
from typing import Any, Dict, List, Optional

from harness import __version__
from harness.telemetry.config import get_data_dir
from harness.utils.state import atomic_write_json, get_state_dir

MAX_UPGRADE_HISTORY = 10


def get_upgrade_history_path(state_dir: Optional[Path] = None) -> Path:
    """Return path to the bounded persistent upgrade_history.json file.

    When ``state_dir`` is explicitly supplied, writes inside that directory
    (used by tests and isolated callers). Otherwise stores in persistent XDG
    data storage (``get_data_dir() / "upgrade_history.json"``) so ``--rollback``
    survives reboots.
    """
    base = Path(state_dir) if state_dir is not None else get_data_dir()
    return base / "upgrade_history.json"


def read_upgrade_history(state_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Read bounded upgrade history list from disk, returning [] on missing/corrupt data.

    When ``state_dir`` is None and the persistent XDG data file does not exist
    yet, transparently falls back to reading legacy ``get_state_dir() / "upgrade_history.json"``.
    """
    hist_path = get_upgrade_history_path(state_dir)
    if not hist_path.is_file() and state_dir is None:
        legacy_path = get_state_dir() / "upgrade_history.json"
        if legacy_path.is_file():
            hist_path = legacy_path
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


def git_rev_parse_head(checkout_dir: Path) -> Optional[str]:
    """Return current HEAD commit SHA for checkout_dir, or None when unavailable."""
    if not checkout_dir.is_dir():
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(checkout_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    return None


def git_current_branch(checkout_dir: Path) -> Optional[str]:
    """Return active branch name for checkout_dir, or None when detached/unavailable."""
    if not checkout_dir.is_dir():
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(checkout_dir), "symbolic-ref", "--short", "-q", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    return None


_git_head_sha = git_rev_parse_head


def get_latest_rollback_target(
    state_dir: Optional[Path] = None,
    *,
    current_version: str = __version__,
) -> Optional[Dict[str, Any]]:
    """Return the most recent valid prior upgrade target for rollback, or None if unavailable."""
    history = read_upgrade_history(state_dir=state_dir)
    rolled_back_dev: Counter[tuple[str, str]] = Counter()
    for entry in reversed(history):
        action = str(entry.get("action") or "upgrade")
        mode = str(entry.get("mode") or "")
        if action == "rollback" and mode == "dev_symlink":
            rb_dir = str(entry.get("checkout_dir") or "").strip()
            rb_to = str(entry.get("to_ref") or "").strip()
            if rb_dir and rb_to:
                rolled_back_dev[(rb_dir, rb_to)] += 1
            continue
        if action != "upgrade":
            continue
        if mode == "dev_symlink":
            from_ref = str(entry.get("from_ref") or "").strip()
            to_ref = str(entry.get("to_ref") or "").strip()
            checkout_dir = str(entry.get("checkout_dir") or "").strip()
            if not from_ref or not checkout_dir:
                continue
            if to_ref and from_ref == to_ref:
                continue
            if rolled_back_dev.get((checkout_dir, from_ref), 0) > 0:
                rolled_back_dev[(checkout_dir, from_ref)] -= 1
                continue
            head_ref = _git_head_sha(Path(checkout_dir))
            if head_ref and head_ref == from_ref:
                continue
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
    "git_current_branch",
    "git_rev_parse_head",
    "read_upgrade_history",
    "record_upgrade_event",
]
