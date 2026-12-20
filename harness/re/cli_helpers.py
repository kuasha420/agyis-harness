# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared forgiving CLI helpers and safe dirtyroom.env loader for `agyis re` (PSL-RE-001)."""

from __future__ import annotations

import argparse
import contextlib
import os
from pathlib import Path
import shlex
import sqlite3
from typing import Dict, Iterator, Optional, Tuple

from harness.re.address_symbols import parse_int_address

_ALLOWED_DIRTYROOM_ENV_KEYS = frozenset({
    "AGYIS_DIRTYROOM",
    "REA_DIRTYROOM",
    "REA_GHIDRA_PROJECT_DIR",
    "REA_GHIDRA_PROJECT_NAME",
    "REA_DISASSEMBLER",
    "REA_GHIDRA_DIRECT_MOUNT",
    "AGYIS_RE_BINARY",
    "PROFILE",
})


def _candidate_env_files(root: Optional[Path]) -> Tuple[Path, ...]:
    """Return ordered candidate dirtyroom.env paths for a given root or cwd."""
    bases = []
    if root is not None:
        bases.append(Path(root))
    else:
        try:
            from harness.re.scaffold import get_dirtyroom_root

            dr = get_dirtyroom_root()
            if dr is not None:
                bases.append(dr)
        except (ImportError, OSError):
            pass
        bases.append(Path.cwd())

    seen = set()
    candidates = []
    for base in bases:
        for rel in ("dirtyroom.env", ".dirtyroom/dirtyroom.env", "dirtyroom/dirtyroom.env"):
            cand = base / rel
            key = str(cand)
            if key not in seen:
                seen.add(key)
                candidates.append(cand)
    return tuple(candidates)


def load_dirtyroom_env(root: Optional[Path] = None) -> Dict[str, str]:
    """Safely parse dirtyroom.env (`export KEY=VAL` via shlex, never shell exec).

    Applies `os.environ.setdefault(k, v)` only for allowlisted RE environment keys.
    Returns the dict of keys loaded/applied from the first readable env file found.
    """
    loaded: Dict[str, str] = {}
    for env_file in _candidate_env_files(root):
        try:
            if not env_file.is_file():
                continue
            text = env_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                tokens = shlex.split(line, comments=True, posix=True)
            except ValueError:
                continue
            if not tokens:
                continue
            if tokens[0] == "export":
                tokens = tokens[1:]
            for tok in tokens:
                if "=" not in tok:
                    continue
                key, value = tok.split("=", 1)
                key = key.strip()
                if key not in _ALLOWED_DIRTYROOM_ENV_KEYS:
                    continue
                os.environ.setdefault(key, value)
                loaded[key] = value
        return loaded
    return loaded


@contextlib.contextmanager
def dirtyroom_env_scope(root: Optional[Path] = None) -> Iterator[Dict[str, str]]:
    """Temporarily apply allowlisted dirtyroom.env keys for the duration of a block.

    Restores os.environ in finally by popping only keys newly added by load_dirtyroom_env,
    never clobbering pre-existing caller environment variables.
    """
    preexisting = set(os.environ.keys())
    loaded = load_dirtyroom_env(root=root)
    added_keys = [k for k in _ALLOWED_DIRTYROOM_ENV_KEYS if k in os.environ and k not in preexisting]
    try:
        yield loaded
    finally:
        for key in added_keys:
            os.environ.pop(key, None)


def parse_va_or_range(token: str, *, max_span: int = 4096) -> Tuple[int, Optional[int]]:
    """Parse '0x401000', '0x401000..0x401040', or '0x401000+0x40' into (start_va, span).

    Raises ValueError on invalid, negative, inverted, empty, or oversized ranges.
    """
    cleaned = (token or "").strip()
    if not cleaned:
        raise ValueError("Address token must not be empty")

    if ".." in cleaned:
        parts = cleaned.split("..")
        if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
            raise ValueError(f"Invalid address range syntax: '{token}'")
        start_va = parse_int_address(parts[0].strip())
        end_va = parse_int_address(parts[1].strip())
        if start_va is None or end_va is None or start_va < 0 or end_va < 0:
            raise ValueError(f"Invalid address range bounds: '{token}'")
        span = end_va - start_va
        if span <= 0:
            raise ValueError(f"Inverted or empty address range: '{token}'")
        if span > max_span:
            raise ValueError(f"Address range span {span} exceeds max_span {max_span}: '{token}'")
        return start_va, span

    if "+" in cleaned and not cleaned.startswith("+"):
        parts = cleaned.split("+")
        if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
            raise ValueError(f"Invalid address span syntax: '{token}'")
        start_va = parse_int_address(parts[0].strip())
        span = parse_int_address(parts[1].strip())
        if start_va is None or span is None or start_va < 0:
            raise ValueError(f"Invalid address span values: '{token}'")
        if span <= 0:
            raise ValueError(f"Non-positive address span: '{token}'")
        if span > max_span:
            raise ValueError(f"Address span {span} exceeds max_span {max_span}: '{token}'")
        return start_va, span

    va = parse_int_address(cleaned)
    if va is None or va < 0:
        raise ValueError(f"Invalid virtual address: '{token}'")
    return va, None


def resolve_binary_id_by_name(
    conn: Optional[sqlite3.Connection],
    binary_arg: Optional[str],
) -> Optional[int]:
    """Resolve binary_id from dirtyroom.db matching exact name, basename, or stem."""
    if conn is None or not binary_arg or not str(binary_arg).strip():
        return None
    raw = str(binary_arg).strip()
    target_path = Path(raw)
    target_base = target_path.name
    target_base_low = target_base.lower()
    target_stem_low = target_path.stem.lower()

    try:
        rows = conn.execute("SELECT id, name FROM binaries").fetchall()
    except sqlite3.Error:
        return None

    for bid, name in rows:
        if name == raw:
            return int(bid)
    for bid, name in rows:
        if name == target_base or Path(name).name == target_base:
            return int(bid)
    for bid, name in rows:
        if Path(name).name.lower() == target_base_low:
            return int(bid)
    for bid, name in rows:
        if Path(name).stem.lower() == target_stem_low:
            return int(bid)
    return None


def add_binary_flag(parser: argparse.ArgumentParser) -> None:
    """Register forgiving '--binary', '--bin', '-b' -> dest='binary'."""
    parser.add_argument(
        "--binary",
        "--bin",
        "-b",
        dest="binary",
        default=None,
        help="Target binary name or path",
    )


def add_limit_flag(parser: argparse.ArgumentParser, default: Optional[int] = 50) -> None:
    """Register forgiving '--limit', '-n', '--count', '--lines' -> dest='limit'."""
    parser.add_argument(
        "--limit",
        "-n",
        "--count",
        "--lines",
        dest="limit",
        type=int,
        default=default,
        help="Maximum number of results to return",
    )


__all__ = [
    "add_binary_flag",
    "add_limit_flag",
    "dirtyroom_env_scope",
    "load_dirtyroom_env",
    "parse_va_or_range",
    "resolve_binary_id_by_name",
]
