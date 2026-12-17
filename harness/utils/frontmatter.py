# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Zero-dependency robust YAML frontmatter parser (ADR-014).
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple


def _parse_inline_dict(val: str) -> Dict[str, Any]:
    """Parses a single-line YAML inline mapping like {a: 1, b: true}."""
    inner = val[1:-1].strip()
    c_dict: Dict[str, Any] = {}
    if not inner:
        return c_dict
    for pair in inner.split(","):
        if ":" not in pair:
            continue
        pk, pv = pair.split(":", 1)
        pk = pk.strip().strip("'\"")
        pv = pv.strip().strip("'\"")
        if pv.lower() == "true":
            c_dict[pk] = True
        elif pv.lower() == "false":
            c_dict[pk] = False
        elif pv.isdigit():
            c_dict[pk] = int(pv)
        else:
            c_dict[pk] = pv
    return c_dict


def _parse_scalar_or_inline(val: str, *, parse_int: bool = False, allow_inline_dict: bool = False) -> Any:
    """Parses a scalar YAML value, inline list, or optional inline dict."""
    if val.lower() == "true":
        return True
    if val.lower() == "false":
        return False
    if val.startswith(('"', "'")) and val.endswith(('"', "'")) and len(val) >= 2:
        return val[1:-1]
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [item.strip().strip("'\"") for item in inner.split(",") if item.strip()]
    if allow_inline_dict and val.startswith("{") and val.endswith("}"):
        return _parse_inline_dict(val)
    if parse_int and val.isdigit():
        return int(val)
    return val


def _parse_folded_block(lines: List[str], start_idx: int, style: str) -> Tuple[str, int]:
    """Consumes a YAML folded (>) or literal (|) multi-line block."""
    buf: List[str] = []
    i = start_idx
    while i < len(lines) and (
        lines[i].startswith("  ") or lines[i].startswith("\t") or not lines[i].strip()
    ):
        if lines[i].strip():
            buf.append(lines[i].strip())
        i += 1
    joiner = " " if style in (">-", ">") else "\n"
    return joiner.join(buf), i


def _parse_indented_sublist(lines: List[str], start_idx: int) -> Tuple[List[str], int]:
    """Consumes a nested YAML list under an indented dict key."""
    sub_list: List[str] = []
    j = start_idx
    while j < len(lines) and (
        lines[j].startswith("    ")
        or lines[j].startswith("\t\t")
        or (lines[j].startswith("  ") and lines[j].strip().startswith("- "))
    ):
        scline = lines[j].strip()
        if scline.startswith("- "):
            val_entry = scline[2:].strip()
            if val_entry.startswith(('"', "'")) and val_entry.endswith(('"', "'")) and len(val_entry) >= 2:
                val_entry = val_entry[1:-1]
            sub_list.append(val_entry)
        j += 1
    return sub_list, j


def _parse_indented_block(lines: List[str], start_idx: int) -> Tuple[Any, int]:
    """Consumes an indented YAML list or nested mapping block."""
    i = start_idx
    child_list: List[str] = []
    child_dict: Dict[str, Any] = {}
    is_list = False
    is_dict = False

    while i < len(lines) and (
        lines[i].startswith("  ") or lines[i].startswith("\t") or not lines[i].strip()
    ):
        cline = lines[i].strip()
        if not cline:
            i += 1
            continue
        if cline.startswith("- ") and not is_dict:
            is_list = True
            child_list.append(cline[2:].strip())
            i += 1
            continue
        if ":" in cline:
            is_dict = True
            ck, cv = cline.split(":", 1)
            ck = ck.strip()
            cv = cv.strip()
            if cv == "":
                sub_list, next_j = _parse_indented_sublist(lines, i + 1)
                if sub_list:
                    child_dict[ck] = sub_list
                    i = next_j
                    continue
                child_dict[ck] = ""
            else:
                child_dict[ck] = _parse_scalar_or_inline(cv, parse_int=True, allow_inline_dict=False)
        i += 1

    if is_list:
        return child_list, i
    if is_dict:
        return child_dict, i
    return "", i


def parse_frontmatter(content: str) -> Tuple[Dict[str, Any], str]:
    """
    Parse YAML frontmatter and markdown body from skill, agent, or doc files.
    Returns (frontmatter_dict, markdown_body).
    """
    if not content or not content.startswith("---"):
        return {}, content

    parts = content.split("---", 2)
    if len(parts) < 3:
        return {}, content

    raw_fm = parts[1]
    body = parts[2].lstrip()
    result: Dict[str, Any] = {}
    lines = raw_fm.strip().splitlines()
    i = 0

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue

        if ":" in line and not line.startswith(" ") and not line.startswith("\t"):
            key, val = line.split(":", 1)
            key = key.strip()
            val = val.strip()
            if val in (">-", ">", "|", "|-"):
                result[key], i = _parse_folded_block(lines, i + 1, val)
                continue
            if val == "":
                result[key], i = _parse_indented_block(lines, i + 1)
                continue
            result[key] = _parse_scalar_or_inline(val, parse_int=False, allow_inline_dict=True)
        i += 1

    return result, body
