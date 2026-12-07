# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Deterministic stratified sampling and diff hashing for micro-mutation testing."""

from __future__ import annotations

from collections import deque
import hashlib
from typing import Any, Deque, Dict, List, Optional, Sequence, Tuple


def _extract_rel_path(item: Any) -> str:
    """Extract normalized relative file path from a planned mutant tuple or object."""
    if isinstance(item, (tuple, list)) and item:
        raw = str(item[0])
    elif isinstance(item, dict):
        raw = str(item.get("file_path") or item.get("rel_path") or "")
    else:
        raw = str(getattr(item, "file_path", ""))
    return raw.replace("\\", "/")


def _extract_bucket(item: Any) -> Tuple[str, str]:
    """Extract (function_name, operator) bucket key from a planned mutant tuple."""
    pm = item[-1] if isinstance(item, (tuple, list)) and item else item
    if isinstance(pm, dict):
        return (str(pm.get("function_name", "")), str(pm.get("operator", "")))
    return (str(getattr(pm, "function_name", "")), str(getattr(pm, "operator", "")))


def _build_file_queue(items: Sequence[Tuple[Any, ...]]) -> Deque[Tuple[Any, ...]]:
    """Order a single file's mutants by rotating across distinct (function, operator) buckets."""
    buckets: Dict[Tuple[str, str], Deque[Tuple[Any, ...]]] = {}
    for item in items:
        buckets.setdefault(_extract_bucket(item), deque()).append(item)

    ordered: Deque[Tuple[Any, ...]] = deque()
    active_keys = list(buckets.keys())
    while active_keys:
        next_keys: List[Tuple[str, str]] = []
        for key in active_keys:
            q = buckets[key]
            if q:
                ordered.append(q.popleft())
                if q:
                    next_keys.append(key)
        active_keys = next_keys
    return ordered


def stratified_sample_mutants(
    planned: Sequence[Tuple[Any, ...]],
    max_mutants: int,
) -> List[Tuple[Any, ...]]:
    """Deterministically sample mutants round-robin across files and (function, operator) buckets."""
    if max_mutants <= 0 or not planned:
        return []
    if len(planned) <= max_mutants:
        return list(planned)

    by_file: Dict[str, List[Tuple[Any, ...]]] = {}
    for item in planned:
        by_file.setdefault(_extract_rel_path(item), []).append(item)

    file_queues: Dict[str, Deque[Tuple[Any, ...]]] = {
        rel_path: _build_file_queue(by_file[rel_path])
        for rel_path in sorted(by_file.keys())
    }

    selected: List[Tuple[Any, ...]] = []
    active_files = list(file_queues.keys())
    while active_files and len(selected) < max_mutants:
        next_files: List[str] = []
        for rel_path in active_files:
            if len(selected) >= max_mutants:
                break
            q = file_queues[rel_path]
            if q:
                selected.append(q.popleft())
                if q:
                    next_files.append(rel_path)
        active_files = next_files

    return selected


def _count_by_file(items: Sequence[Any]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for item in items:
        rel_path = _extract_rel_path(item)
        if rel_path:
            counts[rel_path] = counts.get(rel_path, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def summarize_mutants_by_file(
    planned: Sequence[Any],
    selected: Optional[Sequence[Any]] = None,
) -> Tuple[Dict[str, int], Dict[str, int]]:
    """Return (mutants_by_file, selected_by_file) sorted by descending count then path."""
    mutants_by_file = _count_by_file(planned)
    selected_items = planned if selected is None else selected
    selected_by_file = _count_by_file(selected_items)
    return mutants_by_file, selected_by_file


def compute_mutable_diff_hashes(candidates: Sequence[Any]) -> Tuple[str, Dict[str, str]]:
    """Compute canonical SHA-256 diff_hash and per-file file_hashes over mutable diff candidates."""
    if not candidates:
        return "", {}

    normalized: List[Tuple[str, int, str]] = []
    per_file_entries: Dict[str, List[Tuple[int, str]]] = {}
    for cand in candidates:
        if isinstance(cand, dict):
            rel_path = str(cand.get("file_path", "")).replace("\\", "/")
            line_num = int(cand.get("line_number", 0))
            content = str(cand.get("content", "")).strip()
        else:
            rel_path = str(getattr(cand, "file_path", "")).replace("\\", "/")
            line_num = int(getattr(cand, "line_number", 0))
            content = str(getattr(cand, "content", "")).strip()
        normalized.append((rel_path, line_num, content))
        per_file_entries.setdefault(rel_path, []).append((line_num, content))

    normalized.sort()
    overall = hashlib.sha256()
    for rel_path, line_num, content in normalized:
        overall.update(f"{rel_path}:{line_num}:{content}\n".encode("utf-8"))

    file_hashes: Dict[str, str] = {}
    for rel_path in sorted(per_file_entries.keys()):
        h = hashlib.sha256()
        for line_num, content in sorted(per_file_entries[rel_path]):
            h.update(f"{line_num}:{content}\n".encode("utf-8"))
        file_hashes[rel_path] = h.hexdigest()

    return overall.hexdigest(), file_hashes
