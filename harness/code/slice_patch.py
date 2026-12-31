# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Opt-In Hash-Anchored Slice & Atomic Patch Engine for `agyis code` (D9).

Never pollutes native `read_file` output. Provides:
- `line_hash(text)`: deterministic 4-char blake2b hex digest per line
- `slice_file(...)`: compact line-numbered slices with optional `L<n>:<hash>|` anchors
- `patch_file(...)`: validates every targeted line's 4-char hash before atomic write via
  temp-file + `os.replace()`, refusing with exact mismatch diff on stale hashes.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Dict, List, Optional, Tuple


def line_hash(line_text: str) -> str:
    """Compute a deterministic 4-character hex blake2b hash for a single line body."""
    body = line_text.rstrip("\r\n")
    return hashlib.blake2b(body.encode("utf-8"), digest_size=2).hexdigest()


def _resolve_target_path(repo_root: Path, file_path: str | Path) -> Tuple[Path, str]:
    root = Path(repo_root).resolve()
    raw = Path(file_path)
    joined = raw if raw.is_absolute() else (root / raw)
    # Reject symlinks directly targeting the file before resolving
    if joined.is_symlink():
        raise ValueError(f"Refusing to follow symlink: {file_path}")
    # Check lexical path containment before following any parent symlinks
    norm_joined = Path(os.path.normpath(str(joined)))
    try:
        lex_rel = norm_joined.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Path escapes workspace root: {file_path}") from exc
    # Check EVERY intermediate and leaf prefix BEFORE resolve() so internal dir symlinks are rejected
    cur = root
    for part in lex_rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"Refusing to traverse symlink inside workspace: {file_path}")
    target = norm_joined.resolve()
    try:
        rel = target.relative_to(root).as_posix()
    except ValueError as exc:
        raise ValueError(f"Path escapes workspace root: {file_path}") from exc
    return target, rel


def _read_text_nofollow(target: Path, rel: str, *, strict_utf8: bool = False) -> str:
    """Open and read a regular file with O_NOFOLLOW to prevent symlink-swap (TOCTOU) attacks."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(target, flags)
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"File not found: {rel}") from exc
    except OSError as exc:
        raise ValueError(f"Cannot safely open file '{rel}': {exc}") from exc
    try:
        st = os.fstat(fd)
        if not os.path.samestat(st, os.lstat(target)):
            raise ValueError(f"Refusing to read changed or symlinked file: {rel}")
        chunks: List[bytes] = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        os.close(fd)
    raw = b"".join(chunks)
    return raw.decode("utf-8") if strict_utf8 else raw.decode("utf-8", errors="replace")


def slice_file(
    repo_root: Path,
    file_path: str | Path,
    start_line: int,
    end_line: int,
    *,
    include_hashes: bool = False,
) -> Dict[str, Any]:
    """Read an inclusive 1-based line slice with optional 4-char blake2b line hashes."""
    target, rel = _resolve_target_path(repo_root, file_path)
    if not target.is_file():
        raise FileNotFoundError(f"File not found: {rel}")

    text = _read_text_nofollow(target, rel, strict_utf8=False)
    lines = text.splitlines()
    total_lines = len(lines)

    s_line = max(1, int(start_line))
    e_line = min(total_lines, int(end_line)) if total_lines > 0 else 0
    if e_line < s_line and total_lines > 0:
        e_line = s_line - 1

    items: List[Dict[str, Any]] = []
    if total_lines > 0 and s_line <= e_line:
        for idx in range(s_line - 1, e_line):
            body = lines[idx]
            entry: Dict[str, Any] = {"line": idx + 1, "text": body}
            if include_hashes:
                entry["hash"] = line_hash(body)
            items.append(entry)

    return {
        "v": 1,
        "file_path": rel,
        "start_line": s_line,
        "end_line": max(e_line, 0),
        "total_lines": total_lines,
        "include_hashes": include_hashes,
        "items": items,
        "truncated": e_line < total_lines,
        "total": len(items),
    }


def format_slice_text(result: Dict[str, Any]) -> str:
    """Format a `slice_file` payload as compact line-numbered plain text."""
    use_hashes = bool(result.get("include_hashes", False))
    out_lines: List[str] = []
    for item in result.get("items", []):
        lno = item["line"]
        txt = item["text"]
        if use_hashes:
            out_lines.append(f"L{lno}:{item['hash']}| {txt}")
        else:
            out_lines.append(f"L{lno}| {txt}")
    return "\n".join(out_lines)


def _normalize_replacement_lines(raw_val: Any) -> List[str]:
    if raw_val is None:
        return []
    if isinstance(raw_val, list):
        return [str(x).rstrip("\r\n") for x in raw_val]
    text = str(raw_val)
    if text == "":
        return [""]
    return text.splitlines()


def _parse_edit_spec(spec: Any) -> List[Dict[str, Any]]:
    """Normalize JSON string, dict `{edits: [...]}`, or list `[...]` into edit entries."""
    parsed = json.loads(spec) if isinstance(spec, str) else spec
    if isinstance(parsed, dict):
        if "edits" in parsed and isinstance(parsed["edits"], list):
            raw_edits = parsed["edits"]
        elif any(k in parsed for k in ("line", "start_line")):
            raw_edits = [parsed]
        else:
            raise ValueError("Patch spec dict must contain an 'edits' list or line edit keys.")
    elif isinstance(parsed, list):
        raw_edits = parsed
    else:
        raise ValueError("Patch spec must be a JSON object or list of edit objects.")

    if not raw_edits:
        raise ValueError("Patch spec contains zero edits.")

    normalized: List[Dict[str, Any]] = []
    for idx, item in enumerate(raw_edits):
        if not isinstance(item, dict):
            raise ValueError(f"Edit #{idx} must be an object.")
        op = str(item.get("op", "replace")).strip().lower()
        if op not in ("replace", "delete", "insert_after", "insert_before"):
            raise ValueError(f"Unsupported edit op '{op}' at edit #{idx}.")

        if "line" in item:
            s_line = int(item["line"])
            e_line = s_line
            raw_h = item.get("hash")
            if not isinstance(raw_h, str) or len(raw_h.strip()) != 4:
                raise ValueError(f"Edit #{idx} targeting L{s_line} requires a 4-char 'hash'.")
            expected_hashes: Dict[int, str] = {s_line: raw_h.strip().lower()}
        elif "start_line" in item:
            s_line = int(item["start_line"])
            e_line = int(item.get("end_line", s_line))
            if e_line < s_line:
                raise ValueError(f"Edit #{idx} has end_line ({e_line}) < start_line ({s_line}).")
            expected_hashes = _extract_range_hashes(item, idx, s_line, e_line)
        else:
            raise ValueError(f"Edit #{idx} must specify 'line' or 'start_line'.")

        if op == "delete":
            rep_lines: List[str] = []
        else:
            if "replacement" in item:
                rep_val = item["replacement"]
            elif "content" in item:
                rep_val = item["content"]
            elif "new_text" in item:
                rep_val = item["new_text"]
            else:
                raise ValueError(f"Edit #{idx} (op={op}) requires 'replacement' (or 'content'/'new_text').")
            rep_lines = _normalize_replacement_lines(rep_val)

        normalized.append({
            "index": idx,
            "op": op,
            "start_line": s_line,
            "end_line": e_line,
            "expected_hashes": expected_hashes,
            "replacement_lines": rep_lines,
        })
    return normalized


def _extract_range_hashes(item: Dict[str, Any], idx: int, s_line: int, e_line: int) -> Dict[int, str]:
    """Require and extract deterministic 4-char hashes for every targeted line in [s_line, e_line]."""
    expected: Dict[int, str] = {}
    hashes_field = item.get("hashes")
    if isinstance(hashes_field, list):
        needed = e_line - s_line + 1
        if len(hashes_field) != needed:
            raise ValueError(
                f"Edit #{idx} targets {needed} lines (L{s_line}-L{e_line}) but provided {len(hashes_field)} hashes."
            )
        for offset, hval in enumerate(hashes_field):
            if not isinstance(hval, str) or len(hval.strip()) != 4:
                raise ValueError(f"Edit #{idx} line L{s_line + offset} hash must be 4 hex chars.")
            expected[s_line + offset] = hval.strip().lower()
        return expected

    if isinstance(hashes_field, dict):
        for lno in range(s_line, e_line + 1):
            raw_h = hashes_field.get(str(lno)) or hashes_field.get(lno)
            if not isinstance(raw_h, str) or len(raw_h.strip()) != 4:
                raise ValueError(f"Edit #{idx} missing 4-char hash for targeted line L{lno}.")
            expected[lno] = raw_h.strip().lower()
        return expected

    s_hash = item.get("start_hash") or item.get("hash")
    e_hash = item.get("end_hash")
    if s_line == e_line and isinstance(s_hash, str) and len(s_hash.strip()) == 4:
        return {s_line: s_hash.strip().lower()}
    if (
        e_line == s_line + 1
        and isinstance(s_hash, str) and len(s_hash.strip()) == 4
        and isinstance(e_hash, str) and len(e_hash.strip()) == 4
    ):
        return {s_line: s_hash.strip().lower(), e_line: e_hash.strip().lower()}

    raise ValueError(
        f"Edit #{idx} targeting L{s_line}-L{e_line} must provide a 4-char hash for every targeted line via 'hashes'."
    )


def _atomic_write_text_preserve_mode(target: Path, content: str) -> None:
    """Write content atomically using tempfile + fsync + os.replace in the same directory."""
    parent = target.parent
    mode: Optional[int] = None
    try:
        mode = target.stat().st_mode & 0o777
    except OSError:
        mode = None

    fd, tmp_name = tempfile.mkstemp(dir=parent, prefix=f".{target.name}.patch_")
    closed = False
    try:
        if mode is not None:
            os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as fh:
            closed = True
            fh.write(content.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        if not closed:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _format_mismatch_diff(rel_path: str, mismatches: List[Dict[str, Any]]) -> str:
    lines = [f"Hash anchor mismatch in {rel_path} (0 bytes written):"]
    for m in mismatches:
        lno = m["line"]
        exp = m["expected_hash"]
        act = m["actual_hash"]
        if act is None:
            lines.append(f"  - L{lno}:{exp}| <expected line out of range; file has {m['total_lines']} lines>")
        else:
            lines.append(f"  - expected L{lno}:{exp}")
            lines.append(f"  + actual   L{lno}:{act}| {m['actual_text']}")
    return "\n".join(lines)


def patch_file(
    repo_root: Path,
    file_path: str | Path,
    spec: Any,
) -> Dict[str, Any]:
    """
    Validate every targeted line's 4-char hash and apply edits atomically via temp-file + os.replace.

    Refuses with exact mismatch diff and performs zero disk writes if any hash is stale,
    out of range, or edits overlap.
    """
    target, rel = _resolve_target_path(repo_root, file_path)
    if not target.is_file():
        raise FileNotFoundError(f"File not found: {rel}")

    edits = _parse_edit_spec(spec)
    raw_text = _read_text_nofollow(target, rel, strict_utf8=True)
    newline = "\r\n" if "\r\n" in raw_text else "\n"
    ends_with_newline = raw_text.endswith("\n")
    lines = raw_text.splitlines()
    total_lines = len(lines)

    # Check overlapping ranges before touching anything
    sorted_asc = sorted(edits, key=lambda e: (e["start_line"], e["end_line"], e["index"]))
    for prev, curr in zip(sorted_asc, sorted_asc[1:]):
        if curr["start_line"] <= prev["end_line"]:
            raise ValueError(
                f"Overlapping edits: L{prev['start_line']}-L{prev['end_line']} "
                f"and L{curr['start_line']}-L{curr['end_line']}."
            )

    # Validate EVERY targeted line hash up front
    mismatches: List[Dict[str, Any]] = []
    for edit in sorted_asc:
        for lno in range(edit["start_line"], edit["end_line"] + 1):
            exp_hash = edit["expected_hashes"][lno]
            if lno < 1 or lno > total_lines:
                mismatches.append({
                    "line": lno,
                    "expected_hash": exp_hash,
                    "actual_hash": None,
                    "actual_text": "",
                    "total_lines": total_lines,
                })
                continue
            actual_text = lines[lno - 1]
            actual_hash = line_hash(actual_text)
            if actual_hash != exp_hash:
                mismatches.append({
                    "line": lno,
                    "expected_hash": exp_hash,
                    "actual_hash": actual_hash,
                    "actual_text": actual_text,
                    "total_lines": total_lines,
                })

    if mismatches:
        diff_msg = _format_mismatch_diff(rel, mismatches)
        return {
            "v": 1,
            "ok": False,
            "applied": False,
            "file_path": rel,
            "error": diff_msg,
            "diff": diff_msg,
            "mismatches": mismatches,
            "items": mismatches,
            "truncated": False,
            "total": len(mismatches),
        }

    # Apply edits bottom-to-top so line indices remain exact
    updated = list(lines)
    applied_items: List[Dict[str, Any]] = []
    for edit in sorted(edits, key=lambda e: (e["start_line"], e["end_line"]), reverse=True):
        s_idx = edit["start_line"] - 1
        e_idx = edit["end_line"]  # exclusive slice end
        op = edit["op"]
        rep = edit["replacement_lines"]
        if op == "replace":
            updated[s_idx:e_idx] = rep
        elif op == "delete":
            updated[s_idx:e_idx] = []
        elif op == "insert_after":
            updated[e_idx:e_idx] = rep
        elif op == "insert_before":
            updated[s_idx:s_idx] = rep
        applied_items.append({
            "op": op,
            "start_line": edit["start_line"],
            "end_line": edit["end_line"],
            "inserted_lines": len(rep),
        })
    applied_items.reverse()

    new_content = newline.join(updated)
    if updated and ends_with_newline:
        new_content += newline
    elif not updated:
        new_content = ""

    _atomic_write_text_preserve_mode(target, new_content)
    return {
        "v": 1,
        "ok": True,
        "applied": True,
        "file_path": rel,
        "edits_applied": len(applied_items),
        "old_line_count": total_lines,
        "new_line_count": len(updated),
        "items": applied_items,
        "truncated": False,
        "total": len(applied_items),
    }


__all__ = [
    "format_slice_text",
    "line_hash",
    "patch_file",
    "slice_file",
]
