# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Safe filesystem path helpers resilient to deleted or unlinked CWDs."""

from __future__ import annotations

from pathlib import Path
from typing import Optional


def safe_cwd(fallback: Optional[Path] = None) -> Path:
    """Return Path.cwd(), falling back to `fallback` or Path.home() on FileNotFoundError/OSError."""
    try:
        return Path.cwd()
    except (FileNotFoundError, OSError):
        return fallback if fallback is not None else Path.home()


__all__ = ["safe_cwd"]
