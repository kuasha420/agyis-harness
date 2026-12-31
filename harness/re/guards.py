# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared RE large-binary and Ghidra .gpr pre-analysis guards (PSL-RE-001 / PSL-INV-009 §1)."""

from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path
import sqlite3
from typing import Optional

from harness.re.registry import resolve_nondot_ghidra_dir

LARGE_BINARY_THRESHOLD_BYTES: int = 10 * 1024 * 1024


def dir_has_gpr(path: Optional[Path]) -> bool:
    """Return True when path is an existing directory containing at least one *.gpr file."""
    if path is None:
        return False
    try:
        return path.is_dir() and any(path.glob("*.gpr"))
    except OSError:
        return False


def has_preanalyzed_gpr(
    binary_path: Path,
    *,
    dirtyroom_root: Optional[Path] = None,
    workspace_dir: Optional[Path] = None,
    check_db: bool = True,
    binary_in_db: bool = False,
) -> bool:
    """Return True if a Ghidra .gpr project exists covering binary_path (PSL-INV-009 §1)."""
    cand_dirs: list[Path] = []
    env_dir = (os.environ.get("REA_GHIDRA_PROJECT_DIR") or "").strip()
    if env_dir:
        cand_dirs.append(Path(env_dir))

    dr = Path(dirtyroom_root) if dirtyroom_root is not None else None
    ws = Path(workspace_dir) if workspace_dir is not None else Path.cwd()
    if dr is not None:
        nondot = resolve_nondot_ghidra_dir(dr)
        if nondot is not None:
            cand_dirs.append(nondot)
        cand_dirs.append(dr / "ghidra")
        if dr.parent:
            cand_dirs.append(dr.parent / "dirtyroom" / "ghidra")
    cand_dirs.extend([ws / ".dirtyroom" / "ghidra", ws / "dirtyroom" / "ghidra"])

    for env_file in (
        ([dr / "dirtyroom.env", dr / ".env"] if dr is not None else [])
        + [ws / ".dirtyroom" / "dirtyroom.env", ws / ".env"]
    ):
        if env_file.is_file():
            try:
                for raw in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                    line = raw.strip()
                    if line.startswith("REA_GHIDRA_PROJECT_DIR="):
                        val = line.split("=", 1)[1].strip().strip('"').strip("'")
                        if val:
                            cand_dirs.append(Path(val))
            except OSError:
                pass

    in_db = bool(binary_in_db)
    if check_db and not in_db and dr is not None:
        db_file = dr / "symbols" / "dirtyroom.db"
        if db_file.is_file():
            try:
                with closing(sqlite3.connect(str(db_file), timeout=1.0)) as conn:
                    row = conn.execute("SELECT 1 FROM binaries WHERE name = ? LIMIT 1", (binary_path.name,)).fetchone()
                    in_db = row is not None
            except sqlite3.Error:
                pass

    seen: set[str] = set()
    env_resolved = Path(env_dir) if env_dir else None
    for cd in cand_dirs:
        key = str(cd)
        if key in seen:
            continue
        seen.add(key)
        if not dir_has_gpr(cd):
            continue
        try:
            gprs = list(cd.glob("*.gpr"))
            bp_res = binary_path.resolve()
            if bp_res.is_relative_to(cd.parent.resolve()) or (dr is not None and bp_res.is_relative_to(dr.parent.resolve())):
                return True
        except (ValueError, OSError):
            gprs = []
        if any(g.stem.lower() == binary_path.stem.lower() for g in gprs) or in_db:
            return True
        if env_resolved is not None and cd == env_resolved:
            return True
    return False


def check_large_binary_preanalysis(
    binary_path: Optional[Path],
    *,
    dirtyroom_root: Optional[Path] = None,
    workspace_dir: Optional[Path] = None,
    check_db: bool = True,
    binary_in_db: bool = False,
    threshold_bytes: int = LARGE_BINARY_THRESHOLD_BYTES,
) -> Optional[str]:
    """Return a violation message if binary_path exceeds threshold_bytes without a .gpr cache."""
    if binary_path is None or not binary_path.is_file():
        return None
    try:
        file_size = binary_path.stat().st_size
    except OSError:
        return None
    if file_size <= threshold_bytes:
        return None
    if has_preanalyzed_gpr(
        binary_path,
        dirtyroom_root=dirtyroom_root,
        workspace_dir=workspace_dir,
        check_db=check_db,
        binary_in_db=binary_in_db,
    ):
        return None
    size_mb = file_size / (1024 * 1024)
    return (
        f"PSL-INV-009 §1 Violation: Target binary '{binary_path.name}' exceeds 10MB "
        f"({size_mb:.1f}MB) and is not pre-analyzed. Run 'agyis re preanalyze {binary_path.name}' "
        "first to prevent decompiler timeout."
    )


__all__ = [
    "LARGE_BINARY_THRESHOLD_BYTES",
    "check_large_binary_preanalysis",
    "dir_has_gpr",
    "has_preanalyzed_gpr",
]
