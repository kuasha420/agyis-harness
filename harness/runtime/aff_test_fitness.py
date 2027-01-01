# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""AST/JS Mock Density Index (MDI) and anti-synthetic test fitness auditing for AFF."""

from __future__ import annotations

import os
from pathlib import Path
import stat
import time
from typing import Any, Dict, List, Optional, Tuple

from harness.test_smells.cache import (
    _DISK_CACHE_MEMO,
    _DISK_CACHE_MEMO_LOCK,
    _FILE_STAT_DIGEST_CACHE,
    _FILE_STAT_DIGEST_LOCK,
    TEST_FACTS_CACHE_VERSION as _AFF_TEST_CACHE_VERSION,
    cached_file_digest as _cached_file_digest,
    extract_test_file_facts as _extract_test_file_facts,
    load_cached_test_facts,
    load_test_disk_cache as _load_test_disk_cache,
    record_stat_digest as _record_stat_digest,
    save_test_disk_cache as _save_test_disk_cache,
)

from .aff_extract import (
    _JS_TEST_SUFFIXES,
    _TEST_IGNORED_DIRS,
)
from .aff_models import (
    IGNORED_DIRS,
    MAX_SCANNED_FILES,
    _EXTRA_IGNORED_DIRS,
    filter_gitignored_paths,
)

_EFFECTIVE_TEST_IGNORED_DIRS = frozenset(IGNORED_DIRS | _EXTRA_IGNORED_DIRS | _TEST_IGNORED_DIRS)


def _discover_aff_test_entries(
    root: Path,
) -> Tuple[List[Tuple[Path, str, os.stat_result]], List[Path]]:
    """Iteratively discover workspace test entries (Path, rel_posix, stat) and nested .gitignore paths via os.scandir."""
    entries: List[Tuple[Path, str, os.stat_result]] = []
    nested_gitignores: List[Path] = []
    stack: List[Tuple[str, str, bool]] = [(str(root), "", False)]

    while stack:
        cur_dir, rel_dir, in_tests_dir = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                for de in it:
                    name = de.name
                    try:
                        is_dir = de.is_dir(follow_symlinks=False)
                    except OSError:
                        continue
                    if is_dir:
                        if name in _EFFECTIVE_TEST_IGNORED_DIRS or (name.startswith(".") and name != ".agents"):
                            continue
                        if rel_dir == ".agents" and name in ("artifacts", "teamwork", "worktrees"):
                            continue
                        child_rel = f"{rel_dir}/{name}" if rel_dir else name
                        stack.append((de.path, child_rel, in_tests_dir or name == "tests"))
                    else:
                        if name == ".gitignore":
                            if rel_dir:
                                nested_gitignores.append(Path(de.path))
                            continue
                        low = name.lower()
                        matched = False
                        if low.endswith(".py"):
                            if low.startswith("test_") or low.endswith("_test.py") or (in_tests_dir and low != "__init__.py"):
                                matched = True
                        elif low.endswith(_JS_TEST_SUFFIXES):
                            matched = True
                        if matched:
                            try:
                                st = de.stat(follow_symlinks=True)
                            except OSError:
                                continue
                            if not stat.S_ISREG(st.st_mode):
                                continue
                            rel_posix = f"{rel_dir}/{name}" if rel_dir else name
                            entries.append((Path(de.path), rel_posix, st))
        except OSError:
            continue

    entries.sort(key=lambda item: item[0])
    if entries:
        all_paths = [item[0] for item in entries]
        kept_paths = filter_gitignored_paths(root, all_paths, extra_ignore_files=nested_gitignores or None)
        if len(kept_paths) != len(all_paths):
            kept_set = set(kept_paths)
            entries = [item for item in entries if item[0] in kept_set]
    return entries[:MAX_SCANNED_FILES], nested_gitignores


def _discover_aff_test_files(root: Path) -> List[Path]:
    """Discover bounded workspace Python and co-located JS/TS test files while pruning ignored dirs."""
    entries, _ = _discover_aff_test_entries(root)
    return [item[0] for item in entries]


def audit_test_fitness(workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """
    Compute AST/JS Mock Density Index (MDI = mocks / assertions) and anti-synthetic
    test smell metrics with shared blake2b disk caching (<50ms warm scan target).
    """
    start_t = time.perf_counter()
    root = (Path(workspace_root) if workspace_root else Path.cwd()).resolve()
    test_entries, _ = _discover_aff_test_entries(root)
    facts_by_file = load_cached_test_facts(test_entries, root, require_full_smell_fields=False)

    total_tests = 0
    total_mocks = 0
    total_assertions = 0
    total_exemptions = 0
    all_hard: List[Dict[str, Any]] = []
    all_warn: List[Dict[str, Any]] = []
    file_rows: List[Dict[str, Any]] = []

    for tf, rel_posix, _ in test_entries:
        facts = facts_by_file.get(tf) or {}
        t_cnt = int(facts.get("tests") or 0)
        m_cnt = int(facts.get("mocks") or 0)
        a_cnt = int(facts.get("assertions") or 0)
        hard = list(facts.get("hard") or ())
        warn = list(facts.get("warn") or ())
        ex_cnt = int(facts.get("exemptions") or 0)
        total_tests += t_cnt
        total_mocks += m_cnt
        total_assertions += a_cnt
        total_exemptions += ex_cnt
        all_hard.extend(hard)
        all_warn.extend(warn)
        mdi = round(m_cnt / max(1, a_cnt), 3) if m_cnt > 0 else 0.0
        if m_cnt > 0 or hard or warn:
            file_rows.append({
                "file": rel_posix,
                "tests": t_cnt,
                "mocks": m_cnt,
                "assertions": a_cnt,
                "mdi": mdi,
                "hard_rejections": len(hard),
                "warnings": len(warn),
            })

    file_rows.sort(key=lambda r: (r["hard_rejections"], r["mdi"], r["mocks"]), reverse=True)
    overall_mdi = round(total_mocks / max(1, total_assertions), 3) if total_mocks > 0 else 0.0
    elapsed = time.perf_counter() - start_t
    status = "FAIL" if all_hard else ("WARNING" if all_warn else "PASS")
    return {
        "status": status,
        "scanned_files": len(test_entries),
        "scanned_tests": total_tests,
        "total_mocks": total_mocks,
        "total_assertions": total_assertions,
        "mdi": overall_mdi,
        "hard_rejections_count": len(all_hard),
        "warnings_count": len(all_warn),
        "exemptions_count": total_exemptions,
        "hard_rejections": all_hard,
        "warnings": all_warn,
        "top_files": file_rows[:10],
        "benchmark_latency_s": round(elapsed, 4),
        "benchmark_latency_ms": round(elapsed * 1000.0, 2),
    }
