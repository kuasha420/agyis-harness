# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""In-process hook invocation helper for stdin/stdout/stderr hook contract tests."""

from __future__ import annotations

from contextlib import ExitStack, redirect_stderr, redirect_stdout
from dataclasses import dataclass
import importlib
import io
import json
import os
from pathlib import Path
import sys
from types import ModuleType
from typing import Any, Callable, Mapping, Optional, Sequence

from tests.helpers.env import clean_harness_env


@dataclass(frozen=True)
class HookResult:
    """Captured result from an in-process hook `main()` invocation."""

    returncode: int
    stdout: str
    stderr: str
    json_output: Any = None


def _normalize_exit_code(value: object) -> int:
    if value is None:
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    return 1


def _resolve_hook_fn(module_or_fn: ModuleType | Callable[..., Any] | str) -> Callable[..., Any]:
    if isinstance(module_or_fn, str):
        mod = importlib.import_module(module_or_fn)
        fn = getattr(mod, "main", None)
        if not callable(fn):
            raise ValueError(f"Hook module {module_or_fn!r} has no callable main()")
        return fn
    if isinstance(module_or_fn, ModuleType):
        fn = getattr(module_or_fn, "main", None)
        if not callable(fn):
            raise ValueError(f"Hook module {module_or_fn.__name__!r} has no callable main()")
        return fn
    if callable(module_or_fn):
        return module_or_fn
    raise TypeError(f"Expected callable, module, or dotted module name; got {type(module_or_fn).__name__}")


def invoke_hook_main(
    module_or_fn: ModuleType | Callable[..., Any] | str,
    payload: Mapping[str, Any] | str | bytes,
    *,
    argv: Optional[Sequence[str]] = None,
    env: Optional[Mapping[str, Optional[str]]] = None,
    cwd: Path | str | None = None,
) -> HookResult:
    """Invoke a hook entrypoint in-process with JSON/text/bytes piped to stdin.

    Provides both text (`sys.stdin.read()`) and binary (`sys.stdin.buffer.read()`)
    interfaces while capturing stdout, stderr, exit code, and parsed JSON output.
    """
    fn = _resolve_hook_fn(module_or_fn)
    if isinstance(payload, bytes):
        raw_bytes = payload
    elif isinstance(payload, str):
        raw_bytes = payload.encode("utf-8")
    else:
        raw_bytes = json.dumps(payload).encode("utf-8")

    fake_stdin = io.TextIOWrapper(io.BytesIO(raw_bytes), encoding="utf-8")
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
        if argv is not None:
            prev_argv = sys.argv
            sys.argv = list(argv)
            stack.callback(setattr, sys, "argv", prev_argv)
        prev_stdin = sys.stdin
        sys.stdin = fake_stdin
        stack.callback(setattr, sys, "stdin", prev_stdin)
        stack.enter_context(redirect_stdout(stdout_buf))
        stack.enter_context(redirect_stderr(stderr_buf))

        try:
            res = fn()
            returncode = _normalize_exit_code(res)
        except SystemExit as exc:
            returncode = _normalize_exit_code(exc.code)

    stdout_text = stdout_buf.getvalue()
    parsed: Any = None
    stripped = stdout_text.strip()
    if stripped:
        try:
            parsed = json.loads(stripped)
        except ValueError:
            parsed = None

    return HookResult(
        returncode=returncode,
        stdout=stdout_text,
        stderr=stderr_buf.getvalue(),
        json_output=parsed,
    )
