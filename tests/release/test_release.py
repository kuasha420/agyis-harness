# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Hermetic dispatch tests for unified `harness/commands/release.py` (`cmd_release`).
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from harness.cli import main as cli_main
from harness.commands.release import cmd_release


def _git(repo: Path, *args: str) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2026-12-10T10:00:00Z",
        "GIT_COMMITTER_DATE": "2026-12-10T10:00:00Z",
    }
    subprocess.run(
        ["git", *args],
        cwd=repo,
        env=env,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _create_git_fixture(repo: Path) -> None:
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Tester")
    _git(repo, "config", "user.email", "tester@example.com")
    _git(repo, "remote", "add", "origin", "https://github.com/acme/demo-repo.git")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "feat: baseline")
    _git(repo, "tag", "v1.0.0")
    (repo / "README.md").write_text("# Demo v2\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "fix(cli): route release subcommands (#42)")


class TestReleaseCommandDispatch(unittest.TestCase):
    """Direct tests for `cmd_release` across `notes`, `changelog`, and invalid action paths."""

    def test_cmd_release_dispatches_notes_and_changelog_hermetically(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _create_git_fixture(repo)

            notes_out = io.StringIO()
            with contextlib.redirect_stdout(notes_out):
                rc_notes = cmd_release(argparse.Namespace(
                    release_action="notes",
                    workspace=repo,
                    json=True,
                    tag="HEAD",
                    base="v1.0.0",
                    rev=None,
                    output=None,
                    gh_release=None,
                    title=None,
                    prerelease=None,
                    repo_url=None,
                ))
            self.assertEqual(rc_notes, 0)
            notes_payload = json.loads(notes_out.getvalue())
            self.assertTrue(notes_payload["success"])
            self.assertEqual(notes_payload["commits_count"], 1)
            self.assertIn("fix(cli): route release subcommands (#42)", notes_payload["markdown"])

            cl_out = io.StringIO()
            with contextlib.redirect_stdout(cl_out):
                rc_cl = cmd_release(argparse.Namespace(
                    release_action="changelog",
                    workspace=repo,
                    json=True,
                    tag=None,
                    base="v1.0.0",
                    rev=None,
                    date=None,
                    file=Path("CHANGELOG.md"),
                    write=False,
                    backfill=False,
                    style="canonical",
                    repo_url=None,
                ))
            self.assertEqual(rc_cl, 0)
            cl_payload = json.loads(cl_out.getvalue())
            self.assertTrue(cl_payload["success"])
            self.assertEqual(cl_payload["version"], "Unreleased")
            self.assertEqual(cl_payload["commits_count"], 1)
            self.assertIn("fix(cli): route release subcommands (#42)", cl_payload["section_markdown"])

    def test_cmd_release_missing_or_unknown_action_returns_error(self) -> None:
        for action in (None, "unknown"):
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc_text = cmd_release(argparse.Namespace(release_action=action, json=False))
            self.assertEqual(rc_text, 1)
            self.assertIn("agyis release {bump,check,notes,changelog}", err_buf.getvalue())

            out_buf = io.StringIO()
            with contextlib.redirect_stdout(out_buf):
                rc_json = cmd_release(argparse.Namespace(release_action=action, json=True))
            self.assertEqual(rc_json, 1)
            payload = json.loads(out_buf.getvalue())
            self.assertFalse(payload["success"])
            self.assertIn("agyis release {bump,check,notes,changelog}", payload["error"])

        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
            cli_main(["release", "unknown"])
        self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
