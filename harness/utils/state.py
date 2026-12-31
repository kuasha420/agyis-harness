# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Canonical state directory helper and atomic persistence for Agyis Harness (ADR-014 / ADR-015).
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

_SAFE_CONV_ID_RE = re.compile(r"[^a-zA-Z0-9_\-]+")
_STATE_PROTECTED_EXACT: frozenset[str] = frozenset({
    "last_compaction.json",
    "last_compacted_output.txt",
    "test_verification_receipts.json",
    ".last_state_gc",
})
_STATE_PROTECTED_TOKEN_RE = re.compile(r"(?:^|[^a-z0-9])(aff|rea|mcp)(?:$|[^a-z0-9])")
_STATE_TRANSIENT_PREFIXES: tuple[str, ...] = (
    "compactor_",
    "history_",
    ".token",
    "verification",
    "mutation",
    ".post",
    "send",
    "telemetry",
)
_ONE_HOUR_S = 3600.0
_ONE_DAY_S = 86400.0


def sanitize_conv_id(conv_id: Any, default: str = "default") -> str:
    """Normalizes a conversation ID into a path-safe filename stem."""
    raw = str(conv_id or "").strip()
    if not raw:
        return default
    cleaned = _SAFE_CONV_ID_RE.sub("_", raw)
    if not cleaned or not cleaned.strip("_"):
        return default
    return cleaned


def get_state_dir(default_name: Optional[str] = None) -> Path:
    """
    Returns the harness state directory respecting AGYIS_HARNESS_STATE_DIR,
    and lower-priority PLUGIN_DATA (<PLUGIN_DATA>/state).
    Defaults to /tmp/agyis_harness_state_{uid} using os.getuid() when not set.
    Hardened with try...except OSError for directory creation.
    """
    env_dir = os.environ.get("AGYIS_HARNESS_STATE_DIR")
    if env_dir and env_dir.strip():
        path = Path(env_dir.strip())
    elif (plugin_data := (os.environ.get("PLUGIN_DATA") or "").strip()):
        base = Path(os.path.expanduser(plugin_data))
        path = base / default_name if default_name else (base / "state")
    else:
        uid = os.getuid() if hasattr(os, "getuid") else 0
        tmp_base = Path(tempfile.gettempdir()) if sys.platform == "win32" else Path("/tmp")
        if default_name:
            path = tmp_base / default_name
        else:
            path = tmp_base / f"agyis_harness_state_{uid}"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return path


def utc_now_iso(*, strip_microseconds: bool = False) -> str:
    """Returns the current UTC timestamp as an ISO-8601 string ending in 'Z'."""
    now = datetime.now(timezone.utc)
    if strip_microseconds:
        now = now.replace(microsecond=0)
    return now.isoformat().replace("+00:00", "Z")


def atomic_write_bytes(
    path: Path | str,
    data: bytes,
    *,
    mode: Optional[int] = None,
    preserve_mode: bool = False,
    fsync: bool = True,
    reject_symlink: bool = False,
) -> None:
    """Atomically writes raw bytes to target path via mkstemp, optional chmod/fsync, and os.replace."""
    raw_path = Path(path)
    if reject_symlink and raw_path.is_symlink():
        raise OSError(f"Refusing to overwrite symlink: {path}")
    target = raw_path.resolve()
    parent = target.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

    fd, tmp_name = tempfile.mkstemp(dir=parent, prefix=f".{target.name}.tmp_")
    fd_closed = False
    try:
        if hasattr(os, "fchmod"):
            if mode is not None:
                os.fchmod(fd, mode)
            elif preserve_mode and target.exists():
                os.fchmod(fd, target.stat().st_mode & 0o777)
        with os.fdopen(fd, "wb") as tf:
            fd_closed = True
            tf.write(data)
            tf.flush()
            if fsync:
                os.fsync(tf.fileno())
        if sys.platform == "win32":
            for attempt in range(12):
                try:
                    os.replace(tmp_name, target)
                    break
                except PermissionError:
                    if attempt == 11:
                        raise
                    time.sleep(0.005 * (attempt + 1))
        else:
            os.replace(tmp_name, target)
    except BaseException:
        if not fd_closed:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_text(
    path: Path | str,
    content: str,
    encoding: str = "utf-8",
    *,
    mode: Optional[int] = None,
    preserve_mode: bool = False,
    fsync: bool = True,
    reject_symlink: bool = False,
) -> None:
    """Atomically writes text to target path via atomic_write_bytes."""
    atomic_write_bytes(
        path,
        content.encode(encoding),
        mode=mode,
        preserve_mode=preserve_mode,
        fsync=fsync,
        reject_symlink=reject_symlink,
    )


def atomic_write_json(
    path: Path | str,
    data: Any,
    indent: Optional[int] = None,
    *,
    sort_keys: bool = False,
    ensure_ascii: bool = True,
    trailing_newline: bool = False,
    mode: Optional[int] = None,
    preserve_mode: bool = False,
    fsync: bool = True,
    reject_symlink: bool = False,
) -> None:
    """Atomically serializes data to JSON and persists to path."""
    content = json.dumps(data, indent=indent, sort_keys=sort_keys, ensure_ascii=ensure_ascii)
    if trailing_newline:
        content += "\n"
    atomic_write_text(
        path,
        content,
        mode=mode,
        preserve_mode=preserve_mode,
        fsync=fsync,
        reject_symlink=reject_symlink,
    )


def save_history(conv_id: str, history: List[Any], target_dir: Optional[Path] = None) -> Path:
    """
    Atomically persists session history to history_{conv_id}.json in target_dir or get_state_dir().
    Eliminates file corruption under concurrent operations.
    """
    state_dir = target_dir or get_state_dir()
    safe_id = sanitize_conv_id(conv_id)
    history_file = state_dir / f"history_{safe_id}.json"
    atomic_write_json(history_file, history)
    return history_file


def load_history(conv_id: str, target_dir: Optional[Path] = None) -> List[Any]:
    """
    Loads session history from history_{conv_id}.json. Returns empty list if missing or corrupted.
    """
    state_dir = target_dir or get_state_dir()
    safe_id = sanitize_conv_id(conv_id)
    history_file = state_dir / f"history_{safe_id}.json"
    if not history_file.exists():
        return []
    try:
        data = json.loads(history_file.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        sys.stderr.write(f"[AGYIS STATE] Warning: Failed to load history '{history_file}': {exc}\n")
        return []


def _is_protected_state_file(name: str, age_s: float) -> bool:
    """Returns True when a state file matches the hard never-delete allowlist."""
    if name in _STATE_PROTECTED_EXACT:
        return True
    if name.startswith(".wakeup_"):
        return True
    low = name.lower()
    if "pending_advis" in low or "cockpit" in low:
        return True
    if _STATE_PROTECTED_TOKEN_RE.search(low):
        return True
    if ".tmp_" in name and age_s < _ONE_HOUR_S:
        return True
    return False


def prune_state_dir(
    state_dir: Path | str | None = None,
    *,
    max_age_days: float = 7.0,
    compacted_max_age_days: float = 3.0,
    max_compacted: int = 500,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Safely prunes expired transient files and excess compacted outputs from a state directory.

    Enforces a hard never-delete allowlist for wake-up envelopes, pending advisories,
    cockpit/aff/rea/mcp state, latest compaction snapshots, test verification receipts,
    and active `.tmp_*` files younger than 1 hour.
    """
    target = Path(state_dir) if state_dir is not None else get_state_dir()
    now = time.time()
    transient_cutoff_s = max(float(max_age_days), 1.0) * _ONE_DAY_S
    compacted_cutoff_s = max(float(compacted_max_age_days), 0.0) * _ONE_DAY_S
    keep_compacted = max(0, int(max_compacted))

    pruned: List[str] = []
    compacted_pruned = 0
    transient_pruned = 0
    tmp_pruned = 0
    bytes_reclaimed = 0
    skipped_protected = 0
    errors = 0

    if not target.is_dir():
        return {
            "state_dir": str(target),
            "dry_run": dry_run,
            "pruned": pruned,
            "pruned_count": 0,
            "compacted_pruned": 0,
            "transient_pruned": 0,
            "tmp_pruned": 0,
            "bytes_reclaimed": 0,
            "skipped_protected": 0,
            "errors": 0,
        }

    def _try_unlink(path: Path, size: int, kind: str) -> None:
        nonlocal compacted_pruned, transient_pruned, tmp_pruned, bytes_reclaimed, errors
        if dry_run:
            pruned.append(str(path))
            bytes_reclaimed += size
        else:
            try:
                path.unlink(missing_ok=True)
                pruned.append(str(path))
                bytes_reclaimed += size
            except (FileNotFoundError, OSError):
                errors += 1
                return
        if kind == "compacted":
            compacted_pruned += 1
        elif kind == "transient":
            transient_pruned += 1
        else:
            tmp_pruned += 1

    compacted_survivors: List[tuple[float, str, Path, int]] = []
    try:
        with os.scandir(target) as it:
            for entry in it:
                name = entry.name
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    st = entry.stat(follow_symlinks=False)
                except (FileNotFoundError, OSError):
                    continue
                age_s = max(0.0, now - st.st_mtime)
                entry_path = Path(entry.path)
                if _is_protected_state_file(name, age_s):
                    skipped_protected += 1
                    continue

                if name.startswith("compacted_") and name.endswith(".txt"):
                    if age_s >= compacted_cutoff_s:
                        _try_unlink(entry_path, st.st_size, "compacted")
                    else:
                        compacted_survivors.append((st.st_mtime, name, entry_path, st.st_size))
                elif ".tmp_" in name and age_s >= _ONE_HOUR_S:
                    _try_unlink(entry_path, st.st_size, "tmp")
                elif name.startswith(_STATE_TRANSIENT_PREFIXES) and age_s >= transient_cutoff_s:
                    _try_unlink(entry_path, st.st_size, "transient")
    except (FileNotFoundError, OSError):
        errors += 1

    if len(compacted_survivors) > keep_compacted:
        compacted_survivors.sort(key=lambda item: (item[0], item[1]), reverse=True)
        for _, _, old_path, old_size in compacted_survivors[keep_compacted:]:
            _try_unlink(old_path, old_size, "compacted")

    return {
        "state_dir": str(target),
        "dry_run": dry_run,
        "pruned": pruned,
        "pruned_count": len(pruned),
        "compacted_pruned": compacted_pruned,
        "transient_pruned": transient_pruned,
        "tmp_pruned": tmp_pruned,
        "bytes_reclaimed": bytes_reclaimed,
        "skipped_protected": skipped_protected,
        "errors": errors,
    }


__all__ = [
    "get_state_dir",
    "sanitize_conv_id",
    "utc_now_iso",
    "atomic_write_bytes",
    "atomic_write_text",
    "atomic_write_json",
    "save_history",
    "load_history",
    "prune_state_dir",
]

