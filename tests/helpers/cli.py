# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""In-process CLI runner helper replacing slow subprocess spawns in unit tests."""

from __future__ import annotations

from contextlib import ExitStack, redirect_stderr, redirect_stdout
from dataclasses import dataclass
import io
import os
from pathlib import Path
import sys
from typing import Callable, Mapping, Optional, Sequence

from tests.helpers.env import clean_harness_env


@dataclass(frozen=True)
class CLIResult:
    """Captured outcome of an in-process `harness.cli:main` invocation."""

    returncode: int
    stdout: str
    stderr: str


def _normalize_exit_code(value: object) -> int:
    if value is None:
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    return 1


def run_cli(
    argv: Sequence[str],
    *,
    cwd: Path | str | None = None,
    env: Optional[Mapping[str, Optional[str]]] = None,
    stdin_text: Optional[str] = None,
    main_fn: Optional[Callable[[Optional[Sequence[str]]], Optional[int]]] = None,
) -> CLIResult:
    """Invoke `harness.cli:main` in-process with isolated cwd, env, and stdio.

    Avoids the ~40-150ms Python interpreter startup overhead of `subprocess.run`.
    """
    if main_fn is None:
        from harness.cli import main as cli_main

        target_fn: Callable[[Optional[Sequence[str]]], Optional[int]] = cli_main
    else:
        target_fn = main_fn

    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    returncode = 0

    with ExitStack() as stack:
        if env is not None:
            stack.enter_context(clean_harness_env(dict(env)))
        if cwd is not None:
            prev_cwd = os.getcwd()
            os.chdir(str(cwd))
            stack.callback(os.chdir, prev_cwd)
        if stdin_text is not None:
            prev_stdin = sys.stdin
            sys.stdin = io.StringIO(stdin_text)
            stack.callback(setattr, sys, "stdin", prev_stdin)
        stack.enter_context(redirect_stdout(stdout_buf))
        stack.enter_context(redirect_stderr(stderr_buf))

        try:
            res = target_fn(list(argv))
            returncode = _normalize_exit_code(res)
        except SystemExit as exc:
            returncode = _normalize_exit_code(exc.code)

    return CLIResult(
        returncode=returncode,
        stdout=stdout_buf.getvalue(),
        stderr=stderr_buf.getvalue(),
    )
