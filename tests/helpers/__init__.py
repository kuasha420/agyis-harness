# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared test helpers and repository path constants."""

from __future__ import annotations

from pathlib import Path

from tests.helpers.cli import CLIResult, run_cli
from tests.helpers.doctor import fast_doctor_probes
from tests.helpers.env import clean_harness_env, isolated_feature_env, isolated_state_dir
from tests.helpers.fixtures import require_node
from tests.helpers.fs import cleanup_sqlite_tmpdir, symlink_or_skip
from tests.helpers.git import commit_file, git_fast_import, git_run, init_git_repo, make_repo
from tests.helpers.hooks import HookResult, invoke_hook_main
from tests.helpers.http import FakeHttpResponse
from tests.helpers.protobuf import (
    build_gen_blob,
    build_step_ts_blob,
    encode_varint,
    pb_ld,
    pb_string,
    pb_varint,
    pb_varint_field,
)

REPO_ROOT: Path = Path(__file__).resolve().parents[2]

__all__ = [
    "CLIResult",
    "FakeHttpResponse",
    "HookResult",
    "REPO_ROOT",
    "build_gen_blob",
    "build_step_ts_blob",
    "clean_harness_env",
    "cleanup_sqlite_tmpdir",
    "commit_file",
    "encode_varint",
    "fast_doctor_probes",
    "git_fast_import",
    "git_run",
    "init_git_repo",
    "invoke_hook_main",
    "isolated_feature_env",
    "isolated_state_dir",
    "make_repo",
    "pb_ld",
    "pb_string",
    "pb_varint",
    "pb_varint_field",
    "require_node",
    "run_cli",
    "symlink_or_skip",
]
