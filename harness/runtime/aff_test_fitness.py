# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""AST/JS Mock Density Index (MDI) and anti-synthetic test fitness auditing for AFF."""

from __future__ import annotations

import ast
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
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
        raw = tf.read_bytes()
    except OSError:
        return tf, "", {"tests": 0, "mocks": 0, "assertions": 0, "hard": [], "warn": [], "exemptions": 0}
    dg = hashlib.blake2b(raw, digest_size=16).hexdigest()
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


def _discover_aff_test_files(root: Path) -> List[Path]:
    """Discover bounded workspace Python and co-located JS/TS test files while pruning ignored dirs."""
    effective_ignored = IGNORED_DIRS | _EXTRA_IGNORED_DIRS | _TEST_IGNORED_DIRS
    found: List[Path] = []
    for cur_root, dirs, files in os.walk(root):
        rp = Path(cur_root)
        try:
            rel_dir_posix = rp.relative_to(root).as_posix()
        except ValueError:
            rel_dir_posix = ""
        dirs[:] = sorted(
            d for d in dirs
            if d not in effective_ignored
            and not d.startswith(".")
            and not (rel_dir_posix == ".agents" and d == "artifacts")
        )
        in_tests_dir = rel_dir_posix == "tests" or rel_dir_posix.startswith("tests/")
        for fname in sorted(files):
            low = fname.lower()
            if low.endswith(".py"):
                if low.startswith("test_") or low.endswith("_test.py") or (in_tests_dir and low != "__init__.py"):
                    found.append(rp / fname)
            elif low.endswith(_JS_TEST_SUFFIXES):
                found.append(rp / fname)
    if found:
        found = filter_gitignored_paths(root, found)
    found.sort()
    return found[:MAX_SCANNED_FILES]


def _load_test_disk_cache(cache_file: Path, enabled: bool) -> Dict[str, Dict[str, Any]]:
    """Load bounded AFF test facts disk cache when enabled."""
    if not enabled:
        return {}
    try:
        if cache_file.is_file():
            loaded = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                keep = list(loaded.keys())[-MAX_AFF_DISK_CACHE:] if len(loaded) > MAX_AFF_DISK_CACHE else list(loaded.keys())
                return {k: loaded[k] for k in keep}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    return {}


def audit_test_fitness(workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """
    Compute AST/JS Mock Density Index (MDI = mocks / assertions) and anti-synthetic
    test smell metrics with blake2b disk caching (<50ms warm scan target).
    """
    start_t = time.perf_counter()
    root = (Path(workspace_root) if workspace_root else Path.cwd()).resolve()
    test_files = _discover_aff_test_files(root)

    cache_file = get_state_dir() / f"aff_test_facts_v{_AFF_TEST_CACHE_VERSION}.json"
    disk_cache = _load_test_disk_cache(cache_file, len(test_files) >= 8)

    facts_by_file: Dict[Path, Dict[str, Any]] = {}
    misses: List[Path] = []
    rel_by_tf: Dict[Path, str] = {}
    for tf in test_files:
        rel_posix = _rel_posix_for_cache(tf, root)
        rel_by_tf[tf] = rel_posix
        if disk_cache:
            try:
                dg = hashlib.blake2b(tf.read_bytes(), digest_size=16).hexdigest()
                cache_key = f"{rel_posix}:{dg}"
                entry = disk_cache.get(cache_key)
                if isinstance(entry, dict):
                    facts_by_file[tf] = _rehydrate_test_facts(entry, str(tf))
                    continue
            except OSError:
                pass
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
            if dg and len(test_files) >= 8:
                rel_posix = rel_by_tf.get(tf) or _rel_posix_for_cache(tf, root)
                cache_key = f"{rel_posix}:{dg}"
                while cache_key not in disk_cache and len(disk_cache) >= MAX_AFF_DISK_CACHE:
                    disk_cache.pop(next(iter(disk_cache)))
                disk_cache[cache_key] = _rehydrate_test_facts(facts, rel_posix)
                updated_cache = True
        if updated_cache:
            try:
                atomic_write_json(cache_file, disk_cache)
            except OSError:
                pass

    total_tests = 0
    total_mocks = 0
    total_assertions = 0
    total_exemptions = 0
    all_hard: List[Dict[str, Any]] = []
    all_warn: List[Dict[str, Any]] = []
    file_rows: List[Dict[str, Any]] = []

    for tf in test_files:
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
        try:
            rel = tf.relative_to(root).as_posix()
        except ValueError:
            rel = tf.as_posix()
        mdi = round(m_cnt / max(1, a_cnt), 3) if m_cnt > 0 else 0.0
        if m_cnt > 0 or hard or warn:
            file_rows.append({
                "file": rel,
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
        "scanned_files": len(test_files),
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
