# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Pure-stdlib PYTHONPATH propagation helpers for Agyis subprocess spawns.

Zero internal ``harness`` imports so any launcher, daemon, or hook helper
can import this module safely even under ``PYTHONSAFEPATH=1``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, Mapping, Optional


def resolve_harness_root() -> Path:
    """Return the root directory containing the ``harness`` package."""
    return Path(__file__).resolve().parents[2]


def with_harness_pythonpath(
    env: Optional[Mapping[str, str]] = None,
    root: Optional[Path] = None,
) -> Dict[str, str]:
    """Return a copy of ``env`` with ``root`` prepended idempotently to ``PYTHONPATH``."""
    out: Dict[str, str] = dict(os.environ if env is None else env)
    target = Path(root) if root is not None else resolve_harness_root()
    target_str = str(target)

    existing_raw = out.get("PYTHONPATH", "")
    parts = [p for p in existing_raw.split(os.pathsep) if p]

    if target_str not in parts:
        parts.insert(0, target_str)
    out["PYTHONPATH"] = os.pathsep.join(parts)
    return out


__all__ = [
    "resolve_harness_root",
    "with_harness_pythonpath",
]
