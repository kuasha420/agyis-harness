# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared git repository setup and fast-import helpers for unit tests."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import subprocess
from typing import Mapping, Optional, Sequence


def git_run(
    repo: Path,
    *args: str,
    env_extra: Optional[Mapping[str, str]] = None,
) -> str:
    """Run a git command in `repo` and return stripped stdout."""
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        ["git", *args],
        cwd=repo,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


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


def make_repo(
    repo: Path,
    *,
    branch: Optional[str] = "main",
    user_name: str = "Tester",
    user_email: str = "tester@example.com",
    remote_url: Optional[str] = None,
    disable_gpgsign: bool = True,
) -> Path:
    """Create and configure a deterministic local git repository, returning its Path."""
    init_git_repo(
        repo,
        branch=branch,
        user_name=user_name,
        user_email=user_email,
        disable_gpgsign=disable_gpgsign,
    )
    if remote_url:
        git_run(repo, "remote", "add", "origin", remote_url)
    return repo


def commit_file(
    repo: Path,
    rel_path: str,
    content: str | bytes,
    message: str = "update",
    *,
    ts: Optional[str] = None,
    encoding: str = "utf-8",
) -> str:
    """Write `rel_path` inside `repo`, stage and commit it, and return the commit SHA."""
    target = repo / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        target.write_bytes(content)
    else:
        target.write_text(content, encoding=encoding)
    git_run(repo, "add", "--", rel_path)
    env_extra: dict[str, str] = {}
    if ts is not None:
        env_extra["GIT_AUTHOR_DATE"] = ts
        env_extra["GIT_COMMITTER_DATE"] = ts
    git_run(repo, "commit", "-m", message, env_extra=env_extra or None)
    return git_run(repo, "rev-parse", "HEAD")


def git_fast_import(
    repo: Path,
    entries: Sequence[tuple[str, str, Optional[str], bool]],
    *,
    branch: str = "main",
    author_name: str = "Tester",
    author_email: str = "tester@example.com",
    checkout: bool = True,
) -> None:
    """Populate commits and optional tags in one `git fast-import` subprocess.

    Each entry is `(message, iso_timestamp, tag_name_or_None, annotated_tag)`.
    Matches the fast-import style from `tests/release/test_changelog.py`.
    """
    stream_parts: list[str] = []
    for idx, (message, ts, tag, annotated) in enumerate(entries, start=1):
        epoch = int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())
        msg_bytes = message.encode("utf-8")
        stream_parts.append(
            f"commit refs/heads/{branch}\n"
            f"mark :{idx}\n"
            f"author {author_name} <{author_email}> {epoch} +0000\n"
            f"committer {author_name} <{author_email}> {epoch} +0000\n"
            f"data {len(msg_bytes)}\n"
            f"{message}\n"
        )
        if tag:
            if annotated:
                tag_msg = f"Release {tag}"
                tag_bytes = tag_msg.encode("utf-8")
                stream_parts.append(
                    f"tag {tag}\n"
                    f"from :{idx}\n"
                    f"tagger {author_name} <{author_email}> {epoch} +0000\n"
                    f"data {len(tag_bytes)}\n"
                    f"{tag_msg}\n"
                )
            else:
                stream_parts.append(f"reset refs/tags/{tag}\nfrom :{idx}\n")

    subprocess.run(
        ["git", "fast-import", "--quiet"],
        cwd=repo,
        input="".join(stream_parts).encode("utf-8"),
        check=True,
        capture_output=True,
    )
    if checkout:
        git_run(repo, "checkout", "-f", branch)
