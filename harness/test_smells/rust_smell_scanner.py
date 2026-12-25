# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Rust #[test] / #[tokio::test] anti-synthetic test smell scanner (RS-SM001..RS-SM003)."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Dict, List, Optional, Set, Tuple

from harness.test_smells.smell_models import (
    SmellSeverity,
    TestSmell,
    _extract_pragmas,
    _get_context_snippet,
    _is_rule_suppressed,
)

_TEST_ATTR_RE = re.compile(
    r"#\[\s*(?:[a-zA-Z_][a-zA-Z0-9_]*::)*test(?:\s*\([^)]*\))?\s*\]"
)
_SHOULD_PANIC_RE = re.compile(r"#\[\s*should_panic(?:\s*\([^)]*\))?\s*\]")
_FN_HEAD_RE = re.compile(
    r"\b(?:pub(?:\s*\([^)]*\))?\s+)?(?:async\s+)?fn\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*"
)
_ASSERT_MACRO_RE = re.compile(
    r"\b(?:assert|assert_eq|assert_ne|assert_matches|debug_assert|debug_assert_eq|debug_assert_ne|"
    r"prop_assert|prop_assert_eq|prop_assert_ne)\s*!"
)
_BRANCH_PANIC_MACRO_RE = re.compile(r"\b(?:panic|unreachable)\s*!")
_BRANCH_HEADER_RE = re.compile(r"(?:^|[;{}()\s])(?:match|if|else)\b")


def _has_branch_panic_assert(masked_body: str) -> bool:
    """Returns True when panic!/unreachable! executes inside a match or if/else branch."""
    if not _BRANCH_PANIC_MACRO_RE.search(masked_body):
        return False
    # Track open brace stack tagging whether each `{` belongs to a match/if/else branch.
    branch_stack: List[bool] = []
    last_boundary = 0
    for idx, ch in enumerate(masked_body):
        if ch == "{":
            header = masked_body[last_boundary:idx]
            is_branch = bool(_BRANCH_HEADER_RE.search(header))
            branch_stack.append(is_branch)
            last_boundary = idx + 1
        elif ch == "}":
            if branch_stack:
                branch_stack.pop()
            last_boundary = idx + 1
        elif ch == ";":
            last_boundary = idx + 1
        elif ch == "p" or ch == "u":
            if idx > 0 and (masked_body[idx - 1].isalnum() or masked_body[idx - 1] == "_"):
                continue
            m = _BRANCH_PANIC_MACRO_RE.match(masked_body, idx)
            if m is None:
                continue
            if any(branch_stack):
                return True
    return False
_FN_CALL_RE = re.compile(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\s*\(")
_TRIVIAL_STMT_RE = re.compile(
    r"^(?:\(\s*\)|return(?:\s+(?:\(\s*\)|Ok\s*\(\s*\(\s*\)\s*\)))?|Ok\s*\(\s*\(\s*\)\s*\)|let\s+_\s*=[^;]+)?$"
)
_ASSERT_TRUE_RE = re.compile(r"\b(?:debug_)?assert!\s*\(\s*true\s*(?:,|\))")
_ASSERT_EQ_IDENT_RE = re.compile(
    r"\b(?:debug_)?assert_eq!\s*\(\s*([^,()]+?)\s*,\s*([^,()]+?)\s*(?:,|\))"
)
_LITERAL_RE = re.compile(
    r"^(?:true|false|-?\d+(?:\.\d+)?(?:_[a-z0-9]+)?|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*')$"
)
_EXISTENCE_ONLY_ASSERT_RE = re.compile(
    r"\bassert!\s*\([^;]*\.(?:exists|is_file)\s*\(\s*\)"
)
_IMAGE_REF_RE = re.compile(r"\.(?:png|jpg|jpeg|webp|bmp)\b|screenshot|snapshot", re.IGNORECASE)
_IMAGE_BYTES_COMPARE_RE = re.compile(
    r"\b(?:read|read_to_end|to_bytes|as_bytes|pixels|into_raw|as_raw|diff_images|rgba)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)  # agyis: no-mutant internal immutable value record
class _RustFnSpan:
    name: str
    attr_start: int
    start_line: int
    end_line: int
    body: str
    raw_body: str
    is_test: bool
    has_should_panic: bool


def _consume_rust_char_literal(code: str, start: int) -> int:
    """Returns end index past a Rust char/byte literal `'x'` or `'\\x'`, or start if a lifetime `'a`."""
    n = len(code)
    j = start + 1
    if j >= n:
        return start
    if code[j] == "\\":
        j += 2
        if j < n and code[j - 1] == "x":
            j += 2
        elif j < n and code[j - 1] == "u" and j < n and code[j] == "{":
            close_u = code.find("}", j + 1)
            j = (close_u + 1) if close_u != -1 else n
    else:
        j += 1
    if j < n and code[j] == "'":
        return j + 1
    return start


def _consume_rust_raw_string(code: str, start: int) -> int:
    """Returns end index past a Rust raw string (`r"..."`, `r#"..."#`, `br"..."`), or start if not one."""
    n = len(code)
    i = start
    if code[i] == "b" and i + 1 < n and code[i + 1] == "r":
        i += 2
    elif code[i] == "r":
        i += 1
    else:
        return start
    hashes = 0
    while i < n and code[i] == "#":
        hashes += 1
        i += 1
    if i >= n or code[i] != '"':
        return start
    closer = '"' + ("#" * hashes)
    end = code.find(closer, i + 1)
    return (end + len(closer)) if end != -1 else n


def mask_rust_comments_and_strings(code: str) -> str:
    """Replaces Rust comments, strings, raw strings, and char literals with spaces preserving lines."""
    out: List[str] = []
    i = 0
    n = len(code)
    while i < n:
        ch = code[i]
        nxt = code[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            while i < n and code[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == "/" and nxt == "*":
            depth = 1
            out.extend((" ", " "))
            i += 2
            while i < n and depth > 0:
                if code[i] == "/" and i + 1 < n and code[i + 1] == "*":
                    depth += 1
                    out.extend((" ", " "))
                    i += 2
                elif code[i] == "*" and i + 1 < n and code[i + 1] == "/":
                    depth -= 1
                    out.extend((" ", " "))
                    i += 2
                else:
                    out.append("\n" if code[i] == "\n" else " ")
                    i += 1
            continue
        if ch in ("r", "b"):
            raw_end = _consume_rust_raw_string(code, i)
            if raw_end > i:
                out.extend("\n" if c == "\n" else " " for c in code[i:raw_end])
                i = raw_end
                continue
        if ch == "b" and nxt == "'":
            ch_end = _consume_rust_char_literal(code, i + 1)
            if ch_end > i + 1:
                out.extend("\n" if c == "\n" else " " for c in code[i:ch_end])
                i = ch_end
                continue
        if ch == "'":
            ch_end = _consume_rust_char_literal(code, i)
            if ch_end > i:
                out.extend("\n" if c == "\n" else " " for c in code[i:ch_end])
                i = ch_end
                continue
        if ch == '"':
            out.append(" ")
            i += 1
            while i < n:
                c = code[i]
                if c == "\\" and i + 1 < n:
                    out.append(" ")
                    out.append("\n" if code[i + 1] == "\n" else " ")
                    i += 2
                    continue
                out.append("\n" if c == "\n" else " ")
                i += 1
                if c == '"':
                    break
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _find_matching_brace(masked: str, open_idx: int) -> int:
    depth = 0
    for idx in range(open_idx, len(masked)):
        ch = masked[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return idx
    return len(masked) - 1


def _strip_comments_keep_strings(code: str) -> str:
    """Strips Rust // and /* */ comments while preserving string, raw-string, and char literals."""
    out: List[str] = []
    i = 0
    n = len(code)
    in_str = False
    while i < n:
        ch = code[i]
        nxt = code[i + 1] if i + 1 < n else ""
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(nxt)
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch in ("r", "b"):
            raw_end = _consume_rust_raw_string(code, i)
            if raw_end > i:
                out.append(code[i:raw_end])
                i = raw_end
                continue
        if ch == "b" and nxt == "'":
            ch_end = _consume_rust_char_literal(code, i + 1)
            if ch_end > i + 1:
                out.append(code[i:ch_end])
                i = ch_end
                continue
        if ch == "'":
            ch_end = _consume_rust_char_literal(code, i)
            if ch_end > i:
                out.append(code[i:ch_end])
                i = ch_end
                continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and nxt == "/":
            while i < n and code[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == "/" and nxt == "*":
            depth = 1
            out.extend((" ", " "))
            i += 2
            while i < n and depth > 0:
                if code[i] == "/" and i + 1 < n and code[i + 1] == "*":
                    depth += 1
                    out.extend((" ", " "))
                    i += 2
                elif code[i] == "*" and i + 1 < n and code[i + 1] == "/":
                    depth -= 1
                    out.extend((" ", " "))
                    i += 2
                else:
                    out.append("\n" if code[i] == "\n" else " ")
                    i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _find_fn_open_brace(masked: str, pos: int) -> Optional[int]:
    """Advances past optional generics and balanced parameter list to the function body `{`."""
    n = len(masked)
    i = pos
    while i < n and masked[i] in " \t\r\n":
        i += 1
    if i < n and masked[i] == "<":
        depth = 0
        while i < n:
            if masked[i] == "<":
                depth += 1
            elif masked[i] == ">":
                depth -= 1
                if depth == 0:
                    i += 1
                    break
            i += 1
    while i < n and masked[i] in " \t\r\n":
        i += 1
    if i >= n or masked[i] != "(":
        return None
    p_depth = 0
    while i < n:
        if masked[i] == "(":
            p_depth += 1
        elif masked[i] == ")":
            p_depth -= 1
            if p_depth == 0:
                i += 1
                break
        i += 1
    while i < n:
        if masked[i] == "{":
            return i
        if masked[i] == ";":
            return None
        i += 1
    return None


def _extract_rust_functions(content: str, masked: str) -> List[_RustFnSpan]:
    """Extracts all Rust fn spans in a file along with #[test]/#[should_panic] metadata."""
    spans: List[_RustFnSpan] = []
    for m in _FN_HEAD_RE.finditer(masked):
        fn_name = m.group(1)
        open_brace = _find_fn_open_brace(masked, m.end())
        if open_brace is None:
            continue
        close_brace = _find_matching_brace(masked, open_brace)
        prefix_start = max(0, m.start() - 400)
        prefix_slice = masked[prefix_start : m.start()]
        cut = max(prefix_slice.rfind("}"), prefix_slice.rfind(";"), prefix_slice.rfind("{"))
        attr_block = prefix_slice[cut + 1 :] if cut >= 0 else prefix_slice
        is_test = bool(_TEST_ATTR_RE.search(attr_block))
        has_should_panic = bool(_SHOULD_PANIC_RE.search(attr_block))
        start_line = masked[: m.start()].count("\n") + 1
        end_line = masked[: close_brace + 1].count("\n") + 1
        spans.append(
            _RustFnSpan(
                name=fn_name,
                attr_start=prefix_start + (cut + 1 if cut >= 0 else 0),
                start_line=start_line,
                end_line=end_line,
                body=masked[open_brace + 1 : close_brace],
                raw_body=content[open_brace + 1 : close_brace],
                is_test=is_test,
                has_should_panic=has_should_panic,
            )
        )
    return spans


def _resolve_asserting_helpers(spans: List[_RustFnSpan]) -> Set[str]:
    """Transitively finds file-local helper functions that execute assertion macros."""
    fn_bodies: Dict[str, str] = {sp.name: sp.body for sp in spans}
    asserting: Set[str] = {
        name for name, body in fn_bodies.items()
        if _ASSERT_MACRO_RE.search(body) or _has_branch_panic_assert(body)
    }
    changed = True
    while changed:
        changed = False
        for name, body in fn_bodies.items():
            if name in asserting:
                continue
            callees = set(_FN_CALL_RE.findall(body))
            if callees & asserting:
                asserting.add(name)
                changed = True
    return asserting


def _is_empty_or_trivial_body(raw_body: str) -> bool:
    no_comments = _strip_comments_keep_strings(raw_body).strip()
    if not no_comments:
        return True
    stmts = [s.strip() for s in no_comments.split(";") if s.strip()]
    if not stmts:
        return True
    return all(_TRIVIAL_STMT_RE.match(st) for st in stmts)


def _find_tautological_assertion(masked_body: str, raw_body_no_comments: str) -> Optional[Tuple[int, str]]:
    if m := _ASSERT_TRUE_RE.search(masked_body):
        return masked_body[: m.start()].count("\n"), m.group(0).strip()
    for m in _ASSERT_EQ_IDENT_RE.finditer(masked_body):
        lhs, rhs = m.group(1).strip(), m.group(2).strip()
        if (lhs == rhs and lhs) or (_LITERAL_RE.match(lhs) and _LITERAL_RE.match(rhs)):
            return masked_body[: m.start()].count("\n"), m.group(0).strip()
    for m in _EXISTENCE_ONLY_ASSERT_RE.finditer(masked_body):
        raw_slice = raw_body_no_comments[m.start() : m.end()]
        if _IMAGE_REF_RE.search(raw_slice) and not _IMAGE_BYTES_COMPARE_RE.search(masked_body):
            return masked_body[: m.start()].count("\n"), m.group(0).strip()
    return None


def has_rust_tests(content: str) -> bool:
    """Fast check for whether a .rs source file contains any #[test] / #[tokio::test] function."""
    if "test" not in content:
        return False
    return bool(_TEST_ATTR_RE.search(content))


class RustTestSmellScanner:
    """Audits Rust #[test] / #[tokio::test] functions for RS-SM001, RS-SM002, and RS-SM003."""

    def __init__(self, file_path: str, content: str):
        self.file_path = file_path
        self.content = content
        self.lines = content.splitlines()
        self.pragmas = _extract_pragmas(self.lines)
        self.smells: List[TestSmell] = []
        self.scanned_tests = 0

    def scan(self) -> Tuple[List[TestSmell], int]:
        masked = mask_rust_comments_and_strings(self.content)
        spans = _extract_rust_functions(self.content, masked)
        asserting_helpers = _resolve_asserting_helpers(spans)

        for sp in spans:
            if not sp.is_test:
                continue
            self.scanned_tests += 1
            no_comments = _strip_comments_keep_strings(sp.raw_body)

            # RS-SM001: empty or trivial test body
            if _is_empty_or_trivial_body(sp.raw_body):
                if not _is_rule_suppressed("RS-SM001", sp.start_line, sp.start_line, sp.end_line, self.pragmas):
                    self.smells.append(
                        TestSmell(
                            file_path=self.file_path,
                            line_number=sp.start_line,
                            rule_id="RS-SM001",
                            severity=SmellSeverity.HARD_REJECTION.value,
                            message=f"Empty or trivial Rust test '{sp.name}' executes no meaningful verification.",
                            context_snippet=_get_context_snippet(self.lines, sp.start_line),
                            test_name=sp.name,
                            remediation="Exercise the system under test and assert observable state or outputs.",
                        )
                    )
                continue

            # RS-SM003: tautological or screenshot existence-only assertion
            taut = _find_tautological_assertion(sp.body, no_comments)
            if taut is not None:
                rel_line, expr = taut
                line_no = sp.start_line + rel_line
                if not _is_rule_suppressed("RS-SM003", line_no, sp.start_line, sp.end_line, self.pragmas):
                    self.smells.append(
                        TestSmell(
                            file_path=self.file_path,
                            line_number=line_no,
                            rule_id="RS-SM003",
                            severity=SmellSeverity.HARD_REJECTION.value,
                            message=f"Tautological or existence-only Rust assertion '{expr}' in test '{sp.name}'.",
                            context_snippet=_get_context_snippet(self.lines, line_no),
                            test_name=sp.name,
                            remediation="Replace literal/identical/existence-only assertions with real state or byte-buffer checks.",
                        )
                    )

            # RS-SM002: missing assertions (with branch panic!/unreachable! and file-local helper resolution)
            has_direct_assert = (
                bool(_ASSERT_MACRO_RE.search(sp.body))
                or _has_branch_panic_assert(sp.body)
                or sp.has_should_panic
            )
            callees = set(_FN_CALL_RE.findall(sp.body)) - {sp.name}
            has_helper_assert = bool(callees & asserting_helpers)
            if not has_direct_assert and not has_helper_assert:
                if not _is_rule_suppressed("RS-SM002", sp.start_line, sp.start_line, sp.end_line, self.pragmas):
                    self.smells.append(
                        TestSmell(
                            file_path=self.file_path,
                            line_number=sp.start_line,
                            rule_id="RS-SM002",
                            severity=SmellSeverity.WARNING.value,
                            message=(
                                f"Missing assertions in Rust test '{sp.name}': no assert*/#[should_panic] macro "
                                "or asserting file-local helper found."
                            ),
                            context_snippet=_get_context_snippet(self.lines, sp.start_line),
                            test_name=sp.name,
                            remediation="Add assert!/assert_eq!/assert_ne! checks or annotate intentional smoke tests with '// agyis: no-smell RS-SM002'.",
                        )
                    )

        return self.smells, self.scanned_tests


__all__ = [
    "RustTestSmellScanner",
    "has_rust_tests",
    "mask_rust_comments_and_strings",
]
