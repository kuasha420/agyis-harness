# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared git repository setup helpers for unit tests."""

from __future__ import annotations

from pathlib import Path
import subprocess
from typing import Optional


def init_git_repo(
    repo: Path,
    *,
    branch: Optional[str] = "main",
    user_name: str = "Tester",
    user_email: str = "tester@example.com",
    disable_gpgsign: bool = False,
) -> None:
    """Initialize a clean local git repository with deterministic author config."""
    repo.mkdir(parents=True, exist_ok=True)
    init_cmd = ["git", "init", "-b", branch] if branch else ["git", "init"]
    subprocess.run(
        init_cmd,
        cwd=repo,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.run(["git", "config", "user.name", user_name], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", user_email], cwd=repo, check=True)
    if disable_gpgsign:
        subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=repo, check=True)
