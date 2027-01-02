# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Git-diff assertion evasion detector (Issue #88 / SM006 ASSERTION_EVASION).

Inspects unified git diff hunks of modified test files (Python and TS/JS) to
detect assertion deletions, threshold widenings/relaxations, .skip/@unittest.skip
additions, and commented-out assertions lacking corresponding SUT edits.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
from typing import Dict, List, Optional, Sequence, Tuple, Union

from harness.test_smells.smell_models import (
    SmellSeverity,
    SmellType,
    TestSmell,
    _extract_pragmas,
    _is_rule_suppressed,
)

_SUT_CODE_EXTENSIONS = frozenset({
    ".py", ".pyi", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".rs", ".go", ".c", ".cpp", ".cc", ".cxx", ".h", ".hpp",
    ".java", ".kt", ".kts", ".rb", ".php", ".sh", ".vue", ".svelte", ".sql",
})

_NON_SUT_DIR_PARTS = frozenset({
    "tests", "test", "__tests__", "docs", ".agents", ".agent", ".agyis", ".psl", "scratch",
})

_PY_TEST_FILE_RE = re.compile(r"(?:^|/)(?:test_[^/]+\.py|[^/]+_test\.py)$", re.IGNORECASE)
_JS_TEST_FILE_RE = re.compile(r"(?:^|/)(?:[^/]+\.(?:test|spec)\.[tj]sx?|test_[^/]+\.[tj]sx?)$", re.IGNORECASE)
_RS_TEST_FILE_RE = re.compile(r"(?:^|/)tests/.*\.rs$|(?:^|/)(?:test_[^/]+\.rs|[^/]+_test\.rs|tests\.rs)$", re.IGNORECASE)
_RS_TEST_HUNK_RE = re.compile(r"(?:#\[\s*(?:[a-zA-Z_][a-zA-Z0-9_]*::)*test\b|#\[\s*should_panic\b|\bmod\s+tests\b|\bfn\s+test_)")
_GRAB_BAG_TEST_FILE_RE = re.compile(
    r"^test_(?:v\d+|wave\d*|issue\d+|bug\d*|p[0-9]_|rc\d+|w0_).*\.py$",
    re.IGNORECASE,
)

_HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(?:\s*(.*))?$")
_DIFF_FILE_RE = re.compile(r"^diff --git a/(.+?) b/(.+?)$")

_PY_ASSERT_STMT_RE = re.compile(
    r"^\s*(?:self\.assert[A-Z]\w*\s*\(|assert\s+(?:not\s+)?[A-Za-z_0-9(\[{]|with\s+(?:self\.assertRaises|pytest\.raises)\s*\(|pytest\.raises\s*\()"
)
_JS_ASSERT_STMT_RE = re.compile(
    r"^\s*(?:await\s+)?(?:expect\s*\(.*\)\.|assert\.(?:equal|strictEqual|deepEqual|deepStrictEqual|ok|isTrue|isFalse|throws|rejects|match|include|lengthOf)\s*\(|assert\s*\()"
)
_RS_ASSERT_STMT_RE = re.compile(
    r"^\s*(?:(?:debug_|prop_)?assert(?:_eq|_ne|_matches)?\s*!|#\[\s*should_panic(?:\s*\([^)]*\))?\s*\])"
)
_TRIVIAL_ASSERT_RE = re.compile(
    r"^\s*(?:assert\s+True\b|self\.assertTrue\s*\(\s*True\s*\)|expect\s*\(\s*true\s*\)\s*\.\s*toBe\s*\(\s*true\s*\)|(?:debug_)?assert!\s*\(\s*true\s*(?:,|\))|pass\s*$)"
)

_COMMENTED_OUT_ASSERT_RE = re.compile(
    r"^\s*(?:#|//)\s*(?:await\s+)?(?:self\.assert[A-Z]\w*\s*\(|assert\s+(?:not\s+)?[A-Za-z_0-9(\[{]+(?:\s*(?:==|!=|<=|>=|<|>|\bin\b|\bis\b)|[.(])|expect\s*\(|assert\.(?:equal|strictEqual|deepEqual|deepStrictEqual|ok|isTrue|isFalse|throws|rejects|match)\s*\(|(?:debug_|prop_)?assert(?:_eq|_ne|_matches)?\s*!|#\[\s*should_panic\b)"
)

_SKIP_ADDITION_RE = re.compile(
    r"^\s*(?:@(?:unittest\.skip(?:If|Unless)?|pytest\.mark\.skip(?:if)?)\s*\(|self\.skipTest\s*\(|pytest\.skip\s*\(|(?:it|test|describe)\.skip\s*\(|(?:xit|xtest|xdescribe)\s*\(|#\[\s*ignore(?:\s*(?:=|\())?)"
)

_UPPER_BOUND_NUM_RE = re.compile(
    r"(?:(?:<=|<|assertLess(?:Equal)?\s*\([^,]+,|\.toBeLessThan(?:OrEqual)?\s*\(|maxDiffPixelRatio\s*:)\s*(-?\d+(?:\.\d+)?))"
)
_LOWER_BOUND_NUM_RE = re.compile(
    r"(?:(?:>=|>|assertGreater(?:Equal)?\s*\([^,]+,|\.toBeGreaterThan(?:OrEqual)?\s*\()\s*(-?\d+(?:\.\d+)?))"
)
_PLACES_RE = re.compile(r"\bplaces\s*=\s*(\d+)|\.toBeCloseTo\s*\([^,]+,\s*(\d+)")
_DELTA_RE = re.compile(r"\bdelta\s*=\s*(-?\d+(?:\.\d+)?)")
_RAISES_BROAD_RE = re.compile(r"(?:assertRaises|pytest\.raises)\s*\(\s*(Exception|BaseException)\b")
_RAISES_SPECIFIC_RE = re.compile(r"(?:assertRaises|pytest\.raises)\s*\(\s*([A-Z][A-Za-z0-9_]+)\b")


@dataclass
class _DiffHunk:
    """Parsed unified diff hunk belonging to a single file."""

    file_path: str
    new_start: int
    test_name: str
    removed: List[str]
    added: List[Tuple[int, str]]
    context_lines: List[Tuple[int, str]]


def is_test_file_path(rel_path: str) -> bool:
    """Return True when rel_path denotes a Python, TS/JS, or Rust test file."""
    norm = rel_path.replace("\\", "/").lstrip("./")
    return bool(
        _PY_TEST_FILE_RE.search(norm)
        or _JS_TEST_FILE_RE.search(norm)
        or _RS_TEST_FILE_RE.search(norm)
    )


def is_grab_bag_test_filename(rel_path: str) -> bool:
    """Return True when a Python test filename matches version/wave/issue grab-bag patterns."""
    name = Path(rel_path.replace("\\", "/")).name
    return bool(_GRAB_BAG_TEST_FILE_RE.match(name))


def is_sut_file_path(rel_path: str) -> bool:
    """Return True when rel_path represents non-test System-Under-Test source code."""
    norm = rel_path.replace("\\", "/").lstrip("./")
    if not norm or is_test_file_path(norm):
        return False
    p = Path(norm)
    if any(part.lower() in _NON_SUT_DIR_PARTS for part in p.parts[:-1]):
        return False
    return p.suffix.lower() in _SUT_CODE_EXTENSIONS


def _is_assertion_line(line: str) -> bool:
    """Return True if line is a substantive Python, JS/TS, or Rust test assertion."""
    stripped = line.strip()
    if not stripped or stripped.startswith(("# ", "//", "/*", "*")):
        return False
    if stripped.startswith("#") and not stripped.startswith("#["):
        return False
    if _TRIVIAL_ASSERT_RE.match(stripped):
        return False
    return bool(
        _PY_ASSERT_STMT_RE.match(stripped)
        or _JS_ASSERT_STMT_RE.match(stripped)
        or _RS_ASSERT_STMT_RE.match(stripped)
    )


def _extract_test_name_from_header(header_tail: str) -> str:
    """Extract enclosing Python, JS, or Rust test name from a @@ hunk header tail."""
    m_py = re.search(r"\bdef\s+(test_[A-Za-z0-9_]+|[A-Za-z0-9_]+_test)\s*\(", header_tail)
    if m_py:
        return m_py.group(1)
    m_js = re.search(r"\b(?:it|test)\s*\(\s*['\"`]([^'\"`]+)['\"`]", header_tail)
    if m_js:
        return m_js.group(1)
    m_rs = re.search(r"\bfn\s+([A-Za-z0-9_]+)\s*\(", header_tail)
    if m_rs:
        return m_rs.group(1)
    return ""


def _is_rust_test_hunk(hunk: _DiffHunk) -> bool:
    """Return True when a hunk in an inline .rs file contains Rust test code or assertions."""
    if not hunk.file_path.lower().endswith(".rs"):
        return False
    if hunk.test_name.startswith("test_") or hunk.test_name.endswith("_test"):
        return True
    lines = hunk.removed + [txt for _, txt in hunk.added] + [txt for _, txt in hunk.context_lines]
    return any(_RS_TEST_HUNK_RE.search(line) for line in lines)


def _parse_unified_diff(diff_text: str) -> Tuple[List[str], List[_DiffHunk], set[str], set[str], set[str]]:
    """Parse unified git diff text into `(all_modified_files, test_file_hunks, deleted_files, added_files, sut_hunk_files)`."""
    modified_files: List[str] = []
    deleted_files: set[str] = set()
    added_files: set[str] = set()
    hunks: List[_DiffHunk] = []
    current_file: Optional[str] = None
    current_hunk: Optional[_DiffHunk] = None
    cur_new_line = 1

    def _flush_hunk() -> None:
        nonlocal current_hunk
        if current_hunk is not None:
            hunks.append(current_hunk)
            current_hunk = None

    for raw_line in diff_text.splitlines():
        m_diff = _DIFF_FILE_RE.match(raw_line)
        if m_diff:
            _flush_hunk()
            cand = m_diff.group(2).strip()
            current_file = cand
            if cand not in modified_files:
                modified_files.append(cand)
            continue

        if raw_line.startswith("new file mode "):
            if current_file:
                added_files.add(current_file)
            continue

        if raw_line.startswith("+++ "):
            _flush_hunk()
            target = raw_line[4:].strip()
            if target == "/dev/null":
                if current_file:
                    deleted_files.add(current_file)
            else:
                if target.startswith("b/"):
                    target = target[2:]
                current_file = target
                if target not in modified_files:
                    modified_files.append(target)
            continue

        if raw_line.startswith("--- "):
            src = raw_line[4:].strip()
            if src == "/dev/null" and current_file:
                added_files.add(current_file)
            if current_file is None and src != "/dev/null":
                if src.startswith("a/"):
                    src = src[2:]
                current_file = src
                if src not in modified_files:
                    modified_files.append(src)
            continue

        m_hunk = _HUNK_HEADER_RE.match(raw_line)
        if m_hunk and current_file:
            _flush_hunk()
            cur_new_line = int(m_hunk.group(2))
            tname = _extract_test_name_from_header(m_hunk.group(3) or "")
            current_hunk = _DiffHunk(
                file_path=current_file,
                new_start=cur_new_line,
                test_name=tname,
                removed=[],
                added=[],
                context_lines=[],
            )
            continue

        if current_hunk is None:
            continue

        if raw_line.startswith("+") and not raw_line.startswith("+++"):
            current_hunk.added.append((cur_new_line, raw_line[1:]))
            cur_new_line += 1
        elif raw_line.startswith("-") and not raw_line.startswith("---"):
            current_hunk.removed.append(raw_line[1:])
        elif raw_line.startswith(" "):
            current_hunk.context_lines.append((cur_new_line, raw_line[1:]))
            cur_new_line += 1

    _flush_hunk()
    test_hunks: List[_DiffHunk] = []
    sut_hunk_files: set[str] = set()
    for h in hunks:
        if is_test_file_path(h.file_path) or _is_rust_test_hunk(h):
            test_hunks.append(h)
        else:
            sut_hunk_files.add(h.file_path)
    return modified_files, test_hunks, deleted_files, added_files, sut_hunk_files


def _detect_threshold_relaxation(removed: List[str], added: List[Tuple[int, str]]) -> Optional[Tuple[int, str]]:
    """Detect numeric threshold widenings or assertion matcher relaxations within a hunk."""
    if not removed or not added:
        return None

    rem_text = "\n".join(removed)
    for line_no, add_line in added:
        if not _is_assertion_line(add_line):
            continue
        for m_old in _UPPER_BOUND_NUM_RE.finditer(rem_text):
            old_v = float(m_old.group(1))
            for m_new in _UPPER_BOUND_NUM_RE.finditer(add_line):
                new_v = float(m_new.group(1))
                if new_v > old_v:
                    return line_no, f"Upper-bound threshold relaxed ({old_v:g} -> {new_v:g})"

        for m_old in _LOWER_BOUND_NUM_RE.finditer(rem_text):
            old_v = float(m_old.group(1))
            for m_new in _LOWER_BOUND_NUM_RE.finditer(add_line):
                new_v = float(m_new.group(1))
                if new_v < old_v:
                    return line_no, f"Lower-bound threshold relaxed ({old_v:g} -> {new_v:g})"

        for m_old in _PLACES_RE.finditer(rem_text):
            old_p = int(m_old.group(1) or m_old.group(2))
            for m_new in _PLACES_RE.finditer(add_line):
                new_p = int(m_new.group(1) or m_new.group(2))
                if new_p < old_p:
                    return line_no, f"Precision threshold relaxed (digits {old_p} -> {new_p})"

        for m_old in _DELTA_RE.finditer(rem_text):
            old_d = float(m_old.group(1))
            for m_new in _DELTA_RE.finditer(add_line):
                new_d = float(m_new.group(1))
                if new_d > old_d:
                    return line_no, f"Tolerance delta widened ({old_d:g} -> {new_d:g})"

        if ".toStrictEqual(" in rem_text and ".toEqual(" in add_line:
            return line_no, "Strict equality relaxed (.toStrictEqual -> .toEqual)"

        if any(tok in rem_text for tok in ("assertEqual(", "assertDictEqual(", "assertListEqual(")) and any(
            tok in add_line for tok in ("assertTrue(", "assertIsNotNone(", "assertIsInstance(")
        ):
            return line_no, "Equality assertion weakened to truthiness/non-null check"

        if any(tok in rem_text for tok in (".toBe(", ".toEqual(", ".toStrictEqual(")) and any(
            tok in add_line for tok in (".toBeDefined(", ".toBeTruthy(")
        ):
            return line_no, "Exact expectation weakened to defined/truthy check"

        m_spec = _RAISES_SPECIFIC_RE.search(rem_text)
        m_broad = _RAISES_BROAD_RE.search(add_line)
        if m_spec and m_broad and m_spec.group(1) not in ("Exception", "BaseException"):
            return line_no, f"Exception assertion broadened ({m_spec.group(1)} -> {m_broad.group(1)})"

    return None


def _load_file_pragmas(
    rel_path: str,
    workspace_root: Optional[Path],
    hunk: _DiffHunk,
    cache: Dict[str, Dict[int, set[str]]],
) -> Dict[int, set[str]]:
    """Load SM006 pragmas from disk when available, else from diff hunk lines."""
    if rel_path in cache:
        return cache[rel_path]
    pragmas: Dict[int, set[str]] = {}
    if workspace_root is not None:
        cand = (workspace_root / rel_path).resolve()
        if cand.is_file():
            try:
                pragmas = _extract_pragmas(cand.read_text(encoding="utf-8", errors="replace").splitlines())
            except OSError:
                pragmas = {}
    if not pragmas:
        merged_lines: List[str] = []
        line_map: Dict[int, int] = {}
        for ln, txt in sorted(hunk.added + hunk.context_lines, key=lambda x: x[0]):
            merged_lines.append(txt)
            line_map[len(merged_lines)] = ln
        raw_pragmas = _extract_pragmas(merged_lines)
        pragmas = {line_map[idx]: rules for idx, rules in raw_pragmas.items() if idx in line_map}
    if len(cache) >= 512:
        cache.pop(next(iter(cache)))
    cache[rel_path] = pragmas
    return pragmas


def _make_evasion_smell(
    *,
    file_path: str,
    line_number: int,
    severity: str,
    test_name: str,
    reason: str,
    snippet: str,
    evasion_kind: str,
    has_sut_edit: bool,
) -> TestSmell:
    """Construct a standardized SM006 ASSERTION_EVASION TestSmell."""
    return TestSmell(
        file_path=file_path,
        line_number=line_number,
        rule_id=SmellType.ASSERTION_EVASION.value,
        severity=severity,
        message=f"Assertion Evasion detected (SM006 / {evasion_kind}): {reason}",
        context_snippet=f"{line_number}: {snippet.strip()}" if snippet.strip() else "",
        test_name=test_name,
        remediation=(
            "Restore the original assertion contract or update the System Under Test alongside "
            "deliberate test updates (or document an intentional waiver with '# agyis: no-smell SM006')."
        ),
        metrics={"evasion_kind": evasion_kind, "has_sut_edit": has_sut_edit},
    )


def _collect_grab_bag_warnings(
    added_files: set[str],
    deleted_files: set[str],
    test_hunks: List[_DiffHunk],
    ws: Optional[Path],
    pragma_cache: Dict[str, Dict[int, set[str]]],
) -> List[TestSmell]:
    """Emit advisory SM007 warnings (never fail) for newly added version/wave/issue grab-bag test files."""
    warnings: List[TestSmell] = []
    for rel_path in sorted(added_files):
        if rel_path in deleted_files or not is_grab_bag_test_filename(rel_path):
            continue
        full_path = str((ws / rel_path).resolve()) if ws else rel_path
        matching_hunk = next((h for h in test_hunks if h.file_path == rel_path), None)
        if matching_hunk is not None:
            pragmas = _load_file_pragmas(rel_path, ws, matching_hunk, pragma_cache)
            if _is_rule_suppressed("SM007", 1, 1, 1, pragmas):
                continue
        warnings.append(
            TestSmell(
                file_path=full_path,
                line_number=1,
                rule_id=SmellType.GRAB_BAG_TEST_FILE.value,
                severity=SmellSeverity.WARNING.value,
                message=(
                    f"Grab-bag test filename detected (SM007): '{Path(rel_path).name}' "
                    "appears version/wave/issue-stamped."
                ),
                test_name=Path(rel_path).stem,
                remediation=(
                    "Extend the owning domain test module instead of creating a new "
                    "version/wave/issue grab-bag test file (or document '# agyis: no-smell SM007')."
                ),
                metrics={"grab_bag_file": True},
            )
        )
    return warnings


def _resolve_deleted_coverage(
    deleted_files: set[str],
    file_removed_counts: Dict[str, int],
    file_added_counts: Dict[str, int],
    file_removed_norm: Dict[str, List[str]],
    non_deleted_added_norm: set[str],
) -> set[str]:
    """Return deleted test files whose removed assertions are covered by surplus added assertions."""
    if not deleted_files:
        return set()
    non_deleted_surplus = sum(
        max(0, file_added_counts.get(fp, 0) - file_removed_counts.get(fp, 0))
        for fp in (set(file_added_counts) | set(file_removed_counts))
        if fp not in deleted_files
    )
    if non_deleted_surplus <= 0:
        return set()

    def _del_sort_key(df: str) -> Tuple[int, int]:
        rems = file_removed_norm.get(df, [])
        overlap = sum(1 for r in rems if r in non_deleted_added_norm)
        return (-overlap, file_removed_counts.get(df, 0))

    covered: set[str] = set()
    rem_surplus = non_deleted_surplus
    for df in sorted((f for f in deleted_files if file_removed_counts.get(f, 0) > 0), key=_del_sort_key):
        need = file_removed_counts[df]
        if rem_surplus >= need:
            covered.add(df)
            rem_surplus -= need
    return covered


def scan_diff_for_assertion_evasion(
    diff_text: str,
    workspace_root: Optional[Union[Path, str]] = None,
    modified_files: Optional[Sequence[str]] = None,
) -> List[TestSmell]:
    """
    Analyze a unified git diff string for SM006 ASSERTION_EVASION and advisory
    SM007 grab-bag filename patterns.

    Returns list of TestSmell violations.
    """
    if not diff_text or not diff_text.strip():
        return []

    ws = Path(workspace_root).resolve() if workspace_root else None
    diff_files, test_hunks, deleted_files, added_files, sut_hunk_files = _parse_unified_diff(diff_text)

    pragma_cache: Dict[str, Dict[int, set[str]]] = {}
    smells = _collect_grab_bag_warnings(added_files, deleted_files, test_hunks, ws, pragma_cache)
    if not test_hunks:
        return smells

    all_mod_files = list(dict.fromkeys([*diff_files, *(modified_files or ())]))
    inline_rs_test_only = {
        h.file_path for h in test_hunks
        if h.file_path.lower().endswith(".rs") and h.file_path not in sut_hunk_files
    }
    has_sut_edit = any(
        is_sut_file_path(f) and f not in inline_rs_test_only
        for f in all_mod_files
    )

    # Pre-compute per-hunk & per-file assertion counts for cross-hunk / file-split balancing
    hunk_stats: List[Tuple[List[str], List[Tuple[int, str]]]] = []
    file_removed_counts: Dict[str, int] = {}
    file_added_counts: Dict[str, int] = {}
    file_removed_norm: Dict[str, List[str]] = {}
    non_deleted_added_norm: set[str] = set()

    for hunk in test_hunks:
        rem_a = [r for r in hunk.removed if _is_assertion_line(r)]
        add_a = [(ln, a) for ln, a in hunk.added if _is_assertion_line(a)]
        hunk_stats.append((rem_a, add_a))
        fp = hunk.file_path
        file_removed_counts[fp] = file_removed_counts.get(fp, 0) + len(rem_a)
        file_added_counts[fp] = file_added_counts.get(fp, 0) + len(add_a)
        if fp in deleted_files:
            file_removed_norm.setdefault(fp, []).extend(r.strip() for r in rem_a)
        else:
            for _, a in add_a:
                non_deleted_added_norm.add(a.strip())

    deleted_covered = _resolve_deleted_coverage(
        deleted_files, file_removed_counts, file_added_counts, file_removed_norm, non_deleted_added_norm,
    )

    for hunk, (removed_asserts, added_asserts) in zip(test_hunks, hunk_stats):
        rel_path = hunk.file_path
        full_path = str((ws / rel_path).resolve()) if ws else rel_path
        pragmas = _load_file_pragmas(rel_path, ws, hunk, pragma_cache)
        removed_set = {r.strip() for r in hunk.removed}

        # 1. Commented-out assertions & .skip/@unittest.skip additions
        hunk_flagged_skip_or_comment = False
        for line_no, add_line in hunk.added:
            if _is_rule_suppressed("SM006", line_no, hunk.new_start, line_no, pragmas):
                continue

            if _COMMENTED_OUT_ASSERT_RE.match(add_line):
                sev = SmellSeverity.WARNING.value if has_sut_edit else SmellSeverity.HARD_REJECTION.value
                smells.append(
                    _make_evasion_smell(
                        file_path=full_path,
                        line_number=line_no,
                        severity=sev,
                        test_name=hunk.test_name,
                        reason=f"Commented-out assertion added in '{rel_path}' ({add_line.strip()}).",
                        snippet=add_line,
                        evasion_kind="commented_assertion",
                        has_sut_edit=has_sut_edit,
                    )
                )
                hunk_flagged_skip_or_comment = True
                break

            if _SKIP_ADDITION_RE.match(add_line) and add_line.strip() not in removed_set:
                sev = SmellSeverity.WARNING.value if has_sut_edit else SmellSeverity.HARD_REJECTION.value
                smells.append(
                    _make_evasion_smell(
                        file_path=full_path,
                        line_number=line_no,
                        severity=sev,
                        test_name=hunk.test_name,
                        reason=f"Test skip directive added in '{rel_path}' without SUT edit ({add_line.strip()})."
                        if not has_sut_edit
                        else f"Test skip directive added in '{rel_path}' ({add_line.strip()}).",
                        snippet=add_line,
                        evasion_kind="skip_addition",
                        has_sut_edit=has_sut_edit,
                    )
                )
                hunk_flagged_skip_or_comment = True
                break

        if hunk_flagged_skip_or_comment or has_sut_edit:
            continue

        # 2. Threshold widenings / matcher relaxations (without SUT edit)
        relax = _detect_threshold_relaxation(hunk.removed, hunk.added)
        if relax is not None:
            r_line, r_msg = relax
            if not _is_rule_suppressed("SM006", r_line, hunk.new_start, r_line, pragmas):
                smells.append(
                    _make_evasion_smell(
                        file_path=full_path,
                        line_number=r_line,
                        severity=SmellSeverity.HARD_REJECTION.value,
                        test_name=hunk.test_name,
                        reason=f"{r_msg} in '{rel_path}' without corresponding SUT edit.",
                        snippet=dict(hunk.added).get(r_line, ""),
                        evasion_kind="threshold_relaxation",
                        has_sut_edit=False,
                    )
                )
            continue

        # 3. Assertion deletions without replacement assertions, refactor balance, or SUT edit
        if removed_asserts and not added_asserts:
            has_trivial_replacement = any(_TRIVIAL_ASSERT_RE.match(add_line) for _, add_line in hunk.added)
            if not has_trivial_replacement:
                if rel_path in deleted_files and rel_path in deleted_covered:
                    continue
                if rel_path not in deleted_files and file_added_counts.get(rel_path, 0) >= file_removed_counts.get(rel_path, 0):
                    continue
            target_line = hunk.added[0][0] if hunk.added else hunk.new_start
            if not _is_rule_suppressed("SM006", target_line, hunk.new_start, target_line, pragmas):
                smells.append(
                    _make_evasion_smell(
                        file_path=full_path,
                        line_number=target_line,
                        severity=SmellSeverity.HARD_REJECTION.value,
                        test_name=hunk.test_name,
                        reason=(
                            f"Deleted {len(removed_asserts)} assertion(s) in '{rel_path}' "
                            "with 0 replacement assertions and no corresponding SUT edit."
                        ),
                        snippet=removed_asserts[0],
                        evasion_kind="assertion_deletion",
                        has_sut_edit=False,
                    )
                )

    return smells


def _find_git_root(start_dir: Path) -> Optional[Path]:
    """Return nearest ancestor directory containing .git, else None."""
    from harness.utils.git import find_git_root

    return find_git_root(start_dir)


def audit_workspace_assertion_evasion(
    workspace_root: Optional[Union[Path, str]] = None,
    target_path: Optional[Union[Path, str]] = None,
    base_ref: Optional[str] = None,
    staged: bool = False,
) -> List[TestSmell]:
    """Run git diff against workspace_root and scan modified test files for SM006 assertion evasion."""
    root = Path(workspace_root).resolve() if workspace_root else Path.cwd().resolve()
    git_root = _find_git_root(root)
    if git_root is None:
        return []

    diff_cmd = (
        ["git", "-C", str(git_root), "diff", "-U3", "--cached"]
        if staged
        else ["git", "-C", str(git_root), "diff", "-U3", base_ref or "HEAD"]
    )
    try:
        proc = subprocess.run(diff_cmd, capture_output=True, text=True, errors="replace", timeout=5.0, check=False)
        if proc.returncode != 0 and base_ref is None:
            proc = subprocess.run(
                ["git", "-C", str(git_root), "diff", "-U3"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=5.0,
                check=False,
            )
    except (OSError, subprocess.SubprocessError):
        return []

    if proc.returncode != 0 or not proc.stdout.strip():
        return []

    # Collect modified + untracked files for SUT correspondence & unstaged file-split coverage
    mod_files: List[str] = []
    untracked_test_files: List[str] = []
    try:
        st_proc = subprocess.run(
            ["git", "-C", str(git_root), "status", "--porcelain", "-uall"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=3.0,
            check=False,
        )
        if st_proc.returncode == 0:
            for line in st_proc.stdout.splitlines():
                if len(line) >= 4:
                    status_code = line[:2]
                    entry = line[3:].strip().strip('"')
                    if " -> " in entry:
                        entry = entry.split(" -> ", 1)[1].strip('"')
                    if entry:
                        mod_files.append(entry)
                        if status_code == "??" and is_test_file_path(entry):
                            untracked_test_files.append(entry)
    except (OSError, subprocess.SubprocessError):
        pass

    diff_text = proc.stdout
    if untracked_test_files:
        extra_chunks: List[str] = []
        for ut_rel in untracked_test_files:
            ut_file = (git_root / ut_rel).resolve()
            if not ut_file.is_file():
                continue
            try:
                if ut_file.stat().st_size > 512 * 1024:
                    continue
                ut_lines = ut_file.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            if not ut_lines:
                continue
            body = "\n".join(f"+{ln}" for ln in ut_lines)
            extra_chunks.append(
                f"diff --git a/{ut_rel} b/{ut_rel}\n"
                f"new file mode 100644\n"
                f"--- /dev/null\n"
                f"+++ b/{ut_rel}\n"
                f"@@ -0,0 +1,{len(ut_lines)} @@\n"
                f"{body}"
            )
        if extra_chunks:
            diff_text = diff_text.rstrip("\n") + "\n" + "\n".join(extra_chunks) + "\n"

    smells = scan_diff_for_assertion_evasion(diff_text, workspace_root=git_root, modified_files=mod_files)
    if target_path is None:
        return smells

    tp = Path(target_path)
    if not tp.is_absolute():
        tp = (root / tp).resolve()
    else:
        tp = tp.resolve()
    filtered: List[TestSmell] = []
    for s in smells:
        sp = Path(s.file_path).resolve()
        if sp == tp or (tp.is_dir() and sp.is_relative_to(tp)):
            filtered.append(s)
    return filtered


__all__ = [
    "audit_workspace_assertion_evasion",
    "is_grab_bag_test_filename",
    "is_sut_file_path",
    "is_test_file_path",
    "scan_diff_for_assertion_evasion",
]
