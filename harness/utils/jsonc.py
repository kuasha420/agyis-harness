# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Pure-stdlib JSONC (comments, trailing commas, UTF-8 BOM) loader for Antigravity configs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _scan_string_end(src: str, start: int) -> int:
    """Return index immediately after the closing quote of a JSON string at `start`."""
    n = len(src)
    j = start + 1
    while j < n:
        if src[j] == "\\":
            j += 2
            continue
        if src[j] == '"':
            return j + 1
        j += 1
    return n


def _strip_comments(src: str) -> str:
    """Strip // and /* */ comments outside JSON strings without gluing adjacent tokens."""
    out: list[str] = []
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        if ch == '"':
            j = _scan_string_end(src, i)
            out.append(src[i:j])
            i = j
            continue
        if ch == "/" and i + 1 < n:
            nxt = src[i + 1]
            if nxt == "/":
                nl = src.find("\n", i + 2)
                if nl == -1:
                    break
                out.append("\n")
                i = nl + 1
                continue
            if nxt == "*":
                end = src.find("*/", i + 2)
                if end == -1:
                    raise json.JSONDecodeError("Unterminated block comment", src, i)
                nl_count = src.count("\n", i + 2, end)
                out.append("\n" * nl_count if nl_count else " ")
                i = end + 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _strip_trailing_commas(src: str) -> str:
    """Strip trailing commas immediately before } or ] outside JSON strings."""
    out: list[str] = []
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        if ch == '"':
            j = _scan_string_end(src, i)
            out.append(src[i:j])
            i = j
            continue
        if ch == ",":
            k = i + 1
            while k < n and src[k] in " \t\r\n":
                k += 1
            if k < n and src[k] in "}]":
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def strip_jsonc(text: str) -> str:
    """Strip UTF-8 BOM, // and /* */ comments outside strings, and trailing commas."""
    src = text.lstrip("\ufeff")
    return _strip_trailing_commas(_strip_comments(src))


def loads_jsonc(text: str) -> Any:
    """Parse a JSON or JSONC string using stdlib json."""
    return json.loads(strip_jsonc(text))


def load_jsonc_file(path: Path) -> Any:
    """Read and parse a JSON or JSONC file (UTF-8 with optional BOM)."""
    return loads_jsonc(Path(path).read_text(encoding="utf-8"))


__all__ = ["load_jsonc_file", "loads_jsonc", "strip_jsonc"]
