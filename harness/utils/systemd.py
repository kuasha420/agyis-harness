# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared user-level systemd unit formatting and systemctl helpers."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from typing import Optional, Sequence, Union


def get_user_systemd_dir(custom_dir: Optional[Union[str, Path]] = None) -> Path:
    """Return the destination directory for user systemd unit and timer files."""
    if custom_dir is not None:
        return Path(custom_dir)
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    base_dir = Path(xdg_config) if xdg_config else Path.home() / ".config"
    return base_dir / "systemd" / "user"


def quote_systemd_token(value: str) -> str:
    """Quote a systemd path/argument if it contains whitespace or metacharacters."""
    if not value:
        return '""'
    if any(ch.isspace() or ch in ('"', "'", "\\", ";") for ch in value):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def format_systemd_env(key: str, value: str) -> str:
    """Format a systemd Environment= directive with specifier escaping and full quoting."""
    escaped_val = value.replace("%", "%%")
    return f"Environment={quote_systemd_token(f'{key}={escaped_val}')}"


def is_transient_working_dir(path: Path) -> bool:
    """Return True if path resides inside a transient worktree, site-packages, plugin, or temp dir."""
    parts = {p.lower() for p in path.parts}
    norm = path.as_posix().lower()
    return (
        bool(parts.intersection({"worktrees", "site-packages", "dist-packages", "plugins"}))
        or "/.gemini/config/plugins" in norm
        or norm.startswith(("/tmp/", "/private/tmp/", "/var/folders/", "/private/var/folders/"))
    )


def run_user_systemctl(
    args: Sequence[str],
    *,
    timeout: float = 15.0,
) -> subprocess.CompletedProcess[str]:
    """Invoke `systemctl --user` with standard timeout and output capture."""
    if not shutil.which("systemctl"):
        raise FileNotFoundError("systemctl executable not found in PATH")
    return subprocess.run(
        ["systemctl", "--user", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


__all__ = [
    "format_systemd_env",
    "get_user_systemd_dir",
    "is_transient_working_dir",
    "quote_systemd_token",
    "run_user_systemctl",
]
