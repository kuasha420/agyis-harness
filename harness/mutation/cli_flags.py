# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""CLI flag registration for diff-aware micro-mutation scoping and sampling."""

from __future__ import annotations

import argparse


def register_mutation_test_flags(parser: argparse.ArgumentParser) -> None:
    """Register mutation scoping and sampling flags onto the `test` subparser."""
    parser.add_argument(
        "--staged",
        "--cached",
        dest="staged",
        action="store_true",
        help="Scope --mutation strictly to staged index changes (git diff --cached)",
    )
    parser.add_argument(
        "--working-tree",
        dest="working_tree",
        action="store_true",
        help="Force full uncommitted working-tree diff (git diff HEAD) even when staged changes exist",
    )
    parser.add_argument(
        "--files",
        action="append",
        default=None,
        metavar="PATH",
        help="Restrict --mutation to specific file paths (repeatable or comma-separated)",
    )
    parser.add_argument(
        "--max-mutants",
        type=int,
        default=None,
        metavar="N",
        help="Maximum mutants executed per run (default 10, clamped >= 1)",
    )
    parser.add_argument(
        "--all-mutants",
        action="store_true",
        help="Run all selected mutants without failing fast on the first surviving mutant",
    )
    parser.add_argument(
        "--sample",
        choices=["stratified", "none"],
        default="stratified",
        help="Sampling strategy when candidate count exceeds --max-mutants",
    )
    parser.add_argument(
        "--strict-cap",
        action="store_true",
        help="Fail fast with exit 1 when candidates exceed --max-mutants (equivalent to --sample none)",
    )
    parser.add_argument(
        "--risk-only",
        dest="risk_only",
        action="store_true",
        help="Skip --mutation cleanly when the active policy profile or diff touches zero risk paths",
    )
    parser.add_argument(
        "--force",
        dest="force",
        action="store_true",
        help="Force --mutation even when --risk-only or policy profile would skip it",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Explicit per-run timeout in seconds for baseline and mutant test execution (default: auto-scale 3x baseline, min 10s)",
    )
