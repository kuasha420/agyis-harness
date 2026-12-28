# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared REA subprocess environment and Ghidra direct-mount var builders (PSL-RE-001)."""

from __future__ import annotations

import os
from pathlib import Path
import shlex
from typing import Dict, Mapping, Optional

from harness.re.registry import resolve_nondot_ghidra_dir


def resolve_ghidra_project_vars(
    dirtyroom_root: Optional[Path],
    *,
    prefer_nondot: bool = True,
) -> Dict[str, str]:
    """Resolve REA_GHIDRA_PROJECT_{DIR,NAME,PATH} vars for a dirtyroom root."""
    if dirtyroom_root is None:
        return {}
    dr = Path(dirtyroom_root)
    ghidra_dir = (resolve_nondot_ghidra_dir(dr) or (dr / "ghidra")) if prefer_nondot else (dr / "ghidra")
    if not ghidra_dir.is_dir():
        return {}
    out: Dict[str, str] = {"REA_GHIDRA_PROJECT_DIR": str(ghidra_dir)}
    try:
        gprs = sorted(ghidra_dir.glob("*.gpr"))
    except OSError:
        gprs = []
    if gprs:
        out["REA_GHIDRA_PROJECT_NAME"] = gprs[0].stem
        out["REA_GHIDRA_PROJECT_PATH"] = str(gprs[0])
    return out


def build_rea_subprocess_env(
    dirtyroom_root: Optional[Path] = None,
    *,
    base_env: Optional[Mapping[str, str]] = None,
    program_name: Optional[str] = None,
    clear_program_name: bool = False,
    include_mcp_schema_profiles: bool = False,
    detect_ghidra_install: bool = False,
) -> Dict[str, str]:
    """Build a consistent subprocess environment configured for REA direct-mount Ghidra cache."""
    env = dict(base_env) if base_env is not None else os.environ.copy()

    if detect_ghidra_install and not env.get("GHIDRA_INSTALL_DIR"):
        for cand in (Path("/opt/ghidra"), Path("/opt/homebrew/opt/ghidra"), Path("/usr/local/opt/ghidra"), Path.home() / "ghidra"):
            if cand.is_dir():
                env["GHIDRA_INSTALL_DIR"] = str(cand)
                break

    if clear_program_name:
        env.pop("REA_GHIDRA_PROGRAM_NAME", None)
    elif program_name:
        env.setdefault("REA_GHIDRA_PROGRAM_NAME", program_name)

    if dirtyroom_root is not None:
        dr = Path(dirtyroom_root)
        env["AGYIS_DIRTYROOM"] = str(dr)
        env.update(resolve_ghidra_project_vars(dr, prefer_nondot=True))

    env.setdefault("REA_GHIDRA_DIRECT_MOUNT", "1")
    if include_mcp_schema_profiles:
        env["REA_MCP_INPUT_SCHEMA_PROFILE"] = "full"
        env["REA_MCP_OUTPUT_SCHEMA_PROFILE"] = "off"
    return env


def format_rea_shell_env_prefix(dirtyroom_root: Optional[Path]) -> Optional[str]:
    """Format a POSIX shell-quoted env prefix for direct-mount REA CLI invocations."""
    if dirtyroom_root is None:
        return None
    proj_vars = resolve_ghidra_project_vars(dirtyroom_root, prefer_nondot=True)
    if not proj_vars:
        return None
    parts = [f"{k}={shlex.quote(v)}" for k, v in proj_vars.items()]
    parts.append("REA_GHIDRA_DIRECT_MOUNT=1")
    return " ".join(parts)


__all__ = [
    "build_rea_subprocess_env",
    "format_rea_shell_env_prefix",
    "resolve_ghidra_project_vars",
]
