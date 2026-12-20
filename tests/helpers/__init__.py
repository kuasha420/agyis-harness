# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared test helpers and repository path constants."""

from __future__ import annotations

from pathlib import Path

from tests.helpers.env import clean_harness_env, isolated_feature_env, isolated_state_dir
from tests.helpers.git import init_git_repo
from tests.helpers.http import FakeHttpResponse
from tests.helpers.protobuf import encode_varint, pb_varint

REPO_ROOT: Path = Path(__file__).resolve().parents[2]

__all__ = [
    "FakeHttpResponse",
    "REPO_ROOT",
    "clean_harness_env",
    "encode_varint",
    "init_git_repo",
    "isolated_feature_env",
    "isolated_state_dir",
    "pb_varint",
]
