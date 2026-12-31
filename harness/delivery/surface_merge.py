# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Non-destructive surface file backup and merge helpers (ADR-030).

Preserves pre-existing regular files (`mcp_config.json`, `hooks.json`,
`AGENTS.md`) under Antigravity surfaces by backing them up with a timestamped
``.pre-agyis.<ts>.bak`` suffix and merging user entries into canonical config
before symlinking.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
from typing import Any, Dict, Optional

from harness.utils.fs_links import is_link_or_junction

_DEFAULT_AGENTS_MD = "# Global Agent Rules\n"


def _make_backup_path(surface_file: Path) -> Path:
    """Build a unique timestamped ``.pre-agyis.<ts>.bak`` path next to ``surface_file``."""
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    cand = surface_file.parent / f"{surface_file.name}.pre-agyis.{ts}.bak"
    if not cand.exists():
        return cand
    counter = 1
    while True:
        alt = surface_file.parent / f"{surface_file.name}.pre-agyis.{ts}.{counter}.bak"
        if not alt.exists():
            return alt
        counter += 1


def _backup_surface_file(
    surface_file: Path,
    *,
    mode: Optional[int] = None,
    dry_run: bool = False,
) -> Path:
    """Create a timestamped backup copy of ``surface_file`` in the same directory."""
    bak_path = _make_backup_path(surface_file)
    if not dry_run:
        if mode is not None:
            raw_bytes = surface_file.read_bytes()
            fd = os.open(bak_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw_bytes)
            try:
                os.chmod(bak_path, mode)
            except OSError:
                pass
        else:
            shutil.copy2(surface_file, bak_path)
    return bak_path


def _deep_merge_json_dicts(canonical: Dict[str, Any], existing: Dict[str, Any]) -> Dict[str, Any]:
    """Deep-merge ``existing`` user JSON into ``canonical`` without dropping user keys.

    For nested dicts, merges recursively. For lists under the same key, appends
    non-duplicate items from ``existing``. For other conflicting keys, canonical
    values win while all keys unique to ``existing`` are preserved.
    """
    merged: Dict[str, Any] = dict(canonical)
    for key, existing_val in existing.items():
        if key not in merged:
            merged[key] = existing_val
        elif isinstance(merged[key], dict) and isinstance(existing_val, dict):
            merged[key] = _deep_merge_json_dicts(merged[key], existing_val)
        elif isinstance(merged[key], list) and isinstance(existing_val, list):
            combined = list(merged[key])
            for item in existing_val:
                if item not in combined:
                    combined.append(item)
            merged[key] = combined
    return merged


def _write_json_file(path: Path, data: Dict[str, Any], *, mode: Optional[int] = None) -> None:
    """Write JSON atomically using temp file + os.replace with optional chmod."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.agyis.tmp"
    payload = json.dumps(data, indent=2) + "\n"
    if mode is not None:
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        try:
            os.chmod(tmp_path, mode)
        except OSError:
            pass
    else:
        tmp_path.write_text(payload, encoding="utf-8")
    os.replace(tmp_path, path)
    if mode is not None:
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def _merge_json_surface_file(
    surface_file: Path,
    canonical_file: Path,
    *,
    mode: Optional[int] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Safely parse and deep-merge ``mcp_config.json`` or ``hooks.json`` into canonical."""
    try:
        existing_data = json.loads(surface_file.read_text(encoding="utf-8"))
        if not isinstance(existing_data, dict):
            return {"ok": False, "merged": False, "reason": "non_dict_surface_json"}
    except (OSError, json.JSONDecodeError, ValueError):
        return {"ok": False, "merged": False, "reason": "invalid_surface_json"}

    try:
        if canonical_file.exists():
            canonical_data = json.loads(canonical_file.read_text(encoding="utf-8"))
            if not isinstance(canonical_data, dict):
                return {"ok": False, "merged": False, "reason": "non_dict_canonical_json"}
        else:
            canonical_data = {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {"ok": False, "merged": False, "reason": "invalid_canonical_json"}

    merged_data = _deep_merge_json_dicts(canonical_data, existing_data)
    changed = merged_data != canonical_data

    if not dry_run and (changed or not canonical_file.exists()):
        _write_json_file(canonical_file, merged_data, mode=mode)
    elif not dry_run and mode is not None and canonical_file.exists():
        try:
            os.chmod(canonical_file, mode)
        except OSError:
            pass

    return {"ok": True, "merged": changed}


def _merge_agents_md_surface_file(
    surface_file: Path,
    canonical_file: Path,
    *,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Append non-default pre-existing surface ``AGENTS.md`` content into canonical."""
    try:
        surface_text = surface_file.read_text(encoding="utf-8")
    except OSError:
        return {"ok": False, "merged": False, "reason": "unreadable_surface_file"}

    stripped_surface = surface_text.strip()
    if not stripped_surface or stripped_surface == _DEFAULT_AGENTS_MD.strip():
        return {"ok": True, "merged": False}

    try:
        canonical_text = canonical_file.read_text(encoding="utf-8") if canonical_file.exists() else _DEFAULT_AGENTS_MD
    except OSError:
        return {"ok": False, "merged": False, "reason": "unreadable_canonical_file"}

    if stripped_surface in canonical_text:
        return {"ok": True, "merged": False}

    section_header = f"<!-- Migrated from pre-existing {surface_file} -->"
    section_footer = "<!-- End migrated AGENTS.md -->"
    sep = "\n\n" if canonical_text.endswith("\n") else "\n\n"
    updated = f"{canonical_text.rstrip()}{sep}{section_header}\n{stripped_surface}\n{section_footer}\n"

    if not dry_run:
        canonical_file.parent.mkdir(parents=True, exist_ok=True)
        canonical_file.write_text(updated, encoding="utf-8")

    return {"ok": True, "merged": True}


def migrate_surface_regular_file(
    surface_file: Path,
    canonical_file: Path,
    item_name: str,
    *,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Back up and non-destructively merge a pre-existing regular surface file.

    Returns a metadata dict containing:
    - ``should_link``: True when it is safe to replace ``surface_file`` with a symlink
    - ``merged``: True when user content was merged into ``canonical_file``
    - ``backup``: backup path string (or None when not created in dry-run)
    - ``skipped_reason``: optional string explaining why symlink/merge was skipped
    """
    is_mcp = item_name == "mcp_config.json"
    file_mode = 0o600 if is_mcp else None

    if dry_run:
        bak_preview = _make_backup_path(surface_file)
        if item_name in ("mcp_config.json", "hooks.json"):
            res = _merge_json_surface_file(surface_file, canonical_file, mode=file_mode, dry_run=True)
        elif item_name == "AGENTS.md":
            res = _merge_agents_md_surface_file(surface_file, canonical_file, dry_run=True)
        else:
            res = {"ok": True, "merged": False}
        if not res.get("ok"):
            return {
                "should_link": False,
                "merged": False,
                "backup": str(bak_preview),
                "skipped_reason": res.get("reason", "merge_failed"),
            }
        return {
            "should_link": True,
            "merged": bool(res.get("merged")),
            "backup": str(bak_preview),
            "skipped_reason": None,
        }

    bak_path = _backup_surface_file(surface_file, mode=file_mode, dry_run=False)

    if item_name in ("mcp_config.json", "hooks.json"):
        res = _merge_json_surface_file(surface_file, canonical_file, mode=file_mode, dry_run=False)
    elif item_name == "AGENTS.md":
        res = _merge_agents_md_surface_file(surface_file, canonical_file, dry_run=False)
    else:
        res = {"ok": True, "merged": False}

    if not res.get("ok"):
        return {
            "should_link": False,
            "merged": False,
            "backup": str(bak_path),
            "skipped_reason": res.get("reason", "merge_failed"),
        }

    surface_file.unlink()
    return {
        "should_link": True,
        "merged": bool(res.get("merged")),
        "backup": str(bak_path),
        "skipped_reason": None,
    }


def verify_target_path_safety(
    source_dir: Path,
    target_dir: Path,
    *,
    allow_self_target: bool = False,
) -> None:
    """Validate that ``target_dir`` does not equal or contain ``source_dir``.

    When ``source_dir`` is an installed standalone plugin directory (contains
    ``plugin.json`` and neither ``pyproject.toml`` nor ``.git``), callers such
    as ``PluginInstaller.__init__`` and ``uninstall()`` may pass
    ``allow_self_target=True`` so a user can uninstall the plugin using its own
    CLI. Repo roots and ``install()`` remain strictly forbidden.
    """
    resolved_source = source_dir.resolve()
    is_source_repo = (
        (resolved_source / "pyproject.toml").is_file()
        or (resolved_source / ".git").exists()
    )
    is_installed_plugin = (
        not is_source_repo and (resolved_source / "plugin.json").is_file()
    )

    if is_link_or_junction(target_dir):
        link_location = target_dir.parent.resolve() / target_dir.name
        if link_location == resolved_source or resolved_source.is_relative_to(link_location):
            raise ValueError("Target cannot be or contain source repository root")
        return

    resolved_target = target_dir.resolve()
    if resolved_target == resolved_source:
        if allow_self_target and is_installed_plugin:
            return
        raise ValueError("Target cannot be or contain source repository root")
    if resolved_source.is_relative_to(resolved_target):
        raise ValueError("Target cannot be or contain source repository root")


__all__ = [
    "migrate_surface_regular_file",
    "verify_target_path_safety",
]
