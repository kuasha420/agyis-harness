# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Command-line interface for ``pipeline.microblog``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from .builder import build_site


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="python3 -m pipeline.microblog",
        description="Config-driven pure-stdlib static microblog generator.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to blog.toml site manifest.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify generated files match sources byte-for-byte without writing.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the microblog CLI and return a POSIX exit code."""
    args = build_parser().parse_args(argv)
    exit_code, drifted = build_site(args.config, check=args.check)
    if args.check:
        if exit_code != 0:
            print("Microblog drift detected:", file=sys.stderr)
            for path in drifted:
                print(f"  - {path}", file=sys.stderr)
            return exit_code
        print("Microblog check PASS: all generated artifacts match sources.")
        return 0
    if drifted:
        print(f"Microblog build updated {len(drifted)} file(s).")
    else:
        print("Microblog build: all artifacts already up to date.")
    return 0
