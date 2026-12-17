# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Passive 24h-cached update notifier for Agyis harness (`update_check.json`).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, Optional
import urllib.error

from harness import __version__
from harness.delivery.upgrade_release import (
    GITHUB_REPO,
    fetch_github_releases,
    parse_semver_version,
    select_target_release,
)
from harness.utils.state import atomic_write_json, get_state_dir

UPDATE_CACHE_TTL_SECONDS = 86400
ERROR_BACKOFF_TTL_SECONDS = 1800
PASSIVE_CHECK_TIMEOUT_SECONDS = 2.0
NO_UPDATE_CHECK_ENV = "AGYIS_NO_UPDATE_CHECK"
_DISABLED_VALUES = frozenset({"1", "true", "yes", "on"})


def is_update_check_disabled() -> bool:
    """Return True when passive update checking is disabled via AGYIS_NO_UPDATE_CHECK."""
    raw = str(os.environ.get(NO_UPDATE_CHECK_ENV, "")).strip().lower()
    return raw in _DISABLED_VALUES


def get_update_cache_path(state_dir: Optional[Path] = None) -> Path:
    """Return path to the passive update check cache file."""
    base = Path(state_dir) if state_dir is not None else get_state_dir()
    return base / "update_check.json"


def _is_strictly_newer(candidate_version: str, installed_version: str) -> bool:
    """Return True when candidate_version parses to a SemVer strictly newer than installed_version."""
    cand_parsed = parse_semver_version(candidate_version)
    inst_parsed = parse_semver_version(installed_version)
    if cand_parsed is None or inst_parsed is None:
        return False
    return cand_parsed[:2] > inst_parsed[:2]


def _read_raw_cache(cache_path: Path) -> Optional[Dict[str, Any]]:
    """Read and parse update_check.json without raising on missing/corrupt files."""
    if not cache_path.is_file():
        return None
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def read_cached_update_notice(
    state_dir: Optional[Path] = None,
    *,
    installed_version: str = __version__,
) -> Optional[Dict[str, Any]]:
    """Strictly zero-network disk read returning update notice dict only if strictly newer."""
    if is_update_check_disabled():
        return None
    cache = _read_raw_cache(get_update_cache_path(state_dir))
    if not cache:
        return None
    latest = str(cache.get("latest_version") or "").strip().lstrip("vV")
    if not latest or not _is_strictly_newer(latest, installed_version):
        return None
    return {
        "update_available": True,
        "installed_version": installed_version,
        "latest_version": latest,
        "channel": str(cache.get("channel") or "auto"),
        "checked_at": cache.get("checked_at"),
        "tag": cache.get("tag") or f"v{latest}",
    }


def write_update_check_cache(
    payload: Optional[Dict[str, Any]] = None,
    *,
    state_dir: Optional[Path] = None,
    checked_at: Optional[float] = None,
    installed_version: str = __version__,
    latest_version: Optional[str] = None,
    channel: str = "auto",
    update_available: bool = False,
    error: Optional[str] = None,
    tag: Optional[str] = None,
) -> Path:
    """Atomically write update_check.json to the harness state directory."""
    cache_path = get_update_cache_path(state_dir)
    if isinstance(payload, dict):
        record: Dict[str, Any] = {
            "checked_at": payload.get("checked_at", time.time()),
            "installed_version": payload.get("installed_version", installed_version),
            "latest_version": payload.get("latest_version", latest_version),
            "channel": payload.get("channel", channel),
            "update_available": bool(payload.get("update_available", update_available)),
            "error": payload.get("error", error),
        }
        if payload.get("tag") or tag:
            record["tag"] = payload.get("tag") or tag
    else:
        record = {
            "checked_at": time.time() if checked_at is None else float(checked_at),
            "installed_version": installed_version,
            "latest_version": latest_version,
            "channel": channel,
            "update_available": bool(update_available),
            "error": error,
        }
        if tag:
            record["tag"] = tag
    atomic_write_json(cache_path, record)
    return cache_path


def _should_allow_network(allow_network: Optional[bool]) -> bool:
    """Hermeticity guard: disable network when running under pytest or unittest unless overridden."""
    if allow_network is not None:
        return bool(allow_network)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    if "unittest" in sys.modules:
        return False
    return True


def check_for_update_cached(
    *,
    channel: str = "auto",
    ttl_seconds: float = float(UPDATE_CACHE_TTL_SECONDS),
    timeout: float = PASSIVE_CHECK_TIMEOUT_SECONDS,
    force: bool = False,
    state_dir: Optional[Path] = None,
    repo: str = GITHUB_REPO,
    allow_network: Optional[bool] = None,
) -> Optional[Dict[str, Any]]:
    """Return cached update notice, refreshing via GitHub API at most once per 24h when allowed."""
    if is_update_check_disabled():
        return None

    sdir = Path(state_dir) if state_dir is not None else get_state_dir()
    cache_path = get_update_cache_path(sdir)
    existing = _read_raw_cache(cache_path)

    if not force and existing:
        checked_at = existing.get("checked_at")
        cached_inst = str(existing.get("installed_version") or "")
        effective_ttl = (
            min(float(ttl_seconds), float(ERROR_BACKOFF_TTL_SECONDS))
            if existing.get("error")
            else float(ttl_seconds)
        )
        if (
            isinstance(checked_at, (int, float))
            and (time.time() - float(checked_at)) < effective_ttl
            and cached_inst == __version__
        ):
            return read_cached_update_notice(state_dir=sdir, installed_version=__version__)

    if not _should_allow_network(allow_network):
        return read_cached_update_notice(state_dir=sdir, installed_version=__version__)

    try:
        releases = fetch_github_releases(repo=repo, timeout=float(timeout))
        selected, eff_channel = select_target_release(releases, __version__, channel=channel)
        latest_ver: Optional[str] = None
        tag: Optional[str] = None
        update_available = False
        if selected is not None:
            tag = str(selected.get("tag_name") or "").strip()
            latest_ver = tag.lstrip("vV") or None
            if latest_ver:
                update_available = _is_strictly_newer(latest_ver, __version__)
        write_update_check_cache(
            state_dir=sdir,
            checked_at=time.time(),
            installed_version=__version__,
            latest_version=latest_ver,
            channel=eff_channel,
            update_available=update_available,
            error=None,
            tag=tag,
        )
        return read_cached_update_notice(state_dir=sdir, installed_version=__version__)
    except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
        prev_latest = existing.get("latest_version") if isinstance(existing, dict) else None
        prev_tag = existing.get("tag") if isinstance(existing, dict) else None
        prev_channel = str(existing.get("channel") or channel) if isinstance(existing, dict) else channel
        prev_avail = bool(
            prev_latest and _is_strictly_newer(str(prev_latest).strip().lstrip("vV"), __version__)
        )
        write_update_check_cache(
            state_dir=sdir,
            checked_at=time.time(),
            installed_version=__version__,
            latest_version=prev_latest,
            channel=prev_channel,
            update_available=prev_avail,
            error=str(exc),
            tag=prev_tag,
        )
        return read_cached_update_notice(state_dir=sdir, installed_version=__version__)


_EXCLUDED_ACTIVITY_FILES = frozenset({"update_check.json", "upgrade_history.json"})


def detect_recent_session_activity(
    state_dir: Optional[Path] = None,
    window_seconds: float = 600.0,
) -> Optional[Dict[str, Any]]:
    """Detect active session state files modified within window_seconds in state_dir."""
    sdir = Path(state_dir) if state_dir is not None else get_state_dir()
    if not sdir.is_dir():
        return None
    now = time.time()
    try:
        entries = list(sdir.iterdir())
    except OSError:
        return None
    for entry in entries:
        name = entry.name
        if name in _EXCLUDED_ACTIVITY_FILES or (name.startswith(".update_notified_") and name.endswith(".json")):
            continue
        try:
            if not entry.is_file():
                continue
            age = now - entry.stat().st_mtime
        except OSError:
            continue
        if age < float(window_seconds):
            return {
                "active": True,
                "path": str(entry),
                "name": name,
                "age_seconds": round(max(0.0, age), 2),
            }
    return None


__all__ = [
    "ERROR_BACKOFF_TTL_SECONDS",
    "NO_UPDATE_CHECK_ENV",
    "PASSIVE_CHECK_TIMEOUT_SECONDS",
    "UPDATE_CACHE_TTL_SECONDS",
    "check_for_update_cached",
    "detect_recent_session_activity",
    "get_update_cache_path",
    "is_update_check_disabled",
    "read_cached_update_notice",
    "write_update_check_cache",
]
