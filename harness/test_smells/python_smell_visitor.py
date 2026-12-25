# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Python AST visitor for anti-synthetic test smell detection (SM001-SM005)."""

from __future__ import annotations

import ast
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from harness.test_smells.smell_models import (
    ADAPTER_DECORATORS, ADAPTER_PATTERNS, BOUNDARY_MODULES, BOUNDARY_PATH_KEYWORDS,
    BoundaryExemptionRecord, JS_BUILTIN_PASCAL_CASE, PYTHON_MOCK_ASSERT_ATTRS,
    PYTHON_STATE_ASSERT_ATTRS, SmellSeverity, SmellType, TestSmell, VRT_DIFF_INDICATORS,
    _extract_nested_leaf_values, _get_context_snippet, _is_excluded_echo_scalar,
    _is_literal_constant, _is_mock_call_inspection, _is_rule_suppressed,
    _is_trivial_call_assertion, _is_trivial_expression,
)


QT_FRAMEWORK_CLASSES: Set[str] = {
    "QApplication", "QCoreApplication", "QDialog", "QFrame", "QGraphicsScene",
    "QGraphicsView", "QGridLayout", "QGuiApplication", "QHBoxLayout", "QLabel",
    "QMainWindow", "QObject", "QPushButton", "QQmlApplicationEngine", "QQmlComponent",
    "QQmlContext", "QQmlEngine", "QQuickItem", "QQuickView", "QQuickWidget",
    "QSignalSpy", "QStackedWidget", "QTest", "QThread", "QTimer",
    "QVBoxLayout", "QWebEngineView", "QWidget",
}
_QT_SYMBOL_RE = re.compile(r"^Q[A-Z]")


def _is_qt_module(module_name: str) -> bool:
    base = (module_name or "").split(".", 1)[0]
    return base == "qtpy" or base.startswith(("PySide", "PyQt"))


def _emit_smell(
    visitor: "PythonTestSmellVisitor", rule_id: str, severity: str, line_number: int,
    test_name: str, message: str, remediation: str, metrics: Optional[Dict[str, Any]] = None,
    *, func_start: int = -1, func_end: int = -1,
) -> bool:
    """Append a TestSmell to visitor if not suppressed by pragmas; returns True when emitted."""
    f_start = func_start if func_start >= 0 else line_number
    f_end = func_end if func_end >= 0 else line_number
    if _is_rule_suppressed(rule_id, line_number, f_start, f_end, visitor.pragmas):
        return False
    visitor.smells.append(TestSmell(
        file_path=visitor.file_path, line_number=line_number, rule_id=rule_id,
        severity=severity, message=message, test_name=test_name,
        context_snippet=_get_context_snippet(visitor.lines, line_number),
        remediation=remediation, metrics=metrics or {},
    ))
    return True


def _collect_local_qt_context(
    visitor: "PythonTestSmellVisitor", node: Union[ast.FunctionDef, ast.AsyncFunctionDef]
) -> Tuple[Set[str], bool]:
    """Collect Qt framework symbols imported locally within a test function."""
    local_qt_symbols: Set[str] = set(visitor.qt_framework_symbols)
    local_qt_wildcard = visitor._has_qt_wildcard_import
    for imp_node in ast.walk(node):
        if isinstance(imp_node, ast.ImportFrom) and imp_node.module and _is_qt_module(imp_node.module):
            for alias in imp_node.names:
                if alias.name == "*":
                    local_qt_wildcard = True
                else:
                    local_qt_symbols.add(alias.asname or alias.name)
    return local_qt_symbols, local_qt_wildcard


def _seed_local_constants(
    visitor: "PythonTestSmellVisitor", node: Union[ast.FunctionDef, ast.AsyncFunctionDef]
) -> None:
    """Populate top-level constant assignments for constant propagation within a test."""
    visitor._current_local_constants = {}
    for stmt in getattr(node, "body", []):
        if isinstance(stmt, ast.Assign):
            c_val = visitor._extract_constant_value(stmt.value)
            if c_val is not None:
                for tgt in stmt.targets:
                    if isinstance(tgt, ast.Name):
                        visitor._current_local_constants[tgt.id] = c_val


_IMAGE_VAR_TOKENS = ("img", "image", "pil", "shot", "screenshot", "snapshot", "frame", "bitmap", "bmp", "png", "jpg", "webp")
_PIL_IMAGE_METHODS = frozenset({"open", "new", "frombytes", "fromarray", "convert", "resize", "crop", "copy", "transpose", "rotate"})


def _is_pil_image_call(expr: ast.AST, local_image_vars: Set[str]) -> bool:
    """Returns True when `expr` constructs or transforms a PIL/Image object."""
    if not isinstance(expr, ast.Call):
        return False
    fn = expr.func
    if not isinstance(fn, ast.Attribute) or fn.attr not in _PIL_IMAGE_METHODS:
        return False
    val = fn.value
    if isinstance(val, ast.Name):
        return (
            val.id in {"Image", "PIL"}
            or val.id in local_image_vars
            or any(tok in val.id.lower() for tok in _IMAGE_VAR_TOKENS)
        )
    if isinstance(val, ast.Attribute):
        # Match PIL.Image.open(...) and chained attribute Image helpers
        if val.attr == "Image" and isinstance(val.value, ast.Name) and val.value.id == "PIL":
            return True
    if isinstance(val, ast.Call):
        return _is_pil_image_call(val, local_image_vars)
    return False


def _add_target_names(target: Optional[ast.AST], out: Set[str]) -> None:
    if isinstance(target, ast.Name):
        out.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            _add_target_names(elt, out)


def _collect_local_image_vars(node: Union[ast.FunctionDef, ast.AsyncFunctionDef]) -> Set[str]:
    """Pre-collects PIL image variable aliases from assignments and `with Image.open(...) as alias:`."""
    image_vars: Set[str] = set()
    # Two bounded passes handle chained `with Image.open(...) as a: b = a.convert(...)` regardless of BFS order.
    for _ in range(2):
        before = len(image_vars)
        for subnode in ast.walk(node):
            if isinstance(subnode, ast.Assign) and _is_pil_image_call(subnode.value, image_vars):
                for tgt in subnode.targets:
                    _add_target_names(tgt, image_vars)
            elif isinstance(subnode, ast.AnnAssign) and subnode.value is not None and _is_pil_image_call(subnode.value, image_vars):
                _add_target_names(subnode.target, image_vars)
            elif isinstance(subnode, (ast.With, ast.AsyncWith)):
                for item in subnode.items:
                    if item.optional_vars is not None and _is_pil_image_call(item.context_expr, image_vars):
                        _add_target_names(item.optional_vars, image_vars)
        if len(image_vars) == before:
            break
    return image_vars


def _is_image_size_attr(node: ast.Attribute, local_image_vars: Set[str]) -> bool:
    """Returns True when `.size` is accessed on a PIL/image expression rather than df/panel/queue."""
    if node.attr != "size":
        return False
    val = node.value
    if isinstance(val, ast.Name):
        low = val.id.lower()
        return val.id in local_image_vars or any(tok in low for tok in _IMAGE_VAR_TOKENS)
    return _is_pil_image_call(val, local_image_vars)


def _scan_assign_node(
    visitor: "PythonTestSmellVisitor", subnode: ast.Assign, state: Dict[str, Any]
) -> None:
    """Update mock/constant/path tracking from an assignment node."""
    local_vars = state["local_var_assignments"]
    extracted_str = visitor._extract_path_target(subnode.value, local_vars)
    if extracted_str:
        for target in subnode.targets:
            if isinstance(target, ast.Name):
                local_vars[target.id] = extracted_str
    if _is_pil_image_call(subnode.value, state.setdefault("local_image_vars", set())):
        for target in subnode.targets:
            _add_target_names(target, state["local_image_vars"])

    extracted_val = visitor._extract_constant_value(subnode.value)
    if extracted_val is not None:
        for target in subnode.targets:
            if isinstance(target, ast.Name):
                visitor._current_local_constants[target.id] = extracted_val

    if isinstance(subnode.value, ast.ListComp) and isinstance(subnode.value.elt, ast.Call):
        elt_func = ""
        if isinstance(subnode.value.elt.func, ast.Name):
            elt_func = subnode.value.elt.func.id
        elif isinstance(subnode.value.elt.func, ast.Attribute):
            elt_func = subnode.value.elt.func.attr
        if elt_func in {"Mock", "MagicMock", "AsyncMock"}:
            num_mocks = 1
            for target in subnode.targets:
                if isinstance(target, (ast.Tuple, ast.List)):
                    num_mocks = max(num_mocks, len(target.elts))
            state["mock_operations"] += num_mocks
            state["total_operations"] += num_mocks

    for target in subnode.targets:
        if isinstance(target, ast.Attribute) and target.attr == "return_value":
            state["mock_operations"] += 1
            val = visitor._extract_constant_value(subnode.value)
            if val is not None:
                state["mock_return_values"].append((val, subnode.lineno))


def _check_direct_component_call(
    visitor: "PythonTestSmellVisitor", subnode: ast.Call, func_name: str,
    func_start: int, func_end: int, local_qt_symbols: Set[str], local_qt_wildcard: bool,
) -> None:
    """Flag SM002 when a PascalCase component is invoked directly without DOM mounting."""
    if not isinstance(subnode.func, ast.Name):
        return
    callee = subnode.func.id
    is_qt_symbol = (
        callee in QT_FRAMEWORK_CLASSES or callee in local_qt_symbols
        or (local_qt_wildcard and bool(_QT_SYMBOL_RE.match(callee)))
    )
    if (
        callee and callee[0].isupper() and callee not in JS_BUILTIN_PASCAL_CASE
        and not is_qt_symbol and not callee.endswith("Error")
        and (
            callee.endswith("Component")
            or any(kw.arg in {"props", "children"} for kw in subnode.keywords)
            or ("component" in func_name.lower())
            or "Component(" in visitor.lines[subnode.lineno - 1]
        )
    ):
        _emit_smell(
            visitor, SmellType.DIRECT_COMPONENT_CALL.value, SmellSeverity.HARD_REJECTION.value,
            subnode.lineno, func_name,
            f"Direct Component call '{callee}(...)' in test without DOM mounting.",
            "Use DOM mounting utilities (render, mount) rather than direct component invocation.",
            func_start=func_start, func_end=func_end,
        )


def _scan_call_node(
    visitor: "PythonTestSmellVisitor", subnode: ast.Call, state: Dict[str, Any],
    func_name: str, func_start: int, func_end: int, local_qt_symbols: Set[str], local_qt_wildcard: bool,
) -> None:
    """Inspect a Call node for SM002, mock ops/assertions, VRT diffs, and state assertions."""
    state["total_operations"] += 1
    func_id = ""
    full_call_name = ""
    if isinstance(subnode.func, ast.Name):
        func_id = subnode.func.id
        full_call_name = func_id
    elif isinstance(subnode.func, ast.Attribute):
        func_id = subnode.func.attr
        val_id = subnode.func.value.id if isinstance(subnode.func.value, ast.Name) else ""
        full_call_name = f"{val_id}.{func_id}" if val_id else func_id

    if func_id in {"Mock", "MagicMock", "AsyncMock", "create_autospec", "patch"}:
        state["mock_operations"] += 1

    _check_direct_component_call(visitor, subnode, func_name, func_start, func_end, local_qt_symbols, local_qt_wildcard)

    for kw in subnode.keywords:
        if kw.arg == "return_value":
            state["mock_operations"] += 1
            val = visitor._extract_constant_value(kw.value)
            if val is not None:
                state["mock_return_values"].append((val, subnode.lineno))

    if func_id in VRT_DIFF_INDICATORS or full_call_name in VRT_DIFF_INDICATORS or any(
        full_call_name.endswith(f".{ind}") for ind in VRT_DIFF_INDICATORS
    ):
        state["has_vrt_diff_call"] = True

    if not isinstance(subnode.func, ast.Attribute):
        return
    attr_name = subnode.func.attr
    if attr_name in PYTHON_MOCK_ASSERT_ATTRS:
        state["mock_assertions"] += 1
        state["mock_operations"] += 1
        state["last_mock_line"] = subnode.lineno
    elif attr_name in PYTHON_STATE_ASSERT_ATTRS:
        if any(visitor._is_mock_call_inspection(arg) for arg in subnode.args):
            state["mock_assertions"] += 1
            state["mock_operations"] += 1
            state["last_mock_line"] = subnode.lineno
        elif visitor._is_trivial_call_assertion(attr_name, subnode.args):
            try:
                call_str = ast.unparse(subnode)
            except Exception:
                call_str = f"self.{attr_name}(...)"
            state["constant_tautologies"].append((subnode.lineno, call_str))
        else:
            state["state_assertions"] += 1
            for arg in subnode.args:
                target_file = visitor._inspect_for_vrt_fake_check(arg, state["local_var_assignments"])
                if target_file:
                    state["screenshot_existence_checks"].append((subnode.lineno, target_file))
        if attr_name in {"assertEqual", "assertDictEqual"}:
            state["candidate_echo_calls"].append((subnode.args, subnode.lineno))


def _scan_assert_node(
    visitor: "PythonTestSmellVisitor", subnode: ast.Assert, state: Dict[str, Any]
) -> None:
    """Inspect an Assert node for mock inspections, tautologies, VRT checks, and echo compares."""
    state["total_operations"] += 1
    if visitor._is_mock_call_inspection(subnode.test):
        state["mock_assertions"] += 1
        state["mock_operations"] += 1
        state["last_mock_line"] = subnode.lineno
    elif visitor._is_trivial_expression(subnode.test):
        try:
            expr_str = ast.unparse(subnode.test)
        except Exception:
            expr_str = "trivial assertion"
        state["constant_tautologies"].append((subnode.lineno, f"assert {expr_str}"))
    else:
        state["state_assertions"] += 1
        target_file = visitor._inspect_for_vrt_fake_check(subnode.test, state["local_var_assignments"])
        if target_file:
            state["screenshot_existence_checks"].append((subnode.lineno, target_file))
        if isinstance(subnode.test, ast.Compare):
            state["candidate_echo_compares"].append((subnode.test, subnode.lineno))


def _evaluate_post_walk_smells(
    visitor: "PythonTestSmellVisitor", state: Dict[str, Any], func_name: str,
    func_start: int, func_end: int, is_boundary_adapter: bool, func_boundary_modules: List[str],
) -> None:
    """Evaluate SM001, SM003, and SM005 from collected test-function audit state."""
    mock_assertions = state["mock_assertions"]
    state_assertions = state["state_assertions"]
    sm001_flagged = False

    if mock_assertions >= 1 and state_assertions == 0 and not is_boundary_adapter:
        sm001_flagged = _emit_smell(
            visitor, SmellType.ZERO_STATE_TAUTOLOGY.value, SmellSeverity.HARD_REJECTION.value,
            state["last_mock_line"], func_name,
            f"Zero-State Tautology (Mock-only tautology) detected (It == 1.0): Test '{func_name}' asserts {mock_assertions} mock call(s) with 0 state/data assertions.",
            "Add assertions verifying returned values, mutated properties, or persistent data records.",
            {"mock_assertions": mock_assertions, "state_assertions": state_assertions, "it": 1.0},
            func_start=func_start, func_end=func_end,
        )

    if state["constant_tautologies"] and not sm001_flagged:
        first_line, expr_str = state["constant_tautologies"][0]
        _emit_smell(
            visitor, SmellType.ZERO_STATE_TAUTOLOGY.value, SmellSeverity.HARD_REJECTION.value,
            first_line, func_name,
            f"Zero-State Tautology (zero-state-tautology): constant or identical assertion '{expr_str}' detected in test '{func_name}'.",
            "Replace constant tautological assertion with genuine assertions verifying returned values or state transitions.",
            {"mock_assertions": mock_assertions, "state_assertions": state_assertions, "tautology": expr_str},
            func_start=func_start, func_end=func_end,
        )

    if state["screenshot_existence_checks"] and not state["has_vrt_diff_call"]:
        for check_line, target_file in state["screenshot_existence_checks"]:
            _emit_smell(
                visitor, SmellType.FAKE_VRT.value, SmellSeverity.HARD_REJECTION.value,
                check_line, func_name,
                f"Fake Visual Regression Test detected: Test '{func_name}' asserts filesystem existence of screenshot '{target_file}' without pixel/image comparison.",
                "Replace filesystem existence check with real pixel buffer comparison (e.g. toHaveScreenshot, pixelmatch, or image diffing).",
                {"target_file": target_file}, func_start=func_start, func_end=func_end,
            )

    mock_operations = state["mock_operations"]
    mock_density = mock_operations / max(1, state["total_operations"])
    if mock_operations >= 3 and mock_density > 0.5:
        if is_boundary_adapter:
            adapter_desc = ", ".join(func_boundary_modules) if func_boundary_modules else "system boundary"
            visitor.exemptions.append(BoundaryExemptionRecord(
                file_path=visitor.file_path, test_name=func_name,
                reason=f"Waived mock density (Dm={mock_density:.2f}): wraps system boundary adapters ({adapter_desc})",
                adapter_modules=func_boundary_modules,
            ))
        else:
            _emit_smell(
                visitor, SmellType.MOCK_DENSITY_WARNING.value, SmellSeverity.WARNING.value,
                func_start, func_name,
                f"High Mock Density detected (Dm={mock_density:.2f}): Test '{func_name}' relies heavily on mocks ({mock_operations} mock operations).",
                "Reduce mock coupling by testing through public interfaces or stateful integration tests.",
                {"mock_operations": mock_operations, "mock_density": mock_density},
                func_start=func_start, func_end=func_end,
            )


class PythonTestSmellVisitor(ast.NodeVisitor):
    """AST Visitor auditing Python test functions for synthetic test smells."""

    def __init__(self, file_path: str, lines: List[str], pragmas: Dict[int, Set[str]]):
        self.file_path = file_path
        self.lines = lines
        self.pragmas = pragmas
        self.smells: List[TestSmell] = []
        self.exemptions: List[BoundaryExemptionRecord] = []
        self.scanned_tests = 0
        # Maps local symbol name -> qualified module name (e.g. "sp" -> "subprocess", "run" -> "subprocess.run")
        self.boundary_symbols: Dict[str, str] = {}
        self.class_boundary_modules: List[str] = []
        self.qt_framework_symbols: Set[str] = set()
        self._has_qt_wildcard_import: bool = False

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            base_mod = alias.name.split(".")[0]
            if base_mod in BOUNDARY_MODULES or alias.name in BOUNDARY_MODULES:
                local_name = alias.asname or alias.name
                self.boundary_symbols[local_name] = alias.name
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module:
            base_mod = node.module.split(".")[0]
            if base_mod in BOUNDARY_MODULES or node.module in BOUNDARY_MODULES:
                for alias in node.names:
                    local_name = alias.asname or alias.name
                    self.boundary_symbols[local_name] = f"{node.module}.{alias.name}"
                self.boundary_symbols[node.module] = node.module
                self.boundary_symbols[base_mod] = base_mod
            if _is_qt_module(node.module):
                for alias in node.names:
                    if alias.name == "*":
                        self._has_qt_wildcard_import = True
                    else:
                        self.qt_framework_symbols.add(alias.asname or alias.name)
        self.generic_visit(node)

    def _collect_patch_boundary_mods(self, call: ast.Call, out: List[str], check_object: bool = True) -> None:
        """Append boundary patch targets referenced via patch(...) or patch.object(...)."""
        for arg in call.args:
            val = self._extract_constant_value(arg)
            if isinstance(val, str):
                for mod in BOUNDARY_MODULES:
                    if val == mod or val.startswith(f"{mod}."):
                        patch_desc = f"patch:{mod}"
                        if patch_desc not in out:
                            out.append(patch_desc)
        if check_object and isinstance(call.func, ast.Attribute) and call.func.attr == "object" and call.args:
            first_arg = call.args[0]
            if isinstance(first_arg, ast.Name) and first_arg.id in self.boundary_symbols:
                patch_desc = f"patch.object:{self.boundary_symbols[first_arg.id]}"
                if patch_desc not in out:
                    out.append(patch_desc)

    def _collect_decorator_boundaries(self, decorators: List[ast.expr], out: List[str], check_object: bool) -> None:
        """Inspect @adapter_boundary / @patch(...) decorators for boundary exemptions."""
        for decorator in decorators:
            if isinstance(decorator, ast.Name) and decorator.id in ADAPTER_DECORATORS:
                out.append(f"dec:{decorator.id}")
            elif isinstance(decorator, ast.Call):
                if isinstance(decorator.func, ast.Name) and decorator.func.id in ADAPTER_DECORATORS:
                    out.append(f"dec:{decorator.func.id}")
                self._collect_patch_boundary_mods(decorator, out, check_object=check_object)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        """Inspects class-level patch decorators and class name for boundary adapters."""
        prev_class_boundary = list(self.class_boundary_modules)
        if ADAPTER_PATTERNS.search(node.name) or any(kw in node.name.lower() for kw in BOUNDARY_PATH_KEYWORDS):
            self.class_boundary_modules.append(f"class:{node.name}")
        self._collect_decorator_boundaries(node.decorator_list, self.class_boundary_modules, check_object=False)
        self.generic_visit(node)
        self.class_boundary_modules = prev_class_boundary

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._audit_test_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._audit_test_function(node)

    def _is_test_function(self, node: Union[ast.FunctionDef, ast.AsyncFunctionDef]) -> bool:
        return node.name.startswith("test_") or node.name.endswith("_test")

    def _extract_constant_value(self, node: ast.AST) -> Optional[Any]:
        """Safely extracts a literal constant value from an AST node."""
        if isinstance(node, ast.Name):
            if hasattr(self, "_current_local_constants") and node.id in self._current_local_constants:
                return self._current_local_constants[node.id]
            return None
        if isinstance(node, ast.Constant):
            return node.value
        elif isinstance(node, ast.Dict):
            res = {}
            for k, v in zip(node.keys, node.values):
                if k and isinstance(k, ast.Constant):
                    res[str(k.value)] = self._extract_constant_value(v)
            return res
        elif isinstance(node, (ast.List, ast.Tuple)):
            return [self._extract_constant_value(elt) for elt in node.elts]
        return None

    def _is_mock_call_inspection(self, node: ast.AST) -> bool:
        return _is_mock_call_inspection(node)

    def _is_literal_constant(self, node: ast.AST) -> bool:
        return _is_literal_constant(node)

    def _is_trivial_expression(self, node: ast.AST) -> bool:
        return _is_trivial_expression(node)

    def _is_trivial_call_assertion(self, attr_name: str, args: List[ast.AST]) -> bool:
        return _is_trivial_call_assertion(attr_name, args)

    def _collect_func_boundaries(self, node: Union[ast.FunctionDef, ast.AsyncFunctionDef]) -> List[str]:
        """Determine boundary adapter modules referenced by decorators, context managers, and imports."""
        func_boundary_modules: List[str] = list(self.class_boundary_modules)
        stem = Path(self.file_path).stem
        stem_tokens = {tok for tok in stem.lower().replace("-", "_").split("_") if tok}
        if ADAPTER_PATTERNS.search(stem) or bool(stem_tokens & BOUNDARY_PATH_KEYWORDS):
            func_boundary_modules.append(f"file:{stem}")

        self._collect_decorator_boundaries(node.decorator_list, func_boundary_modules, check_object=True)

        for subnode in ast.walk(node):
            if subnode is node:
                continue
            if isinstance(subnode, ast.With):
                for item in subnode.items:
                    if isinstance(item.context_expr, ast.Call):
                        self._collect_patch_boundary_mods(item.context_expr, func_boundary_modules, check_object=True)
            elif isinstance(subnode, ast.Name) and subnode.id in self.boundary_symbols:
                mod_name = self.boundary_symbols[subnode.id]
                if mod_name not in func_boundary_modules:
                    func_boundary_modules.append(mod_name)
            elif isinstance(subnode, ast.Import):
                for alias in subnode.names:
                    base_mod = alias.name.split(".")[0]
                    if (base_mod in BOUNDARY_MODULES or alias.name in BOUNDARY_MODULES) and alias.name not in func_boundary_modules:
                        func_boundary_modules.append(alias.name)
            elif isinstance(subnode, ast.ImportFrom) and subnode.module:
                base_mod = subnode.module.split(".")[0]
                if (base_mod in BOUNDARY_MODULES or subnode.module in BOUNDARY_MODULES) and subnode.module not in func_boundary_modules:
                    func_boundary_modules.append(subnode.module)
        return func_boundary_modules

    def _audit_test_function(self, node: Union[ast.FunctionDef, ast.AsyncFunctionDef]) -> None:
        """Audit a single Python test function for SM001-SM005 smells."""
        if not self._is_test_function(node):
            self.generic_visit(node)
            return

        self.scanned_tests += 1
        func_name = node.name
        func_start = node.lineno
        func_end = getattr(node, "end_lineno", node.lineno)
        func_boundary_modules = self._collect_func_boundaries(node)
        is_boundary_adapter = len(func_boundary_modules) > 0

        _seed_local_constants(self, node)
        local_qt_symbols, local_qt_wildcard = _collect_local_qt_context(self, node)
        local_image_vars = _collect_local_image_vars(node)
        state: Dict[str, Any] = {
            "mock_assertions": 0,
            "state_assertions": 0,
            "mock_operations": 0,
            "total_operations": 0,
            "last_mock_line": func_start,
            "mock_return_values": [],
            "candidate_echo_calls": [],
            "candidate_echo_compares": [],
            "screenshot_existence_checks": [],
            "has_vrt_diff_call": False,
            "local_var_assignments": {},
            "local_image_vars": local_image_vars,
            "constant_tautologies": [],
        }

        for subnode in ast.walk(node):
            if subnode is node:
                continue
            if isinstance(subnode, ast.Assign):
                _scan_assign_node(self, subnode, state)
            elif isinstance(subnode, ast.Call):
                _scan_call_node(self, subnode, state, func_name, func_start, func_end, local_qt_symbols, local_qt_wildcard)
            elif isinstance(subnode, ast.Attribute) and _is_image_size_attr(subnode, state.get("local_image_vars", set())):
                state["has_vrt_diff_call"] = True
            elif isinstance(subnode, ast.Assert):
                _scan_assert_node(self, subnode, state)
            elif isinstance(subnode, ast.With):
                for item in subnode.items:
                    if isinstance(item.context_expr, ast.Call):
                        cf = item.context_expr.func
                        cn = cf.id if isinstance(cf, ast.Name) else (cf.attr if isinstance(cf, ast.Attribute) else "")
                        if cn in {"assertRaises", "raises"}:
                            state["state_assertions"] += 1

        for echo_args, echo_line in state["candidate_echo_calls"]:
            self._check_echo_in_args(echo_args, state["mock_return_values"], echo_line, func_name, func_start, func_end)
        for echo_comp, echo_line in state["candidate_echo_compares"]:
            self._check_echo_in_compare(echo_comp, state["mock_return_values"], echo_line, func_name, func_start, func_end)

        _evaluate_post_walk_smells(self, state, func_name, func_start, func_end, is_boundary_adapter, func_boundary_modules)

    def _extract_path_target(
        self,
        node: ast.AST,
        local_vars: Optional[Dict[str, str]] = None,
    ) -> str:
        """Recursively extracts a path string, handling literals, names, Path() calls, divisions (/), and chained methods."""
        if local_vars is None:
            local_vars = {}
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name):
            return local_vars.get(node.id, node.id)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            left_str = self._extract_path_target(node.left, local_vars)
            right_str = self._extract_path_target(node.right, local_vars)
            return f"{left_str}/{right_str}" if (left_str and right_str) else (right_str or left_str)
        if isinstance(node, ast.Call):
            func_id = node.func.id if isinstance(node.func, ast.Name) else (node.func.attr if isinstance(node.func, ast.Attribute) else "")
            if func_id == "Path":
                return self._extract_path_target(node.args[0], local_vars) if node.args else ""
            if isinstance(node.func, ast.Attribute) and func_id in {"resolve", "absolute", "expanduser", "as_posix"}:
                return self._extract_path_target(node.func.value, local_vars)
        return ""

    def _is_image_or_screenshot_path(self, target_str: str) -> bool:
        if not target_str:
            return False
        target_lower = target_str.lower()
        non_image_exts = {".md", ".txt", ".json", ".py", ".ts", ".js", ".log", ".html", ".csv", ".xml", ".yaml", ".yml"}
        if any(target_lower.endswith(ext) for ext in non_image_exts):
            return False
        is_image_ext = any(target_lower.endswith(ext) for ext in {".png", ".jpg", ".jpeg", ".webp", ".bmp"})
        return is_image_ext or any(kw in target_lower for kw in {"screenshot", "snapshot"})

    def _inspect_for_vrt_fake_check(
        self,
        node: ast.AST,
        local_vars: Optional[Dict[str, str]] = None,
    ) -> Optional[str]:
        """Inspect AST node for Fake VRT assertions (exists/isfile/is_file/st_size/getsize)."""
        if local_vars is None:
            local_vars = {}

        if isinstance(node, ast.Compare):
            for cand in [node.left] + node.comparators:
                res = self._inspect_for_vrt_fake_check(cand, local_vars)
                if res:
                    return res

        if isinstance(node, ast.Attribute) and node.attr in {"st_size", "st_blocks"} and isinstance(node.value, ast.Call):
            call_func = node.value.func
            call_name = call_func.attr if isinstance(call_func, ast.Attribute) else (call_func.id if isinstance(call_func, ast.Name) else "")
            if call_name == "stat":
                if node.value.args:
                    path_target = self._extract_path_target(node.value.args[0], local_vars)
                    if self._is_image_or_screenshot_path(path_target):
                        return path_target or "screenshot"
                elif isinstance(call_func, ast.Attribute):
                    path_target = self._extract_path_target(call_func.value, local_vars)
                    if self._is_image_or_screenshot_path(path_target):
                        return path_target or "screenshot"

        if isinstance(node, ast.Call):
            call_func = node.func
            call_name = call_func.attr if isinstance(call_func, ast.Attribute) else (call_func.id if isinstance(call_func, ast.Name) else "")
            if call_name in {"exists", "isfile", "is_file"}:
                target_str = self._extract_path_target(node.args[0], local_vars) if node.args else (
                    self._extract_path_target(call_func.value, local_vars) if isinstance(call_func, ast.Attribute) else ""
                )
                if self._is_image_or_screenshot_path(target_str):
                    return target_str or "screenshot"
            elif call_name == "getsize" and node.args:
                target_str = self._extract_path_target(node.args[0], local_vars)
                if self._is_image_or_screenshot_path(target_str):
                    return target_str or "screenshot"

        return None

    def _match_echo_values(
        self, values: List[Any], mock_returns: List[Tuple[Any, int]], line_number: int,
        func_name: str, func_start: int, func_end: int,
    ) -> None:
        """Record SM004 if any extracted assertion value mirrors a mock return value."""
        for mock_val, _ in mock_returns:
            if not _is_excluded_echo_scalar(mock_val) and any(v is not None and v == mock_val for v in values):
                self._record_echo(line_number, func_name, mock_val, func_start, func_end)
                return
            if isinstance(mock_val, (dict, list, tuple)):
                for leaf_val, leaf_path in _extract_nested_leaf_values(mock_val):
                    if any(v is not None and v == leaf_val for v in values):
                        self._record_echo(line_number, func_name, {leaf_path: leaf_val}, func_start, func_end)
                        return

    def _check_echo_in_args(
        self, args: List[ast.AST], mock_returns: List[Tuple[Any, int]], line_number: int,
        func_name: str, func_start: int = -1, func_end: int = -1,
    ) -> None:
        """Checks if arguments to assertEqual match a mock return value (SM004)."""
        if len(args) < 2 or not mock_returns:
            return
        vals = [self._extract_constant_value(args[0]), self._extract_constant_value(args[1])]
        self._match_echo_values(vals, mock_returns, line_number, func_name, func_start, func_end)

    def _check_echo_in_compare(
        self, compare: ast.Compare, mock_returns: List[Tuple[Any, int]], line_number: int,
        func_name: str, func_start: int = -1, func_end: int = -1,
    ) -> None:
        """Checks if a comparison assert matches a mock return value (SM004)."""
        if not mock_returns:
            return
        vals = [self._extract_constant_value(compare.left)] + [
            self._extract_constant_value(c) for c in compare.comparators
        ]
        self._match_echo_values(vals, mock_returns, line_number, func_name, func_start, func_end)

    def _record_echo(
        self, line_number: int, func_name: str, echoed_val: Any, func_start: int = -1, func_end: int = -1,
    ) -> None:
        val_repr = str(echoed_val)
        if len(val_repr) > 40:
            val_repr = val_repr[:37] + "..."
        _emit_smell(
            self,
            SmellType.ECHO_ASSERTION.value,
            SmellSeverity.WARNING.value,
            line_number,
            func_name,
            f"Echo Assertion detected: Assertion in '{func_name}' strictly mirrors hardcoded mock return value '{val_repr}'.",
            "Verify downstream business transformation, state mutation, or edge cases rather than mirroring mock inputs.",
            {"echoed_value": val_repr},
            func_start=func_start,
            func_end=func_end,
        )
