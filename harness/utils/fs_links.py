# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Cross-platform symlink, NTFS junction, and NTFS hardlink helpers."""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import subprocess
import sys
from typing import Optional


def is_junction(path: Path) -> bool:
    """Return True when ``path`` is a Windows NTFS directory junction."""
    checker = getattr(path, "is_junction", None)
    if callable(checker):
        try:
            return bool(checker())
        except OSError:
            return False
    return False


def is_link_or_junction(path: Path) -> bool:
    """Return True when ``path`` is a POSIX/Windows symlink or NTFS directory junction."""
    try:
        return path.is_symlink() or is_junction(path)
    except OSError:
        return False


def unlink_link_or_junction(path: Path) -> None:
    """Remove a symlink or NTFS junction without deleting the target's contents."""
    if is_junction(path) and not path.is_symlink():
        os.rmdir(path)
    elif path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def same_link_target(link_path: Path, canonical_target: Path) -> bool:
    """Return True when ``link_path`` already points to (or is hardlinked with) ``canonical_target``."""
    try:
        if is_link_or_junction(link_path):
            return link_path.resolve() == canonical_target.resolve()
        if sys.platform == "win32" and link_path.is_file() and canonical_target.is_file():
            return os.path.samefile(link_path, canonical_target)
    except OSError:
        return False
    return False


def create_platform_link(link_path: Path, target_path: Path) -> str:
    """Create a symlink, falling back on unprivileged Windows to NTFS junction (dir) or hardlink (file).

    Returns one of: ``"symlink"``, ``"junction"``, ``"hardlink"``, or ``"copied"``.
    """
    is_dir = target_path.is_dir()
    try:
        link_path.symlink_to(target_path, target_is_directory=is_dir)
        return "symlink"
    except OSError:
        if sys.platform != "win32":
            raise

    if is_dir:
        link_str = str(link_path)
        target_str = str(target_path.resolve())
        if not any(ch in link_str or ch in target_str for ch in ("\r", "\n", "\x00")):
            ps_bin = shutil.which("powershell") or shutil.which("pwsh") or "powershell"
            ps_env = {**os.environ, "_AGYIS_LINK": link_str, "_AGYIS_TARGET": target_str}
            try:
                proc = subprocess.run(
                    [
                        ps_bin,
                        "-NoProfile",
                        "-NonInteractive",
                        "-Command",
                        "New-Item -ItemType Junction -Path $env:_AGYIS_LINK -Target $env:_AGYIS_TARGET | Out-Null",
                    ],
                    env=ps_env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                if proc.returncode == 0 and (link_path.exists() or is_junction(link_path)):
                    return "junction"
            except (subprocess.SubprocessError, OSError):
                pass
        shutil.copytree(target_path, link_path)
        return "copied"

    try:
        os.link(target_path, link_path)
        return "hardlink"
    except OSError:
        shutil.copy2(target_path, link_path)
        return "copied"


def resolve_git_symlink_stub(path: Path, base_dir: Optional[Path] = None) -> Path:
    """Resolve a Windows Git non-symlink text stub (single-line relative path) to its target."""
    if not path.is_file() or path.is_symlink():
        return path
    try:
        if path.stat().st_size > 256:
            return path
        stub = path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return path
    if (
        not stub
        or "\x00" in stub
        or "\n" in stub
        or "\r" in stub
        or stub.startswith(("{", "[", "#", "<", "/", "\\"))
    ):
        return path
    stub_path = Path(stub)
    if (
        stub_path.is_absolute()
        or PurePosixPath(stub).is_absolute()
        or PureWindowsPath(stub).is_absolute()
        or (stub_path.parts and ":" in stub_path.parts[0])
    ):
        return path
    anchor = base_dir or path.parent
    try:
        root = anchor.resolve()
        cand = path.parent / stub
        cand_resolved = cand.resolve()
    except (OSError, ValueError):
        return path
    if not cand_resolved.is_relative_to(root):
        return path
    return Path(os.path.normpath(cand)) if cand_resolved.exists() else path


def resolve_distributable_item(
    source_dir: Path,
    item_name: str,
    fallback_parts: Optional[tuple[str, ...]],
    *,
    expect_dir: bool,
) -> Optional[Path]:
    """Resolve a distributable plugin item, handling Windows non-symlink Git checkouts."""
    direct = source_dir / item_name
    fallback = source_dir.joinpath(*fallback_parts) if fallback_parts is not None else None
    if direct.exists():
        if expect_dir:
            if direct.is_dir():
                return direct
            return fallback if (fallback is not None and fallback.is_dir()) else None
        if direct.is_file():
            resolved_stub = resolve_git_symlink_stub(direct, base_dir=source_dir)
            if resolved_stub != direct and resolved_stub.is_file():
                return resolved_stub
            return direct
    if fallback is not None and fallback.exists():
        return fallback
    return None


__all__ = [
    "create_platform_link",
    "is_junction",
    "is_link_or_junction",
    "resolve_distributable_item",
    "resolve_git_symlink_stub",
    "same_link_target",
    "unlink_link_or_junction",
]
