# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared test helpers and repository path constants."""

from __future__ import annotations

from pathlib import Path

from tests.helpers.env import clean_harness_env, isolated_state_dir

REPO_ROOT: Path = Path(__file__).resolve().parents[2]

__all__ = ["REPO_ROOT", "clean_harness_env", "isolated_state_dir"]
