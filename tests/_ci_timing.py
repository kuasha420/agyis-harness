# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared CI/platform/xdist timing budget helper for hermetic tests.

Keeps bare-metal local Linux latency budgets strictly unchanged while granting
deterministic headroom on throttled CI runners, macOS, Windows, and parallel
pytest-xdist workers.
"""

from __future__ import annotations

import os
import sys

_FALSEY_ENV = frozenset({"", "0", "false", "no", "off"})


def _is_truthy_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() not in _FALSEY_ENV


def is_ci() -> bool:
    """Return True when running inside a CI environment (CI / GITHUB_ACTIONS)."""
    return _is_truthy_env("CI") or _is_truthy_env("GITHUB_ACTIONS")


def is_xdist_worker() -> bool:
    """Return True when running inside a pytest-xdist worker process."""
    return bool(os.environ.get("PYTEST_XDIST_WORKER", "").strip())


def ci_budget(
    local_budget: float,
    *,
    ci_multiplier: float = 4.0,
    macos_multiplier: float = 3.0,
    win_multiplier: float = 8.0,
    xdist_multiplier: float = 2.0,
    floor: float = 0.0,
) -> float:
    """Return a jitter-safe wall-clock budget derived from ``local_budget``.

    On bare-metal local Linux (not CI, not macOS, not Windows, not xdist),
    returns ``float(local_budget)`` strictly unchanged.
    """
    base = float(local_budget)
    mult = 1.0
    if is_ci():
        mult = max(mult, float(ci_multiplier))
    if sys.platform == "darwin":
        mult = max(mult, float(macos_multiplier))
    if os.name == "nt":
        mult = max(mult, float(win_multiplier))
    if is_xdist_worker():
        mult *= float(xdist_multiplier)
    if mult <= 1.0:
        return base
    return max(base * mult, float(floor))
