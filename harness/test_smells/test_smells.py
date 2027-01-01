# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Anti-Synthetic Test Linting & Mutation Testing Gate (Epic #51 / Phase 3.1).
Detects synthetic unit tests across Python (AST) and TypeScript/JavaScript (Lexical/Pattern) suites:
- SM001: Zero-State Tautologies (asserts mock calls with 0 state/data assertions; It == 1.0)
- SM002: Direct Component Function Calls vs Mounting (Component(props) vs render(<Component />))
- SM003: Fake Visual Regression Tests (fs.existsSync(screenshot) without pixel buffer diffing)
- SM004: Echo Assertions (assertions echoing hardcoded mock return values without logic transform)
- SM005: High Mock Density Warning (with automatic Boundary Exemption for socket/subprocess/Docker)
- Escape Pragma: `# agyis: no-smell <RULE_ID> [--reason "..."]` or `// agyis: no-smell ...`
"""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import re
import sys
from typing import List, Optional, Set, Tuple, Union

from harness.test_smells.assertion_evasion import audit_workspace_assertion_evasion
from harness.test_smells.cache import populate_report_from_cache
from harness.test_smells.discovery import (
    _discover_workspace_test_roots,
    _find_test_files_in_dir,
    _has_cargo_or_pyproject_project,
    _load_manifest_test_roots,
    _maybe_warn_low_coverage,
)
from harness.test_smells.python_smell_visitor import PythonTestSmellVisitor
from harness.test_smells.rust_smell_scanner import RustTestSmellScanner, has_rust_tests
from harness.test_smells.smell_models import (
    ADAPTER_DECORATORS,
    ADAPTER_PATTERNS,
    BOUNDARY_MODULES,
    BOUNDARY_PATH_KEYWORDS,
    BoundaryExemptionRecord,
    EXCLUDED_ECHO_SCALARS,
    JS_BUILTIN_PASCAL_CASE,
    MALFORMED_RULE_PATTERN,
    PRAGMA_PATTERN,
    PYTHON_MOCK_ASSERT_ATTRS,
    PYTHON_MOCK_PROP_ATTRS,
    PYTHON_STATE_ASSERT_ATTRS,
    RuleIdStr,
    STRICT_RULE_ID_PATTERN,
    SeverityStr,
    SmellAuditReport,
    SmellSeverity,
    SmellType,
    TestSmell,
    TestSmellIssue,
    TestSmellReport,
    VRT_DIFF_INDICATORS,
    _extract_nested_leaf_values,
    _extract_pragmas,
    _get_context_snippet,
    _is_excluded_echo_scalar,
    _is_literal_constant,
    _is_mock_call_inspection,
    _is_rule_suppressed,
    _is_trivial_call_assertion,
    _is_trivial_expression,
    mask_js_strings_and_comments_preserve_lines,
    print_ansi_smell_report,
)

__all__ = [
    "ADAPTER_DECORATORS",
    "ADAPTER_PATTERNS",
    "BOUNDARY_MODULES",
    "BOUNDARY_PATH_KEYWORDS",
    "BoundaryExemptionRecord",
    "EXCLUDED_ECHO_SCALARS",
    "JS_BUILTIN_PASCAL_CASE",
    "MALFORMED_RULE_PATTERN",
    "PRAGMA_PATTERN",
    "PYTHON_MOCK_ASSERT_ATTRS",
    "PYTHON_MOCK_PROP_ATTRS",
    "PYTHON_STATE_ASSERT_ATTRS",
    "PythonTestSmellVisitor",
    "RuleIdStr",
    "STRICT_RULE_ID_PATTERN",
    "SeverityStr",
    "SmellAuditReport",
    "SmellSeverity",
    "SmellType",
    "TSJSTestSmellScanner",
    "TestSmell",
    "TestSmellIssue",
    "TestSmellReport",
    "VRT_DIFF_INDICATORS",
    "_extract_nested_leaf_values",
    "_extract_pragmas",
    "_find_test_files_in_dir",
    "_get_context_snippet",
    "_is_excluded_echo_scalar",
    "_is_literal_constant",
    "_is_mock_call_inspection",
    "_is_rule_suppressed",
    "_is_trivial_call_assertion",
    "_is_trivial_expression",
    "audit_file_smells",
    "audit_test_file",
    "audit_test_smells",
    "audit_workspace_test_smells",
    "print_ansi_smell_report",
    "run_anti_synthetic_doctor",
]


from harness.test_smells.ts_js_smell_scanner import TSJSTestSmellScanner

def audit_file_smells(file_path: Union[str, Path], content: Optional[str] = None) -> List[TestSmell]:
    """
    Audits a single test file for synthetic test smells.
    Returns list of TestSmell violations.
    """
    path_obj = Path(file_path).resolve()
    if content is None:
        try:
            content = path_obj.read_text(encoding="utf-8", errors="replace")
        except (OSError, UnicodeDecodeError):
            return []

    lines = content.splitlines()
    pragmas = _extract_pragmas(lines)
    ext = path_obj.suffix.lower()

    if ext == ".py":
        try:
            tree = ast.parse(content, filename=str(path_obj))
        except SyntaxError:
            return []
        visitor = PythonTestSmellVisitor(str(path_obj), lines, pragmas)
        visitor.visit(tree)
        return visitor.smells

    elif ext in {".ts", ".tsx", ".js", ".jsx"}:
        scanner = TSJSTestSmellScanner(str(path_obj), content)
        smells, _, _ = scanner.scan()
        return smells

    elif ext == ".rs":
        scanner = RustTestSmellScanner(str(path_obj), content)
        smells, _ = scanner.scan()
        return smells

    return []


def _record_lang_stats(report: SmellAuditReport, lang: str, tests_count: int) -> None:
    entry = report.by_language.setdefault(lang, {"files": 0, "tests": 0})
    entry["files"] += 1
    entry["tests"] += tests_count


def _audit_target_file_into_report(tf: Path, report: SmellAuditReport) -> None:
    """Scans a single test file and records tests, smells, and exemptions into report."""
    try:
        content = tf.read_text(encoding="utf-8", errors="replace")
    except (OSError, UnicodeDecodeError):
        return

    report.scanned_files += 1
    lines = content.splitlines()
    pragmas = _extract_pragmas(lines)
    ext = tf.suffix.lower()

    if ext == ".py":
        try:
            tree = ast.parse(content, filename=str(tf))
        except SyntaxError:
            _record_lang_stats(report, "python", 0)
            return
        visitor = PythonTestSmellVisitor(str(tf), lines, pragmas)
        visitor.visit(tree)
        report.scanned_tests += visitor.scanned_tests
        _record_lang_stats(report, "python", visitor.scanned_tests)
        for s in visitor.smells:
            (report.hard_rejections if s.severity == SmellSeverity.HARD_REJECTION.value else report.warnings).append(s)
        report.exemptions.extend(visitor.exemptions)
    elif ext in {".ts", ".tsx", ".js", ".jsx"}:
        scanner = TSJSTestSmellScanner(str(tf), content)
        smells, exemptions, tests_count = scanner.scan()
        report.scanned_tests += tests_count
        _record_lang_stats(report, "ts_js", tests_count)
        for s in smells:
            (report.hard_rejections if s.severity == SmellSeverity.HARD_REJECTION.value else report.warnings).append(s)
        report.exemptions.extend(exemptions)
    elif ext == ".rs":
        scanner = RustTestSmellScanner(str(tf), content)
        smells, tests_count = scanner.scan()
        report.scanned_tests += tests_count
        _record_lang_stats(report, "rust", tests_count)
        for s in smells:
            (report.hard_rejections if s.severity == SmellSeverity.HARD_REJECTION.value else report.warnings).append(s)


def audit_workspace_test_smells(
    target_path: Optional[Union[str, Path]] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    include_assertion_evasion: bool = True,
) -> SmellAuditReport:
    """
    Scans a workspace or target directory for synthetic test smells across all test suites.
    """
    root_dir = Path(workspace_root).resolve() if workspace_root else Path.cwd().resolve()
    report = SmellAuditReport(
        workspace_root=str(root_dir),
        target_path=str(target_path) if target_path else None,
        scanned_files=0,
        scanned_tests=0,
    )

    # 1. Determine files to scan
    target_files: List[Path] = []
    if target_path:
        tp = Path(target_path)
        if not tp.is_absolute():
            tp = (root_dir / tp).resolve()
        if not tp.exists():
            report.passed = False
            sys.stderr.write(f"Error: Target test path does not exist: {target_path}\n")
            return report
        if tp.is_file():
            target_files = [tp]
        elif tp.is_dir():
            target_files = _find_test_files_in_dir(tp)
    else:
        # Discover manifest, tests/, .agents/commands/tests, crate/package, and scripts/**/tests roots
        discovered_roots, exempt_dirs = _discover_workspace_test_roots(root_dir)
        seen: Set[Path] = set()
        if discovered_roots:
            for r_path in discovered_roots:
                found = [r_path] if r_path.is_file() else _find_test_files_in_dir(r_path, extra_exempt_dirs=exempt_dirs)
                for fp in found:
                    res_fp = fp.resolve()
                    if res_fp not in seen:
                        seen.add(res_fp)
                        target_files.append(res_fp)
        else:
            target_files = _find_test_files_in_dir(root_dir, extra_exempt_dirs=exempt_dirs)

    # 2. Audit each test file via shared blake2b disk cache + ThreadPoolExecutor
    populate_report_from_cache(target_files, root_dir, report)

    _maybe_warn_low_coverage(report, root_dir, target_path)

    if include_assertion_evasion:
        for ev_smell in audit_workspace_assertion_evasion(workspace_root=root_dir, target_path=target_path):
            (report.hard_rejections if ev_smell.severity == SmellSeverity.HARD_REJECTION.value else report.warnings).append(ev_smell)

    report.passed = len(report.hard_rejections) == 0
    return report


def audit_test_file(path: Union[str, Path], content: Optional[str] = None) -> List[TestSmell]:
    """Audits a single test file for synthetic test smells (Route A compatibility)."""
    return audit_file_smells(path, content=content)


def audit_test_smells(
    target_dir: Union[str, Path],
    files: Optional[List[Path]] = None,
) -> SmellAuditReport:
    """
    Audits test files under target_dir or explicitly provided files (Route A compatibility).
    Returns SmellAuditReport (compatible with TestSmellReport).
    """
    target_dir = Path(target_dir).resolve()
    report = SmellAuditReport(
        workspace_root=str(target_dir),
        target_path=str(target_dir),
        scanned_files=0,
        scanned_tests=0,
    )
    if files is None:
        files = _find_test_files_in_dir(target_dir)

    for f in files:
        fp = Path(f).resolve()
        if fp.is_file():
            _audit_target_file_into_report(fp, report)
    report.passed = len(report.hard_rejections) == 0
    return report


def run_anti_synthetic_doctor(
    target_path: Optional[Union[str, Path]] = None,
    format_json: bool = False,
    as_json: bool = False,
) -> int:
    """
    CLI entry point for 'agyis doctor --anti-synthetic'.
    Returns 0 if passed (no hard rejections), 1 if failed.
    """
    is_json = format_json or as_json
    report = audit_workspace_test_smells(target_path=target_path)

    if is_json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print_ansi_smell_report(report)

    return 0 if report.passed else 1
