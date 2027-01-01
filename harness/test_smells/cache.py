# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared bounded blake2b disk cache and ThreadPoolExecutor extractor for test smell audits."""

from __future__ import annotations

import ast
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from harness.utils.state import atomic_write_json, get_state_dir

TEST_FACTS_CACHE_VERSION = 1
MAX_TEST_DISK_CACHE = 1024
_MAX_STAT_DIGEST_CACHE = MAX_TEST_DISK_CACHE * 2
_MAX_DISK_CACHE_MEMO = 8
_RACY_MTIME_GUARD_NS = 50_000_000

_FILE_STAT_DIGEST_LOCK = threading.Lock()
_FILE_STAT_DIGEST_CACHE: OrderedDict[str, Tuple[int, int, int, int, str]] = OrderedDict()
_DISK_CACHE_MEMO_LOCK = threading.Lock()
_DISK_CACHE_MEMO: OrderedDict[Tuple[str, int, int], Dict[str, Dict[str, Any]]] = OrderedDict()

_JS_TEST_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
_JS_MOCK_RE = re.compile(
    r"(?:\b(?:vi|jest)\.(?:fn|spyOn)\b|\.(?:mockReturnValue|mockResolvedValue|toHaveBeenCalled|toBeCalled))"
)
_JS_ASSERT_RE = re.compile(
    r"(?:\bexpect\s*\(|\bassert\.(?:equal|strictEqual|deepEqual|deepStrictEqual|ok|isTrue|isFalse|throws|rejects|match)\s*\()"
)
_PY_MOCK_CALL_NAMES = frozenset({"Mock", "MagicMock", "AsyncMock", "create_autospec", "patch"})


def get_test_facts_cache_file() -> Path:
    """Return the shared state-dir path for cached test smell / AFF fitness facts."""
    return get_state_dir() / f"aff_test_facts_v{TEST_FACTS_CACHE_VERSION}.json"


def rel_posix_for_cache(path: Path, base_root: Optional[Path]) -> str:
    """Return a stable repo-relative POSIX path for worktree-isolated cache keys."""
    if base_root is not None:
        try:
            return path.relative_to(base_root).as_posix()
        except ValueError:
            pass
    return path.as_posix()


def rehydrate_test_facts(facts: Dict[str, Any], target_path: str) -> Dict[str, Any]:
    """Return a copy of cached test facts with smell/exemption paths bound to target_path."""
    out = dict(facts)
    for bucket in ("hard", "warn"):
        items = facts.get(bucket)
        if isinstance(items, list):
            hydrated: List[Any] = []
            for item in items:
                if isinstance(item, dict):
                    copy_item = dict(item)
                    copy_item["file"] = target_path
                    copy_item["file_path"] = target_path
                    hydrated.append(copy_item)
                else:
                    hydrated.append(item)
            out[bucket] = hydrated
    ex_records = facts.get("exemption_records")
    if isinstance(ex_records, list):
        hydrated_ex: List[Any] = []
        for item in ex_records:
            if isinstance(item, dict):
                copy_item = dict(item)
                copy_item["file"] = target_path
                hydrated_ex.append(copy_item)
            else:
                hydrated_ex.append(item)
        out["exemption_records"] = hydrated_ex
    return out


def record_stat_digest(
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


def cached_file_digest(tf: Path, st: os.stat_result, now_ns: int) -> Optional[str]:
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
    record_stat_digest(tf, st_before, st_after, dg)
    return dg


def load_test_disk_cache(cache_file: Path, enabled: bool) -> Dict[str, Dict[str, Any]]:
    """Load bounded test facts disk cache with thread-safe in-process LRU memoization."""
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
            if len(loaded) > MAX_TEST_DISK_CACHE:
                keep = list(loaded.keys())[-MAX_TEST_DISK_CACHE:]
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


def save_test_disk_cache(cache_file: Path, disk_cache: Dict[str, Dict[str, Any]]) -> None:
    """Persist test facts disk cache and refresh the bounded in-process LRU memo."""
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


def extract_test_file_facts(tf: Path) -> Tuple[Path, str, Dict[str, Any]]:
    """Extract cacheable AST/JS/Rust smell facts and Mock Density Index metrics for one test file."""
    from harness.test_smells.python_smell_visitor import PythonTestSmellVisitor
    from harness.test_smells.rust_smell_scanner import RustTestSmellScanner
    from harness.test_smells.smell_models import (
        PYTHON_MOCK_ASSERT_ATTRS,
        PYTHON_STATE_ASSERT_ATTRS,
        SmellSeverity,
        _extract_pragmas,
    )
    from harness.test_smells.ts_js_smell_scanner import TSJSTestSmellScanner

    try:
        st_before = os.stat(tf)
        raw = tf.read_bytes()
        st_after = os.stat(tf)
    except OSError:
        return tf, "", {
            "tests": 0, "mocks": 0, "assertions": 0,
            "hard": [], "warn": [], "exemptions": 0, "exemption_records": [], "lang": "",
        }

    dg = hashlib.blake2b(raw, digest_size=16).hexdigest()
    record_stat_digest(tf, st_before, st_after, dg)
    content = raw.decode("utf-8", errors="replace")
    ext = tf.suffix.lower()

    tests_count = 0
    mock_count = 0
    assertion_count = 0
    smells: List[Any] = []
    exemption_records: List[Dict[str, Any]] = []
    lang = ""

    if ext == ".py":
        lang = "python"
        try:
            tree = ast.parse(content, filename=str(tf))
        except SyntaxError:
            return tf, dg, {
                "tests": 0, "mocks": 0, "assertions": 0,
                "hard": [], "warn": [], "exemptions": 0, "exemption_records": [], "lang": lang,
            }
        lines = content.splitlines()
        visitor = PythonTestSmellVisitor(str(tf), lines, _extract_pragmas(lines))
        visitor.visit(tree)
        tests_count = visitor.scanned_tests
        smells = visitor.smells
        exemption_records = [e.to_dict() for e in visitor.exemptions]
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
        lang = "ts_js"
        scanner = TSJSTestSmellScanner(str(tf), content)
        smells, exemptions, tests_count = scanner.scan()
        exemption_records = [e.to_dict() for e in exemptions]
        mock_count = len(_JS_MOCK_RE.findall(content))
        assertion_count = len(_JS_ASSERT_RE.findall(content))
    elif ext == ".rs":
        lang = "rust"
        scanner = RustTestSmellScanner(str(tf), content)
        smells, tests_count = scanner.scan()

    hard = [s.to_dict() for s in smells if s.severity == SmellSeverity.HARD_REJECTION.value]
    warn = [s.to_dict() for s in smells if s.severity != SmellSeverity.HARD_REJECTION.value]
    return tf, dg, {
        "tests": tests_count,
        "mocks": mock_count,
        "assertions": assertion_count,
        "hard": hard,
        "warn": warn,
        "exemptions": len(exemption_records),
        "exemption_records": exemption_records,
        "lang": lang,
    }


def load_cached_test_facts(
    entries: Sequence[Tuple[Path, str, os.stat_result]],
    root: Path,
    *,
    require_full_smell_fields: bool = False,
    min_cache_files: int = 8,
) -> Dict[Path, Dict[str, Any]]:
    """Load/extract test smell facts using the shared blake2b disk cache and ThreadPoolExecutor."""
    use_cache = len(entries) >= min_cache_files
    cache_file = get_test_facts_cache_file()
    disk_cache = load_test_disk_cache(cache_file, use_cache)

    facts_by_file: Dict[Path, Dict[str, Any]] = {}
    misses: List[Path] = []
    rel_by_tf: Dict[Path, str] = {}
    now_ns = time.time_ns()

    for tf, rel_posix, st in entries:
        rel_by_tf[tf] = rel_posix
        if disk_cache:
            dg = cached_file_digest(tf, st, now_ns)
            if dg:
                cache_key = f"{rel_posix}:{dg}"
                entry = disk_cache.get(cache_key)
                if isinstance(entry, dict) and (
                    not require_full_smell_fields or ("lang" in entry and "exemption_records" in entry)
                ):
                    facts_by_file[tf] = rehydrate_test_facts(entry, str(tf))
                    continue
        misses.append(tf)

    if misses:
        if len(misses) >= 4:
            with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as pool:
                extracted = list(pool.map(extract_test_file_facts, misses))
        else:
            extracted = [extract_test_file_facts(tf) for tf in misses]
        updated_cache = False
        for tf, dg, facts in extracted:
            facts_by_file[tf] = facts
            if dg and use_cache:
                rel_posix = rel_by_tf.get(tf) or rel_posix_for_cache(tf, root)
                cache_key = f"{rel_posix}:{dg}"
                while cache_key not in disk_cache and len(disk_cache) >= MAX_TEST_DISK_CACHE:
                    disk_cache.pop(next(iter(disk_cache)))
                disk_cache[cache_key] = rehydrate_test_facts(facts, rel_posix)
                updated_cache = True
        if updated_cache:
            save_test_disk_cache(cache_file, disk_cache)

    return facts_by_file


def rehydrate_smell_dict(item: Dict[str, Any], fallback_path: str) -> Any:
    """Reconstruct a TestSmell instance from a cached dict entry."""
    from harness.test_smells.smell_models import SmellSeverity, TestSmell

    return TestSmell(
        file_path=str(item.get("file_path") or item.get("file") or fallback_path),
        line_number=int(item.get("line_number") or item.get("line") or 1),
        rule_id=str(item.get("rule_id") or item.get("smell_type") or ""),
        severity=str(item.get("severity") or SmellSeverity.WARNING.value),
        message=str(item.get("message") or ""),
        context_snippet=str(item.get("context_snippet") or item.get("code_snippet") or ""),
        test_name=str(item.get("test") or ""),
        remediation=str(item.get("remediation") or ""),
        metrics=dict(item.get("metrics") or {}),
    )


def rehydrate_exemption_dict(item: Dict[str, Any], fallback_path: str) -> Any:
    """Reconstruct a BoundaryExemptionRecord instance from a cached dict entry."""
    from harness.test_smells.smell_models import BoundaryExemptionRecord

    return BoundaryExemptionRecord(
        file_path=str(item.get("file") or fallback_path),
        test_name=str(item.get("test") or ""),
        reason=str(item.get("reason") or ""),
        adapter_modules=list(item.get("adapters") or []),
    )


def populate_report_from_cache(target_files: Sequence[Path], root_dir: Path, report: Any) -> None:
    """Populate a SmellAuditReport using the shared blake2b disk cache and ThreadPoolExecutor."""
    entries: List[Tuple[Path, str, os.stat_result]] = []
    for tf in sorted(target_files):
        try:
            st = os.stat(tf)
        except OSError:
            continue
        entries.append((tf, rel_posix_for_cache(tf, root_dir), st))
    facts_by_file = load_cached_test_facts(entries, root_dir, require_full_smell_fields=True)
    for tf, _, _ in entries:
        facts = facts_by_file.get(tf)
        if facts is None:
            continue
        report.scanned_files += 1
        t_cnt = int(facts.get("tests") or 0)
        report.scanned_tests += t_cnt
        lang = str(facts.get("lang") or "")
        if lang:
            bucket = report.by_language.setdefault(lang, {"files": 0, "tests": 0})
            bucket["files"] += 1
            bucket["tests"] += t_cnt
        for item in facts.get("hard") or ():
            report.hard_rejections.append(rehydrate_smell_dict(item, str(tf)))
        for item in facts.get("warn") or ():
            report.warnings.append(rehydrate_smell_dict(item, str(tf)))
        for ex_item in facts.get("exemption_records") or ():
            report.exemptions.append(rehydrate_exemption_dict(ex_item, str(tf)))


__all__ = [
    "MAX_TEST_DISK_CACHE",
    "TEST_FACTS_CACHE_VERSION",
    "cached_file_digest",
    "extract_test_file_facts",
    "get_test_facts_cache_file",
    "load_cached_test_facts",
    "load_test_disk_cache",
    "populate_report_from_cache",
    "record_stat_digest",
    "rehydrate_exemption_dict",
    "rehydrate_smell_dict",
    "rehydrate_test_facts",
    "rel_posix_for_cache",
    "save_test_disk_cache",
]
