# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Scoped `0600` per-session remote board connection descriptor helpers (#203)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable, Dict, Mapping, Optional

from harness.utils.state import atomic_write_json, utc_now_iso


def resolve_descriptor_path(
    default_dir_fn: Callable[[], Path],
    env: Optional[Mapping[str, str]] = None,
) -> Path:
    """Return the scoped remote board descriptor path (`0600`, never argv/logs)."""
    src = os.environ if env is None else env
    override = str(src.get("AGYIS_FLEET_REMOTE_DESCRIPTOR") or "").strip()
    return Path(override) if override else (default_dir_fn() / "remote_board.json")


def write_descriptor(
    target: Path,
    *,
    board_url: str,
    token: str,
    fleet_id: str,
    worker: str = "",
    expires_at: str = "",
    validate_url_fn: Callable[[str], Any],
) -> Path:
    """Atomically write a `0600` per-session remote board descriptor."""
    validate_url_fn(board_url)
    clean_tok = str(token or "").strip()
    clean_fid = str(fleet_id or "").strip()
    if not clean_tok:
        raise ValueError("Descriptor token must not be empty.")
    if not clean_fid:
        raise ValueError("Descriptor fleet_id must not be empty.")
    payload: Dict[str, Any] = {
        "board_url": str(board_url).strip().rstrip("/"),
        "token": clean_tok,
        "fleet_id": clean_fid,
        "worker": str(worker or "").strip(),
        "created_at": utc_now_iso(),
    }
    if str(expires_at or "").strip():
        payload["expires_at"] = str(expires_at).strip()
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(target, payload)
    if os.name == "posix":
        os.chmod(target, 0o600)
    return target


def cleanup_descriptor(target: Path, *, fleet_id: str = "") -> bool:
    """Remove a remote board descriptor, optionally scoped to a matching `fleet_id`."""
    if not target.is_file():
        return False
    expected_fid = str(fleet_id or "").strip()
    if expected_fid:
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        if isinstance(raw, dict) and str(raw.get("fleet_id") or "").strip() != expected_fid:
            return False
    try:
        target.unlink()
        return True
    except OSError:
        return False


__all__ = [
    "cleanup_descriptor",
    "resolve_descriptor_path",
    "write_descriptor",
]
