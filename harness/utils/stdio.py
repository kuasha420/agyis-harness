# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Standard-stream UTF-8 reconfiguration and encoding capability helpers.

Pure standard-library leaf module with zero internal harness imports so every
CLI entrypoint, standalone hook runner, doctor module, and MCP stdio server
can avoid CP1252/ASCII UnicodeEncodeError/UnicodeDecodeError crashes on Windows.
"""

from __future__ import annotations

import codecs
import io
import os
import sys
from typing import Any

_TRUTHY_ENV = frozenset(("1", "true", "yes"))


def _env_truthy(name: str) -> bool:
    """Return True when environment variable is set to 1/true/yes."""
    return os.environ.get(name, "").strip().lower() in _TRUTHY_ENV


def _is_utf8_encoding(encoding: str) -> bool:
    """Return True if encoding resolves to canonical UTF-8."""
    try:
        return codecs.lookup(encoding).name == "utf-8"
    except LookupError:
        return False


def ensure_utf8_stream(stream: Any, *, errors: str = "replace") -> None:
    """Reconfigure a single text stream to UTF-8 if it uses a non-UTF-8 encoding.

    Honors AGYIS_KEEP_STDIO_ENCODING=1/true/yes to skip reconfiguration (used
    when verifying ASCII fallback behavior on strict legacy encodings). Safe
    no-op on mock StringIO objects, closed streams, or missing attributes.
    """
    if stream is None or _env_truthy("AGYIS_KEEP_STDIO_ENCODING"):
        return
    try:
        if getattr(stream, "closed", False):
            return
        enc = getattr(stream, "encoding", None)
        if not isinstance(enc, str) or not enc.strip():
            return
        if _is_utf8_encoding(enc):
            return
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors=errors)
    except (AttributeError, OSError, ValueError, TypeError, io.UnsupportedOperation):
        return


def ensure_utf8_stdio(*, include_stdin: bool = False) -> None:
    """Reconfigure non-UTF-8 stdout/stderr (and optionally stdin) to UTF-8.

    Honors AGYIS_KEEP_STDIO_ENCODING=1/true/yes to skip reconfiguration. Safe
    no-op on mock StringIO objects, closed streams, or missing attributes.
    """
    if _env_truthy("AGYIS_KEEP_STDIO_ENCODING"):
        return

    targets = (sys.stdin, sys.stdout, sys.stderr) if include_stdin else (sys.stdout, sys.stderr)
    for stream in targets:
        ensure_utf8_stream(stream, errors="replace")


def can_encode(text: str, stream: Any = None) -> bool:
    """Return True if text can be strictly encoded by the target stream.

    Returns False whenever AGYIS_ASCII is truthy (1/true/yes). Otherwise checks
    the stream's .encoding when present and non-UTF-8; streams without an
    encoding attribute (such as io.StringIO) are treated as capable.
    """
    if _env_truthy("AGYIS_ASCII"):
        return False
    target = sys.stdout if stream is None else stream
    if target is None:
        return True
    try:
        enc = getattr(target, "encoding", None)
    except Exception:
        return True
    if not isinstance(enc, str) or not enc.strip():
        return True
    if _is_utf8_encoding(enc):
        return True
    try:
        text.encode(enc, errors="strict")
        return True
    except (UnicodeEncodeError, LookupError):
        return False


__all__ = ["can_encode", "ensure_utf8_stdio", "ensure_utf8_stream"]
