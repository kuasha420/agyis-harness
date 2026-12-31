# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Workstation runtime diagnostic & auto-healing CLI command (ADR-014).
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from harness.runtime import doctor
from harness.utils import theme

DEFAULT_MATRIX = Path(__file__).resolve().parent.parent / "runtime" / "matrix.json"


def cmd_doctor(args: argparse.Namespace) -> int:
    """Executes the workstation runtime audit, cache/prefix hygiene audit, anti-synthetic smell audit, and optional auto-healing."""
    if getattr(args, "cache", False):
        from harness.runtime.prefix_audit import execute_prefix_audit_cli

        ws_root = Path(args.workspace).resolve() if getattr(args, "workspace", None) else Path.cwd().resolve()
        raw_cfg = getattr(args, "config_dir", None)
        cfg_dir = Path(raw_cfg).expanduser().resolve() if raw_cfg else None
        return execute_prefix_audit_cli(
            workspace_root=ws_root,
            config_dir=cfg_dir,
            as_json=bool(getattr(args, "json", False)),
        )

    if getattr(args, "anti_synthetic", False):
        from harness.test_smells.test_smells import run_anti_synthetic_doctor
        test_path = getattr(args, "test_path", None)
        as_json = getattr(args, "json", False)
        return run_anti_synthetic_doctor(
            target_path=test_path,
            as_json=as_json,
        )

    matrix_path = Path(args.matrix) if getattr(args, "matrix", None) else DEFAULT_MATRIX
    if not matrix_path.exists():
        pkg_matrix = Path(__file__).resolve().parent.parent / "runtime" / "matrix.json"
        if pkg_matrix.exists():
            matrix_path = pkg_matrix
        else:
            sys.stderr.write(theme.badge("FAIL", f"matrix.json not found at {matrix_path}", stream=sys.stderr) + "\n")
            return 1

    rea_flag = bool(getattr(args, "rea", False))
    re_tool = bool(getattr(args, "re_toolchain", False) or getattr(args, "re", False))
    ws_root = Path(args.workspace).resolve() if getattr(args, "workspace", None) else Path.cwd().resolve()
    raw_cfg = getattr(args, "config_dir", None)
    cfg_dir = Path(raw_cfg).expanduser().resolve() if raw_cfg else None
    cli_kwargs = {
        "workspace_root": ws_root,
        "rea": rea_flag,
        "re_toolchain": re_tool,
        "cua": bool(getattr(args, "cua", False)),
        "heal": bool(getattr(args, "heal", False)),
        "as_json": bool(getattr(args, "json", False)),
    }
    if cfg_dir is not None:
        cli_kwargs["config_dir"] = cfg_dir
    return doctor.execute_doctor_cli(matrix_path, **cli_kwargs)
