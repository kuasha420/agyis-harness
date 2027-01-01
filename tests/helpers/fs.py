# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Cross-platform filesystem and SQLite temp directory cleanup helpers."""

from __future__ import annotations

import gc
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest


def symlink_or_skip(
    test_case: unittest.TestCase,
    link_path: Path,
    target_path: Path,
    *,
    target_is_directory: bool | None = None,
) -> None:
    """Create a symlink, or skip gracefully on unprivileged Windows hosts."""
    is_dir = target_path.is_dir() if target_is_directory is None else target_is_directory
    try:
        link_path.symlink_to(target_path, target_is_directory=is_dir)
    except (OSError, NotImplementedError) as exc:
        if os.name == "nt":
            test_case.skipTest(f"symlink privilege unavailable on Windows: {exc}")
        raise


def cleanup_sqlite_tmpdir(tmp: tempfile.TemporaryDirectory[str] | Path, *, retries: int = 8) -> None:
    """Clean up a temp dir that may briefly hold SQLite file handles on Windows."""
    target = Path(tmp.name) if isinstance(tmp, tempfile.TemporaryDirectory) else Path(tmp)
    for attempt in range(retries):
        gc.collect()
        try:
            if isinstance(tmp, tempfile.TemporaryDirectory):
                tmp.cleanup()
            else:
                shutil.rmtree(target)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if attempt + 1 >= retries:
                if os.name == "nt":
                    shutil.rmtree(target, ignore_errors=True)
                    return
                raise
            time.sleep(0.05 * (attempt + 1))
