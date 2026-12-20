# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic environment and temporary state helpers for unit tests."""

from __future__ import annotations

import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, Iterator, Optional


@contextmanager
def isolated_state_dir(prefix: str = "agyis-test-") -> Iterator[Path]:
    """Yield a clean temporary directory and point AGYIS_HARNESS_STATE_DIR at it."""
    with tempfile.TemporaryDirectory(prefix=prefix) as tmpdir:
        state_path = Path(tmpdir)
        old_val = os.environ.get("AGYIS_HARNESS_STATE_DIR")
        os.environ["AGYIS_HARNESS_STATE_DIR"] = str(state_path)
        try:
            yield state_path
        finally:
            if old_val is None:
                os.environ.pop("AGYIS_HARNESS_STATE_DIR", None)
            else:
                os.environ["AGYIS_HARNESS_STATE_DIR"] = old_val


@contextmanager
def clean_harness_env(overrides: Optional[Dict[str, Optional[str]]] = None) -> Iterator[Dict[str, str]]:
    """Temporarily apply environment overrides and restore original os.environ on exit."""
    saved: Dict[str, Optional[str]] = {}
    if overrides:
        for key, value in overrides.items():
            saved[key] = os.environ.get(key)
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    try:
        yield dict(os.environ)
    finally:
        for key, old_val in saved.items():
            if old_val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old_val


@contextmanager
def isolated_feature_env(
    config_dir: Path,
    extra_env: Optional[Dict[str, str]] = None,
    *,
    no_color: bool = False,
) -> Iterator[None]:
    """Isolate AGYIS_CONFIG_DIR and feature/channel env vars for deterministic tests."""
    extra = extra_env or {}
    keys = {
        "AGYIS_CONFIG_DIR",
        "AGYIS_HARNESS_STATE_DIR",
        "AGYIS_RELEASE_CHANNEL",
        "AGYIS_FEATURES",
        *extra.keys(),
    }
    if no_color:
        keys.add("NO_COLOR")
    for k in list(os.environ):
        if k.startswith("AGYIS_FEATURE_"):
            keys.add(k)
    saved: Dict[str, Optional[str]] = {k: os.environ.get(k) for k in keys}
    for k in keys:
        os.environ.pop(k, None)
    os.environ["AGYIS_CONFIG_DIR"] = str(config_dir)
    if no_color:
        os.environ["NO_COLOR"] = "1"
    for k, v in extra.items():
        os.environ[k] = v
    try:
        yield
    finally:
        for k, orig in saved.items():
            if orig is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = orig
