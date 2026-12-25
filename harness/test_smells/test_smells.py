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


_UI_FRAMEWORK_IMPORT_RE = re.compile(
    r"""(?:from\s+['"]|require\s*\(\s*['"])(?:react|vue|svelte|solid-js|preact|@testing-library/|enzyme|[^'"]*\.(?:vue|svelte|tsx|jsx))""",
    re.IGNORECASE,
)
_SM002_PRECEDING_RE = re.compile(
    r"(?:\.|\?\.|<|\bnew|\bfunction(?:\s*\*)?|\bclass|\bextends|\bimplements|\btypeof|\binstanceof)$"
)
_NON_JSX_FACTORY_PREFIXES = (
    "Create", "Build", "Make", "Get", "Set", "Fetch", "Load", "Parse", "Format",
    "Validate", "Mock", "Stub", "Spy", "Setup", "Init", "Compute", "Calculate",
    "Convert", "Transform", "Resolve", "Find", "Filter", "Merge", "Clone",
    "Serialize", "Deserialize", "Encode", "Decode",
)
_NON_JSX_FACTORY_SUFFIXES = (
    "Factory", "Builder", "Helper", "Validator", "Parser", "Serializer",
    "Formatter", "Encoder", "Decoder", "Client", "Service", "Store",
    "Manager", "Config", "Options", "Schema", "Error", "Exception",
)
_UI_NOUN_SUFFIXES = (
    "Component", "Modal", "Dialog", "Form", "Card", "Button", "Page", "View", "Panel", "Widget",
)


class TSJSTestSmellScanner:
    """
    Fast lexical and AST-like scanner auditing TypeScript and JavaScript test suites.
    """

    def __init__(self, file_path: str, content: str):
        self.file_path = file_path
        self.content = content
        self.lines = content.splitlines()
        self.pragmas = _extract_pragmas(self.lines)
        self.smells: List[TestSmell] = []
        self.exemptions: List[BoundaryExemptionRecord] = []
        self.scanned_tests = 0
        self._masked_file = self._mask_js_strings_and_comments_preserve_lines(content)
        self._jsx_tags: Set[str] = set(re.findall(r"<\s*([A-Z][a-zA-Z0-9_]*)\b", self._masked_file))
        self._has_ui_context = (
            Path(file_path).suffix.lower() in {".tsx", ".jsx"}
            or bool(self._jsx_tags)
            or bool(_UI_FRAMEWORK_IMPORT_RE.search(content))
        )
        self._local_non_jsx_funcs = self._find_local_non_jsx_functions(self._masked_file)

    @classmethod
    def _find_local_non_jsx_functions(cls, masked_code: str) -> Set[str]:
        """Identify PascalCase `function Foo(...) { ... }` helpers in file whose body contains no JSX."""
        non_jsx: Set[str] = set()
        for m in re.finditer(r"\bfunction(?:\s*\*)?\s+([A-Z][a-zA-Z0-9_]*)\s*\([^)]*\)\s*\{", masked_code):
            name = m.group(1)
            end_idx = cls._find_block_end(masked_code, m.end() - 1, len(masked_code))
            body = masked_code[m.end() : end_idx]
            if not re.search(r"<\s*(?:[A-Za-z][A-Za-z0-9_.-]*|>)", body) and not re.search(
                r"\b(?:createElement|jsx|jsxs)\s*\(", body
            ):
                non_jsx.add(name)
        return non_jsx

    @staticmethod
    def _find_jsx_mount_spans(masked_block: str) -> List[Tuple[int, int]]:
        """Return parenthesized argument spans of render/mount/createElement calls containing JSX or createElement."""
        spans: List[Tuple[int, int]] = []
        n = len(masked_block)
        for m in re.finditer(r"\b(?:render|mount|shallow|renderHook|createElement|jsx|jsxs)\s*\(", masked_block):
            open_idx = m.end() - 1
            depth = 0
            i = open_idx
            while i < n:
                ch = masked_block[i]
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        inner = masked_block[open_idx + 1 : i]
                        if re.search(r"<\s*(?:[A-Z][A-Za-z0-9_]*|>)|\b(?:createElement|jsx|jsxs)\s*\(", inner):
                            spans.append((open_idx, i))
                        break
                i += 1
        return spans

    @staticmethod
    def _find_block_end(content: str, open_brace_idx: int, hard_limit: int) -> int:
        """Finds matching closing '}' for a TS/JS block while ignoring strings and comments."""
        depth = 0
        i = open_brace_idx
        n = min(len(content), hard_limit)
        in_str: Optional[str] = None
        in_line_comment = False
        in_block_comment = False
        while i < n:
            ch = content[i]
            nxt = content[i + 1] if i + 1 < n else ""
            if in_line_comment:
                if ch == "\n":
                    in_line_comment = False
                i += 1
                continue
            if in_block_comment:
                if ch == "*" and nxt == "/":
                    in_block_comment = False
                    i += 2
                    continue
                i += 1
                continue
            if in_str is not None:
                if ch == "\\":
                    i += 2
                    continue
                if ch == in_str:
                    in_str = None
                i += 1
                continue
            if ch == "/" and nxt == "/":
                in_line_comment = True
                i += 2
                continue
            if ch == "/" and nxt == "*":
                in_block_comment = True
                i += 2
                continue
            if ch in ("'", '"', "`"):
                in_str = ch
                i += 1
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return i + 1
            i += 1
        return n

    @staticmethod
    def _strip_js_comments_preserve_lines(code: str) -> str:
        """Replaces // and /* */ comments with spaces while preserving newlines and string literals."""
        out: List[str] = []
        i = 0
        n = len(code)
        in_str: Optional[str] = None
        while i < n:
            ch = code[i]
            nxt = code[i + 1] if i + 1 < n else ""
            if in_str is not None:
                out.append(ch)
                if ch == "\\" and i + 1 < n:
                    out.append(nxt)
                    i += 2
                    continue
                if ch == in_str:
                    in_str = None
                i += 1
                continue
            if ch in ("'", '"', "`"):
                in_str = ch
                out.append(ch)
                i += 1
                continue
            if ch == "/" and nxt == "/":
                while i < n and code[i] != "\n":
                    out.append(" ")
                    i += 1
                continue
            if ch == "/" and nxt == "*":
                out.append(" ")
                out.append(" ")
                i += 2
                while i < n:
                    if code[i] == "*" and i + 1 < n and code[i + 1] == "/":
                        out.append(" ")
                        out.append(" ")
                        i += 2
                        break
                    out.append("\n" if code[i] == "\n" else " ")
                    i += 1
                continue
            out.append(ch)
            i += 1
        return "".join(out)

    @staticmethod
    def _mask_js_strings_and_comments_preserve_lines(code: str) -> str:
        """Masks single/double/template string literals and JS comments while preserving line count."""
        return mask_js_strings_and_comments_preserve_lines(code)

    def scan(self) -> Tuple[List[TestSmell], List[BoundaryExemptionRecord], int]:
        """Executes lexical analysis on the test file."""
        # 1. Boundary inspection from imports or file stem
        boundary_modules = []
        stem_tokens = {tok for tok in Path(self.file_path).stem.lower().replace("-", "_").replace(".", "_").split("_") if tok}
        for kw in BOUNDARY_PATH_KEYWORDS:
            if kw in stem_tokens:
                boundary_modules.append(f"path:{kw}")

        for mod in BOUNDARY_MODULES:
            if f"'{mod}'" in self.content or f'"{mod}"' in self.content or f"require('{mod}')" in self.content:
                boundary_modules.append(mod)

        # 2. Extract test/it blocks
        test_block_pattern = re.compile(
            r'\b(?:it|test|xit|xtest|fit)'
            r'(?:\.(?!each\b)[a-zA-Z0-9_$]+)*'
            r'(?:\.each(?:\s*\((?:[^()]|\([^()]*\))*\)|\s*`[^`]*`))?'
            r'\s*\(\s*(?P<quote>[\'"`])(?P<name>.*?)(?P=quote)\s*,\s*'
            r'(?:'
            r'(?:async\s*)?(?:\([^)]*\)|[a-zA-Z0-9_$]+)\s*=>'
            r'|'
            r'(?:async\s+)?function(?:\s+[a-zA-Z0-9_$]+)?\s*\([^)]*\)'
            r')\s*\{',
            re.MULTILINE,
        )

        matches = list(test_block_pattern.finditer(self.content))
        self.scanned_tests = len(matches)

        for i, match in enumerate(matches):
            test_name = match.group("name")
            start_pos = match.start()
            next_start = matches[i + 1].start() if i + 1 < len(matches) else len(self.content)
            open_brace_idx = match.end() - 1
            end_pos = self._find_block_end(self.content, open_brace_idx, next_start)
            block_code = self.content[start_pos:end_pos]
            start_line = self.content[:start_pos].count("\n") + 1
            end_line = start_line + block_code.count("\n")

            self._audit_block(test_name, block_code, start_line, end_line, boundary_modules)

        # 3. If no test blocks were found (e.g. file-level helper test), scan whole file
        if self.scanned_tests == 0 and ("expect(" in self.content or "assert(" in self.content):
            self.scanned_tests = 1
            self._audit_block("suite", self.content, 1, len(self.lines), boundary_modules)

        return self.smells, self.exemptions, self.scanned_tests

    def _audit_sm001_zero_state_tautology(
        self,
        test_name: str,
        code_no_comments: str,
        start_line: int,
        end_line: int,
    ) -> Tuple[int, int]:
        mock_matchers = len(re.findall(r'\.(?:toHaveBeenCalled|toBeCalled)', code_no_comments))
        state_matchers = len(
            re.findall(
                r'\.(?:toBe|toEqual|toStrictEqual|toMatch|toContain|toHaveLength|toHaveProperty|toBeDefined|toBeNull|toBeTruthy|toBeFalsy|toThrow|toBeGreaterThan|toBeLessThan)\s*\(',
                code_no_comments,
            )
        )
        if mock_matchers >= 1 and state_matchers == 0:
            if not _is_rule_suppressed("SM001", start_line, start_line, end_line, self.pragmas):
                self.smells.append(
                    TestSmell(
                        file_path=self.file_path,
                        line_number=start_line,
                        rule_id=SmellType.ZERO_STATE_TAUTOLOGY.value,
                        severity=SmellSeverity.HARD_REJECTION.value,
                        message=(
                            f"Zero-State Tautology detected (It == 1.0): Test '{test_name}' asserts "
                            f"{mock_matchers} mock call(s) with 0 state/data assertions."
                        ),
                        context_snippet=_get_context_snippet(self.lines, start_line),
                        test_name=test_name,
                        remediation="Add assertions verifying returned values, mutated properties, or persistent data records.",
                        metrics={"mock_matchers": mock_matchers, "state_matchers": state_matchers, "it": 1.0},
                    )
                )
        return mock_matchers, state_matchers

    def _audit_sm002_direct_component_calls(
        self,
        test_name: str,
        block_code: str,
        start_line: int,
        end_line: int,
    ) -> None:
        masked_block = self._mask_js_strings_and_comments_preserve_lines(block_code)
        mount_spans = self._find_jsx_mount_spans(masked_block)
        block_jsx_tags = set(re.findall(r"<\s*([A-Z][a-zA-Z0-9_]*)\b", masked_block))
        pascal_call_pattern = re.compile(r"\b([A-Z][a-zA-Z0-9]+)\s*\(")
        for p_match in pascal_call_pattern.finditer(masked_block):
            callee = p_match.group(1)
            callee_start = p_match.start(1)
            cur_line = start_line + masked_block[:callee_start].count("\n")

            if callee in JS_BUILTIN_PASCAL_CASE or callee in block_jsx_tags or callee in self._jsx_tags:
                continue
            if callee in self._local_non_jsx_funcs:
                continue
            prefix = masked_block[:callee_start].rstrip()
            if _SM002_PRECEDING_RE.search(prefix):
                continue
            if any(s_idx <= callee_start <= e_idx for s_idx, e_idx in mount_spans):
                continue
            if not callee.endswith("Component"):
                if not self._has_ui_context:
                    continue
                if callee.endswith(_NON_JSX_FACTORY_SUFFIXES):
                    continue
                if callee.startswith(_NON_JSX_FACTORY_PREFIXES) and not callee.endswith(_UI_NOUN_SUFFIXES):
                    continue
            if not _is_rule_suppressed("SM002", cur_line, start_line, end_line, self.pragmas):
                self.smells.append(
                    TestSmell(
                        file_path=self.file_path,
                        line_number=cur_line,
                        rule_id=SmellType.DIRECT_COMPONENT_CALL.value,
                        severity=SmellSeverity.HARD_REJECTION.value,
                        message=(
                            f"Direct component function call detected: Invoking '{callee}()' directly "
                            f"instead of mounting via render() / mount()."
                        ),
                        context_snippet=_get_context_snippet(self.lines, cur_line),
                        test_name=test_name,
                        remediation="Mount the component using @testing-library/react ('render(<Component />)') or @vue/test-utils ('mount(Component)').",
                        metrics={"component": callee},
                    )
                )

    def _audit_sm003_fake_vrt(
        self,
        test_name: str,
        block_code: str,
        block_lines: List[str],
        start_line: int,
        end_line: int,
    ) -> None:
        fake_vrt_pattern = re.compile(
            r'expect\s*\(\s*(?:fs\.)?existsSync\s*\((.*?)\)\s*\)\s*\.\s*(?:toBe\s*\(\s*true\s*\)|toBeTruthy\s*\(\s*\))'
        )
        has_vrt_diff = any(
            re.search(r'(?:\b|\.)' + re.escape(ind) + r'\s*\(', block_code)
            for ind in VRT_DIFF_INDICATORS
        )
        for offset, bline in enumerate(block_lines):
            cur_line = start_line + offset
            match = fake_vrt_pattern.search(bline)
            if match and not has_vrt_diff:
                arg = match.group(1).lower()
                is_screenshot = any(ext in arg for ext in (".png", ".jpg", ".jpeg", ".webp", "screenshot", "snapshot"))
                if is_screenshot and not _is_rule_suppressed("SM003", cur_line, start_line, end_line, self.pragmas):
                    self.smells.append(
                        TestSmell(
                            file_path=self.file_path,
                            line_number=cur_line,
                            rule_id=SmellType.FAKE_VRT.value,
                            severity=SmellSeverity.HARD_REJECTION.value,
                            message=(
                                f"Fake Visual Regression Test detected: Test '{test_name}' asserts filesystem existence "
                                f"of screenshot without pixel/image comparison."
                            ),
                            context_snippet=_get_context_snippet(self.lines, cur_line),
                            test_name=test_name,
                            remediation="Replace filesystem existence check with real pixel buffer comparison (e.g. toHaveScreenshot).",
                        )
                    )

    def _audit_sm004_echo_assertions(
        self,
        test_name: str,
        block_code: str,
        block_lines: List[str],
        start_line: int,
        end_line: int,
    ) -> None:
        excluded_ts_scalars = {"true", "false", "0", "1", "''", '""', '``', "", "null", "undefined"}
        mock_val_pattern = re.compile(
            r'\.(?:mockReturnValue|mockResolvedValue)(?:Once)?\s*\(\s*(\{.*?\}|\[.*?\]|[\'"`].*?[\'"`]|\b\d+\b|true|false)\s*\)',
            re.DOTALL,
        )
        mock_vals = mock_val_pattern.findall(block_code)
        if not mock_vals:
            return
        candidate_echo_values: List[str] = []
        for mv in mock_vals:
            mv_stripped = mv.strip()
            cleaned_mv = mv_stripped.strip("'\"`")
            if cleaned_mv.lower() not in excluded_ts_scalars:
                candidate_echo_values.append(cleaned_mv)
                candidate_echo_values.append(mv_stripped)
            if (mv_stripped.startswith("{") and mv_stripped.endswith("}")) or (
                mv_stripped.startswith("[") and mv_stripped.endswith("]")
            ):
                prop_values = re.findall(r'[:=]\s*([\'"`]?[^,\}\)\s\n]+[\'"`]?)', mv_stripped)
                array_strings = re.findall(r'[\'"`]([^\'"`]+)[\'"`]', mv_stripped)
                for pv in prop_values + array_strings:
                    cleaned_pv = pv.strip().strip("'\"`")
                    if cleaned_pv and cleaned_pv.lower() not in excluded_ts_scalars:
                        candidate_echo_values.append(cleaned_pv)
                        candidate_echo_values.append(pv.strip())

        for offset, bline in enumerate(block_lines):
            cur_line = start_line + offset
            if "mockReturnValue" in bline or "mockResolvedValue" in bline:
                continue
            for cev in candidate_echo_values:
                if not cev or cev in {":", "{", "}"}:
                    continue
                if f".toBe({cev})" in bline or f".toEqual({cev})" in bline or f".toStrictEqual({cev})" in bline:
                    if not _is_rule_suppressed("SM004", cur_line, start_line, end_line, self.pragmas):
                        self.smells.append(
                            TestSmell(
                                file_path=self.file_path,
                                line_number=cur_line,
                                rule_id=SmellType.ECHO_ASSERTION.value,
                                severity=SmellSeverity.WARNING.value,
                                message=(
                                    f"Echo Assertion detected: Assertion in '{test_name}' strictly mirrors "
                                    f"hardcoded mock return value '{cev}'."
                                ),
                                context_snippet=_get_context_snippet(self.lines, cur_line),
                                test_name=test_name,
                                remediation="Verify downstream business transformation, state mutation, or edge cases rather than mirroring mock inputs.",
                            )
                        )
                        break

    def _audit_sm005_mock_density(
        self,
        test_name: str,
        block_code: str,
        mock_matchers: int,
        state_matchers: int,
        start_line: int,
        end_line: int,
    ) -> None:
        block_boundary_modules = [
            mod for mod in BOUNDARY_MODULES
            if (
                f"'{mod}'" in block_code
                or f'"{mod}"' in block_code
                or f"`{mod}`" in block_code
                or re.search(r'\b' + re.escape(mod) + r'\b', block_code)
            )
        ]
        if block_boundary_modules and mock_matchers >= 3:
            self.exemptions.append(
                BoundaryExemptionRecord(
                    file_path=self.file_path,
                    test_name=test_name,
                    reason=f"Waived mock density: wraps system boundary adapters ({', '.join(block_boundary_modules)})",
                    adapter_modules=block_boundary_modules,
                )
            )
        elif mock_matchers >= 3 and mock_matchers / max(1, mock_matchers + state_matchers) > 0.5:
            if not _is_rule_suppressed("SM005", start_line, start_line, end_line, self.pragmas):
                self.smells.append(
                    TestSmell(
                        file_path=self.file_path,
                        line_number=start_line,
                        rule_id=SmellType.MOCK_DENSITY_WARNING.value,
                        severity=SmellSeverity.WARNING.value,
                        message=(
                            f"High Mock Density detected: Test '{test_name}' relies heavily "
                            f"on mocks ({mock_matchers} mock matchers)."
                        ),
                        context_snippet=_get_context_snippet(self.lines, start_line),
                        test_name=test_name,
                        remediation="Reduce mock coupling by testing through public interfaces or stateful integration tests.",
                        metrics={"mock_operations": mock_matchers, "mock_density": mock_matchers / max(1, mock_matchers + state_matchers)},
                    )
                )

    def _audit_block(
        self,
        test_name: str,
        block_code: str,
        start_line: int,
        end_line: int,
        boundary_modules: List[str],
    ) -> None:
        code_no_comments = self._strip_js_comments_preserve_lines(block_code)
        block_lines = code_no_comments.splitlines()
        mock_matchers, state_matchers = self._audit_sm001_zero_state_tautology(
            test_name, code_no_comments, start_line, end_line,
        )
        self._audit_sm002_direct_component_calls(test_name, block_code, start_line, end_line)
        self._audit_sm003_fake_vrt(test_name, block_code, block_lines, start_line, end_line)
        self._audit_sm004_echo_assertions(test_name, block_code, block_lines, start_line, end_line)
        self._audit_sm005_mock_density(
            test_name, block_code, mock_matchers, state_matchers, start_line, end_line,
        )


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

    # 2. Audit each test file
    for tf in sorted(target_files):
        _audit_target_file_into_report(tf, report)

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
