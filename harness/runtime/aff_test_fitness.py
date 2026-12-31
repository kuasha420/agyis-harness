# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""AST/JS Mock Density Index (MDI) and anti-synthetic test fitness auditing for AFF."""

from __future__ import annotations

import ast
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from harness.utils.state import atomic_write_json, get_state_dir

from .aff_extract import (
    _JS_TEST_EXTS,
    _JS_TEST_SUFFIXES,
    _TEST_IGNORED_DIRS,
    _rehydrate_test_facts,
    _rel_posix_for_cache,
)
from .aff_models import (
    IGNORED_DIRS,
    MAX_AFF_DISK_CACHE,
    MAX_SCANNED_FILES,
    _EXTRA_IGNORED_DIRS,
    filter_gitignored_paths,
)

_AFF_TEST_CACHE_VERSION = 1
_EFFECTIVE_TEST_IGNORED_DIRS = frozenset(IGNORED_DIRS | _EXTRA_IGNORED_DIRS | _TEST_IGNORED_DIRS)
_MAX_STAT_DIGEST_CACHE = MAX_AFF_DISK_CACHE * 2
_MAX_DISK_CACHE_MEMO = 8
_RACY_MTIME_GUARD_NS = 50_000_000

_FILE_STAT_DIGEST_LOCK = threading.Lock()
_FILE_STAT_DIGEST_CACHE: OrderedDict[str, Tuple[int, int, int, int, str]] = OrderedDict()
_DISK_CACHE_MEMO_LOCK = threading.Lock()
_DISK_CACHE_MEMO: OrderedDict[Tuple[str, int, int], Dict[str, Dict[str, Any]]] = OrderedDict()

_JS_MOCK_RE = re.compile(
    r"(?:\b(?:vi|jest)\.(?:fn|spyOn)\b|\.(?:mockReturnValue|mockResolvedValue|toHaveBeenCalled|toBeCalled))"
)
_JS_ASSERT_RE = re.compile(
    r"(?:\bexpect\s*\(|\bassert\.(?:equal|strictEqual|deepEqual|deepStrictEqual|ok|isTrue|isFalse|throws|rejects|match)\s*\()"
)
_PY_MOCK_CALL_NAMES = frozenset({"Mock", "MagicMock", "AsyncMock", "create_autospec", "patch"})


def _extract_test_file_facts(tf: Path) -> Tuple[Path, str, Dict[str, Any]]:
    """Extract cached AST/JS Mock Density Index (MDI) and anti-synthetic smell facts for one test file."""
    from harness.test_smells.smell_models import (
        PYTHON_MOCK_ASSERT_ATTRS,
        PYTHON_STATE_ASSERT_ATTRS,
        SmellSeverity,
        _extract_pragmas,
    )
    from harness.test_smells.test_smells import PythonTestSmellVisitor, TSJSTestSmellScanner

    try:
        st_before = os.stat(tf)
        raw = tf.read_bytes()
        st_after = os.stat(tf)
    except OSError:
        return tf, "", {"tests": 0, "mocks": 0, "assertions": 0, "hard": [], "warn": [], "exemptions": 0}
    dg = hashlib.blake2b(raw, digest_size=16).hexdigest()
    _record_stat_digest(tf, st_before, st_after, dg)
    content = raw.decode("utf-8", errors="replace")
    ext = tf.suffix.lower()

    tests_count = 0
    mock_count = 0
    assertion_count = 0
    smells: List[Any] = []
    exemptions_count = 0

    if ext == ".py":
        try:
            tree = ast.parse(content, filename=str(tf))
        except SyntaxError:
            return tf, dg, {"tests": 0, "mocks": 0, "assertions": 0, "hard": [], "warn": [], "exemptions": 0}
        lines = content.splitlines()
        visitor = PythonTestSmellVisitor(str(tf), lines, _extract_pragmas(lines))
        visitor.visit(tree)
        tests_count = visitor.scanned_tests
        smells = visitor.smells
        exemptions_count = len(visitor.exemptions)
        for node in ast.walk(tree):
            if isinstance(node, ast.Assert):
                assertion_count += 1
            elif isinstance(node, ast.Call):
                fid = node.func.id if isinstance(node.func, ast.Name) else (node.func.attr if isinstance(node.func, ast.Attribute) else "")
                if fid in _PY_MOCK_CALL_NAMES or fid in PYTHON_MOCK_ASSERT_ATTRS:
                    mock_count += 1
                if fid in PYTHON_STATE_ASSERT_ATTRS or fid == "raises":
                    assertion_count += 1
            elif isinstance(node, ast.Attribute) and node.attr == "return_value":
                mock_count += 1
    elif ext in _JS_TEST_EXTS:
        scanner = TSJSTestSmellScanner(str(tf), content)
        smells, exemptions, tests_count = scanner.scan()
        exemptions_count = len(exemptions)
        mock_count = len(_JS_MOCK_RE.findall(content))
        assertion_count = len(_JS_ASSERT_RE.findall(content))

    hard = [s.to_dict() for s in smells if s.severity == SmellSeverity.HARD_REJECTION.value]
    warn = [s.to_dict() for s in smells if s.severity != SmellSeverity.HARD_REJECTION.value]
    return tf, dg, {
        "tests": tests_count,
        "mocks": mock_count,
        "assertions": assertion_count,
        "hard": hard,
        "warn": warn,
        "exemptions": exemptions_count,
    }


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


def _cached_file_digest(tf: Path, st: os.stat_result, now_ns: int) -> Optional[str]:
    """Return blake2b digest for tf using bounded LRU stat cache with TOCTOU and 50ms racy-mtime guards."""
    tf_key = str(tf)
    stat_sig = (st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size)
    if (now_ns - st.st_mtime_ns) > _RACY_MTIME_GUARD_NS:
        with _FILE_STAT_DIGEST_LOCK:
            cached = _FILE_STAT_DIGEST_CACHE.get(tf_key)
            if cached is not None and cached[:4] == stat_sig:
                _FILE_STAT_DIGEST_CACHE.move_to_end(tf_key)
                return cached[4]
    else:
        with _FILE_STAT_DIGEST_LOCK:
            _FILE_STAT_DIGEST_CACHE.pop(tf_key, None)
    try:
        st_before = os.stat(tf)
        raw = tf.read_bytes()
        st_after = os.stat(tf)
    except OSError:
        return None
    dg = hashlib.blake2b(raw, digest_size=16).hexdigest()
    _record_stat_digest(tf, st_before, st_after, dg)
    return dg


def _record_stat_digest(
    tf: Path,
    st_before: Optional[os.stat_result],
    st_after: Optional[os.stat_result],
    dg: str,
) -> None:
    """Record a TOCTOU-verified, stable-mtime stat->digest entry in the bounded LRU cache."""
    if st_before is None or st_after is None or not dg:
        return
    tf_key = str(tf)
    sig_before = (st_before.st_ino, st_before.st_mtime_ns, st_before.st_ctime_ns, st_before.st_size)
    sig_after = (st_after.st_ino, st_after.st_mtime_ns, st_after.st_ctime_ns, st_after.st_size)
    if sig_before != sig_after or (time.time_ns() - st_after.st_mtime_ns) <= _RACY_MTIME_GUARD_NS:
        with _FILE_STAT_DIGEST_LOCK:
            _FILE_STAT_DIGEST_CACHE.pop(tf_key, None)
        return
    with _FILE_STAT_DIGEST_LOCK:
        _FILE_STAT_DIGEST_CACHE[tf_key] = (*sig_after, dg)
        _FILE_STAT_DIGEST_CACHE.move_to_end(tf_key)
        while len(_FILE_STAT_DIGEST_CACHE) > _MAX_STAT_DIGEST_CACHE:
            _FILE_STAT_DIGEST_CACHE.popitem(last=False)


def _load_test_disk_cache(cache_file: Path, enabled: bool) -> Dict[str, Dict[str, Any]]:
    """Load bounded AFF test facts disk cache with thread-safe in-process LRU memoization."""
    if not enabled:
        return {}
    try:
        st = os.stat(cache_file)
    except OSError:
        return {}
    memo_key = (str(cache_file), st.st_mtime_ns, st.st_size)
    with _DISK_CACHE_MEMO_LOCK:
        memoized = _DISK_CACHE_MEMO.get(memo_key)
        if memoized is not None:
            _DISK_CACHE_MEMO.move_to_end(memo_key)
            return dict(memoized)
    try:
        loaded = json.loads(cache_file.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            if len(loaded) > MAX_AFF_DISK_CACHE:
                keep = list(loaded.keys())[-MAX_AFF_DISK_CACHE:]
                result = {k: loaded[k] for k in keep}
            else:
                result = loaded
            with _DISK_CACHE_MEMO_LOCK:
                _DISK_CACHE_MEMO[memo_key] = dict(result)
                _DISK_CACHE_MEMO.move_to_end(memo_key)
                while len(_DISK_CACHE_MEMO) > _MAX_DISK_CACHE_MEMO:
                    _DISK_CACHE_MEMO.popitem(last=False)
            return result
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    return {}


def _save_test_disk_cache(cache_file: Path, disk_cache: Dict[str, Dict[str, Any]]) -> None:
    """Persist AFF test facts disk cache and refresh the bounded in-process LRU memo."""
    cache_str = str(cache_file)
    with _DISK_CACHE_MEMO_LOCK:
        for key in [k for k in _DISK_CACHE_MEMO if k[0] == cache_str]:
            _DISK_CACHE_MEMO.pop(key, None)
    try:
        atomic_write_json(cache_file, disk_cache)
        st = os.stat(cache_file)
    except OSError:
        return
    memo_key = (cache_str, st.st_mtime_ns, st.st_size)
    with _DISK_CACHE_MEMO_LOCK:
        _DISK_CACHE_MEMO[memo_key] = dict(disk_cache)
        _DISK_CACHE_MEMO.move_to_end(memo_key)
        while len(_DISK_CACHE_MEMO) > _MAX_DISK_CACHE_MEMO:
            _DISK_CACHE_MEMO.popitem(last=False)


def audit_test_fitness(workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """
    Compute AST/JS Mock Density Index (MDI = mocks / assertions) and anti-synthetic
    test smell metrics with blake2b disk caching (<50ms warm scan target).
    """
    start_t = time.perf_counter()
    root = (Path(workspace_root) if workspace_root else Path.cwd()).resolve()
    test_entries, _ = _discover_aff_test_entries(root)

    cache_file = get_state_dir() / f"aff_test_facts_v{_AFF_TEST_CACHE_VERSION}.json"
    disk_cache = _load_test_disk_cache(cache_file, len(test_entries) >= 8)

    facts_by_file: Dict[Path, Dict[str, Any]] = {}
    misses: List[Path] = []
    rel_by_tf: Dict[Path, str] = {}
    now_ns = time.time_ns()
    for tf, rel_posix, st in test_entries:
        rel_by_tf[tf] = rel_posix
        if disk_cache:
            dg = _cached_file_digest(tf, st, now_ns)
            if dg:
                cache_key = f"{rel_posix}:{dg}"
                entry = disk_cache.get(cache_key)
                if isinstance(entry, dict):
                    facts_by_file[tf] = _rehydrate_test_facts(entry, str(tf))
                    continue
        misses.append(tf)

    if misses:
        if len(misses) >= 4:
            with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as pool:
                extracted = list(pool.map(_extract_test_file_facts, misses))
        else:
            extracted = [_extract_test_file_facts(tf) for tf in misses]
        updated_cache = False
        for tf, dg, facts in extracted:
            facts_by_file[tf] = facts
            if dg and len(test_entries) >= 8:
                rel_posix = rel_by_tf.get(tf) or _rel_posix_for_cache(tf, root)
                cache_key = f"{rel_posix}:{dg}"
                while cache_key not in disk_cache and len(disk_cache) >= MAX_AFF_DISK_CACHE:
                    disk_cache.pop(next(iter(disk_cache)))
                disk_cache[cache_key] = _rehydrate_test_facts(facts, rel_posix)
                updated_cache = True
        if updated_cache:
            _save_test_disk_cache(cache_file, disk_cache)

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
