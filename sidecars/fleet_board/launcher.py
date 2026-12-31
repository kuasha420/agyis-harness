#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Stdlib launcher shim for the native `sidecar://agyis-harness/fleet_board/` Aux Pane."""

from __future__ import annotations

import os
from pathlib import Path
import sys


def _bootstrap() -> int:
    plugin_root = Path(__file__).resolve().parents[2]
    root_str = str(plugin_root)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    if sys.version_info < (3, 12):  # agyis: no-mutant py39 bootstrap guard unreachable on CPython >=3.12
        from harness.py_bootstrap import maybe_reexec_python312

        maybe_reexec_python312()  # agyis: no-mutant py39 bootstrap guard unreachable on CPython >=3.12
    os.environ.setdefault("AGYIS_PLUGIN_ROOT", root_str)
    from harness.fleet.board_server import main

    return main()


if __name__ == "__main__":
    raise SystemExit(_bootstrap())
