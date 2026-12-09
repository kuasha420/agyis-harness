# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Architectural Fitness Function (AFF) & Macro Governance Engine (ADR-014 / Phase 1).

Enforces structural fitness invariants, cleanroom boundaries, and anti-rot metrics:
- Import boundary auditing (Bifurcation Invariant, Layer Direction, Cleanroom Membrane)
- Circular dependency cycle detection (DFS on AST import graphs)
- Structural smell auditing (Foreign language monoliths, God components, Unbounded caches)
- Hermetic, zero-dependency (<0.25s latency benchmark) CPython stdlib runtime
"""

from __future__ import annotations

import ast
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from harness.utils.state import atomic_write_json, get_state_dir

from .aff_extract import (
    _JS_TEST_EXTS,
    _JS_TEST_SUFFIXES,
    _TEST_IGNORED_DIRS,
    _extract_js_cache_smells,
    _extract_uncached_parallel,
    _is_exempt_file,
    _rehydrate_test_facts,
    _rel_posix_for_cache,
)
from .aff_models import (
    ArchitecturalFitnessReport,
    BoundaryDefect,
    BoundaryRule,
    CycleDefect,
    DEFAULT_BOUNDARY_RULES,
    IGNORED_DIRS,
    MAX_MODULE_LINES,
    MAX_TOP_LEVEL_DEFS,
    SmellDefect,
    aff_exempt,
)

__all__ = [
    "ArchitecturalFitnessReport", "BoundaryDefect", "BoundaryRule", "CycleDefect",
    "DEFAULT_BOUNDARY_RULES", "IGNORED_DIRS", "MAX_AFF_DISK_CACHE", "MAX_JS_ASSETS",
    "MAX_MODULE_LINES", "MAX_SCANNED_FILES", "MAX_TOP_LEVEL_DEFS",
    "SmellDefect", "aff_exempt", "audit_architectural_fitness", "audit_dependency_cycles",
    "audit_import_boundaries", "audit_structural_smells", "audit_test_fitness", "filter_gitignored_paths",
]

MAX_AFF_DISK_CACHE = 1024
MAX_SCANNED_FILES = 10_000
MAX_JS_ASSETS = 2_000
_AFF_CACHE_VERSION = 1
_EXTRA_IGNORED_DIRS = {"public", "dist-scripts", "out", ".out", "coverage"}


def _find_git_root(resolved_base: Path) -> Optional[Path]:
    """Return nearest ancestor directory containing .git, else None."""
    from harness.utils.git import find_git_root

    return find_git_root(resolved_base)


def filter_gitignored_paths(base_dir: Path, paths: List[Path]) -> List[Path]:
    """Filter out gitignored paths using one batched `git check-ignore --stdin -z` call."""
    if not paths:
        return paths
    resolved_base = base_dir.resolve()
    git_root = _find_git_root(resolved_base)
    if git_root is None:
        return paths

    rel_by_path: Dict[Path, str] = {}
    rel_inputs: List[str] = []
    seen_rels: Set[str] = set()
    for p in paths:
        try:
            rel = (resolved_base / p.relative_to(base_dir)).relative_to(git_root).as_posix()
        except (ValueError, OSError):
            try:
                rel = p.resolve().relative_to(git_root).as_posix()
            except (ValueError, OSError):
                continue
        rel_by_path[p] = rel
        if rel not in seen_rels:
            seen_rels.add(rel)
            rel_inputs.append(rel)

    if not rel_inputs:
        return paths

    try:
        proc = subprocess.run(
            ["git", "-C", str(git_root), "check-ignore", "--stdin", "-z"],
            input="\0".join(rel_inputs) + "\0",
            capture_output=True,
            text=True,
            errors="replace",
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return paths

    if proc.returncode not in (0, 1):
        return paths

    ignored = {item for item in proc.stdout.split("\0") if item}
    if not ignored:
        return paths
    return [p for p in paths if rel_by_path.get(p) not in ignored]


def _discover_workspace_files(base_dir: Path) -> Tuple[List[Path], List[Path]]:
    """Single os.walk discovering bounded .py and .js files while skipping ignored dirs and gitignored files."""
    effective_ignored = IGNORED_DIRS | _EXTRA_IGNORED_DIRS
    py_files: List[Path] = []
    js_files: List[Path] = []
    for root, dirs, files in os.walk(base_dir):
        dirs[:] = [d for d in dirs if d not in effective_ignored and not d.startswith(".")]
        root_path = Path(root)
        for f in files:
            if f.endswith(".py"):
                py_files.append(root_path / f)
            elif f.endswith(".js") and not f.endswith(".min.js"):
                js_files.append(root_path / f)
    all_discovered = py_files + js_files
    if all_discovered:
        kept = set(filter_gitignored_paths(base_dir, all_discovered))
        py_files = [p for p in py_files if p in kept]
        js_files = [p for p in js_files if p in kept]
    py_files.sort()
    js_files.sort()
    return py_files[:MAX_SCANNED_FILES], js_files[:MAX_JS_ASSETS]


def _match_source_pattern(rel_posix: str, pattern: str) -> bool:
    """Evaluates whether relative file path matches a rule's source pattern."""
    pat = pattern.strip().replace("\\", "/")
    if pat.endswith("/**"):
        prefix = pat[:-3]
        return rel_posix == prefix or rel_posix.startswith(prefix + "/")
    if pat.endswith("/*"):
        prefix = pat[:-2]
        return rel_posix.startswith(prefix + "/") and "/" not in rel_posix[len(prefix) + 1 :]
    if fnmatch.fnmatch(rel_posix, pat):
        return True
    return rel_posix.startswith(pat) if pat.endswith("/") else (rel_posix == pat or rel_posix.startswith(pat + "/"))


def _normalize_target(target: str) -> str:
    """Normalizes forbidden target specifier to dot-delimited module name."""
    return target.strip().replace("\\", "/").strip("/").lstrip(". ").replace("/", ".")


def _matches_forbidden_target(imported: str, forbidden_target: str) -> bool:
    """Evaluates whether an imported module matches or resides within a forbidden target."""
    norm = _normalize_target(forbidden_target)
    return bool(norm) and (imported == norm or imported.startswith(f"{norm}."))


def _collect_pkg_facts(
    py_files: List[Path],
    parsed_cache: Optional[Dict[Path, Any]] = None,
    workspace_root: Optional[Path] = None,
) -> Dict[Path, Dict[str, Any]]:
    """Collects per-file structural facts using in-memory cache + bounded blake2b disk cache."""
    facts_by_file: Dict[Path, Dict[str, Any]] = {}
    if not py_files:
        return facts_by_file

    base_root = workspace_root.resolve() if workspace_root is not None else _find_git_root(py_files[0].resolve().parent)
    if base_root is None and len(py_files) > 1:  # agyis: no-mutant
        try:
            base_root = Path(os.path.commonpath([str(p.resolve().parent) for p in py_files]))
        except ValueError:
            base_root = None

    cache_file = get_state_dir() / f"aff_facts_v{_AFF_CACHE_VERSION}.json"
    disk_cache: Dict[str, Dict[str, Any]] = {}
    if len(py_files) >= 16:
        try:
            if cache_file.is_file():
                loaded = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    if len(loaded) > MAX_AFF_DISK_CACHE:
                        keep = list(loaded.keys())[-MAX_AFF_DISK_CACHE:]
                        disk_cache = {k: loaded[k] for k in keep}
                    else:
                        disk_cache = loaded
        except (OSError, json.JSONDecodeError, ValueError):
            disk_cache = {}

    misses: List[Path] = []
    rel_by_path: Dict[Path, str] = {}
    for p in py_files:
        rel_by_path[p] = _rel_posix_for_cache(p.resolve(), base_root)
        if parsed_cache is not None and isinstance(parsed_cache.get(p), dict):
            facts_by_file[p] = parsed_cache[p]
            continue
        if disk_cache:
            try:
                dg = hashlib.blake2b(p.read_bytes(), digest_size=16).hexdigest()
                cache_key = f"{rel_by_path[p]}:{dg}"
                entry = disk_cache.get(cache_key)
                if isinstance(entry, dict):
                    facts_by_file[p] = entry
                    if parsed_cache is not None:
                        if len(parsed_cache) >= MAX_SCANNED_FILES:
                            parsed_cache.clear()
                        parsed_cache[p] = entry
                    continue
            except OSError:
                pass
        misses.append(p)

    if misses:
        extracted = _extract_uncached_parallel(misses)
        updated_disk = False
        for p, (dg, facts) in extracted.items():
            facts_by_file[p] = facts
            if parsed_cache is not None:
                if len(parsed_cache) >= MAX_SCANNED_FILES:
                    parsed_cache.clear()
                parsed_cache[p] = facts
            if dg and len(py_files) >= 16:
                cache_key = f"{rel_by_path.get(p, _rel_posix_for_cache(p.resolve(), base_root))}:{dg}"
                while cache_key not in disk_cache and len(disk_cache) >= MAX_AFF_DISK_CACHE:
                    disk_cache.pop(next(iter(disk_cache)))
                disk_cache[cache_key] = facts
                updated_disk = True
        if updated_disk:
            try:
                atomic_write_json(cache_file, disk_cache)
            except OSError:
                pass
    return facts_by_file


def _evaluate_boundaries(
    root_path: Path, py_files: List[Path], facts_by_file: Dict[Path, Dict[str, Any]], active_rules: List[BoundaryRule],
) -> List[BoundaryDefect]:
    """Evaluates boundary rules against pre-extracted file import facts."""
    defects: List[BoundaryDefect] = []
    norm_rules = [(r, [_normalize_target(f) for f in r.forbidden_targets if _normalize_target(f)]) for r in active_rules]

    for py_file in py_files:
        try:
            rel_posix = py_file.relative_to(root_path).as_posix()
        except ValueError:
            rel_posix = py_file.as_posix()

        applicable = [
            (r, f_norms) for r, f_norms in norm_rules
            if _match_source_pattern(rel_posix, r.source_pattern)
            and rel_posix not in r.exemptions
            and not any(_match_source_pattern(rel_posix, ex) for ex in r.exemptions)
        ]
        if not applicable:
            continue

        facts = facts_by_file.get(py_file)
        if not facts or facts.get("parse_defect") or facts.get("exempt"):
            continue

        base_parts = rel_posix[:-3].split("/")[:-1]
        for _, line_no, is_from, level, mod, names in facts.get("imports", ()):
            imported_modules: List[str] = []
            if is_from == 0:
                imported_modules.extend(names)
            elif level and level > 0:
                if level <= len(base_parts):
                    rel_target = list(base_parts[: len(base_parts) - (level - 1)])
                    if mod:
                        rel_target.extend(mod.split("."))
                    base_mod = ".".join(rel_target)
                    imported_modules.extend(f"{base_mod}.{nm}" if base_mod else nm for nm in names)
                    if not names and base_mod:
                        imported_modules.append(base_mod)
                elif mod:
                    imported_modules.append(mod)
                    imported_modules.extend(f"{mod}.{nm}" for nm in names)
                else:
                    imported_modules.extend(names)
            else:
                imported_modules.extend(f"{mod}.{nm}" if mod else nm for nm in names)
                if not names and mod:
                    imported_modules.append(mod)

            for rule, f_norms in applicable:
                matched_imp = next(
                    (imp for imp in imported_modules if imp and any(imp == norm or imp.startswith(f"{norm}.") for norm in f_norms)),
                    None,
                )
                if matched_imp:
                    defects.append(BoundaryDefect(
                        source_file=rel_posix, line_number=line_no, imported_module=matched_imp,
                        rule_name=rule.rule_name, severity=rule.severity, remediation=rule.remediation,
                    ))
    return defects


def _evaluate_cycles(root_path: Path, py_files: List[Path], facts_by_file: Dict[Path, Dict[str, Any]]) -> List[CycleDefect]:
    """Detects circular dependency loops across pre-extracted module import facts."""
    file_to_mod: Dict[Path, str] = {}
    known_modules: Set[str] = set()
    for p in py_files:
        try:
            parts = list(p.relative_to(root_path).parts)
        except ValueError:
            parts = [p.stem]
        if parts and parts[-1].endswith(".py"):
            parts[-1] = parts[-1][:-3]
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        mod_name = ".".join(parts)
        if mod_name:
            file_to_mod[p] = mod_name
            known_modules.add(mod_name)

    graph: Dict[str, Set[str]] = defaultdict(set)
    for p, mod in file_to_mod.items():
        facts = facts_by_file.get(p)
        if not facts or facts.get("parse_defect") or facts.get("exempt"):
            continue
        mod_parts = mod.split(".")
        base_parts = mod_parts[:-1] if p.name != "__init__.py" else mod_parts

        for in_tc, _, is_from, level, raw_mod, names in facts.get("imports", ()):
            if in_tc:
                continue
            if is_from == 0:
                for imp in names:
                    curr = imp
                    while curr:
                        if curr in known_modules and curr != mod:
                            graph[mod].add(curr)
                            break
                        curr = curr.rsplit(".", 1)[0] if "." in curr else ""
            else:
                mod_prefix = ""
                if level and level > 0:
                    if level <= len(base_parts):
                        mod_prefix = ".".join(base_parts[: len(base_parts) - (level - 1)] + (raw_mod.split(".") if raw_mod else []))
                else:
                    mod_prefix = raw_mod
                for nm in names:
                    full_cand = f"{mod_prefix}.{nm}" if mod_prefix else nm
                    if full_cand in known_modules and full_cand != mod:
                        graph[mod].add(full_cand)
                    else:
                        curr = mod_prefix
                        while curr:
                            if curr in known_modules and curr != mod:
                                graph[mod].add(curr)
                                break
                            curr = curr.rsplit(".", 1)[0] if "." in curr else ""

    state: Dict[str, int] = {}
    path_stack: List[str] = []
    seen_cycles: Set[Tuple[str, ...]] = set()
    cycle_defects: List[CycleDefect] = []

    def dfs(u: str) -> None:
        state[u] = 1
        path_stack.append(u)
        for v in sorted(graph.get(u, set())):
            if state.get(v, 0) == 1:
                try:
                    raw_cycle = path_stack[path_stack.index(v) :] + [v]
                    cycle_nodes = raw_cycle[:-1]
                    min_idx = cycle_nodes.index(min(cycle_nodes))
                    canon = tuple(cycle_nodes[min_idx:] + cycle_nodes[:min_idx])
                    if canon not in seen_cycles:
                        seen_cycles.add(canon)
                        cycle_defects.append(CycleDefect(
                            cycle_path=raw_cycle, severity="CRITICAL",
                            remediation=f"Break circular import between '{v}' and '{u}' via dependency inversion, moving shared models to leaf module, or using runtime import.",
                        ))
                except ValueError:
                    pass
            elif state.get(v, 0) == 0:
                dfs(v)
        path_stack.pop()
        state[u] = 2

    for mod in sorted(known_modules):
        if state.get(mod, 0) == 0:
            dfs(mod)
    return cycle_defects


def _evaluate_smells(root_path: Path, py_files: List[Path], js_files: List[Path], facts_by_file: Dict[Path, Dict[str, Any]]) -> List[SmellDefect]:
    """Evaluates structural smells from pre-extracted Python facts and JS assets."""
    smells: List[SmellDefect] = []
    for py_file in py_files:
        try:
            rel_posix = py_file.relative_to(root_path).as_posix()
        except ValueError:
            rel_posix = py_file.as_posix()
        facts = facts_by_file.get(py_file)
        if not facts:
            continue
        pdef = facts.get("parse_defect")
        if pdef is not None:
            smells.append(SmellDefect(rel_posix, pdef[0], "SYNTAX_ERROR", "CRITICAL", pdef[1], pdef[2]))
            continue
        if facts.get("exempt"):
            continue
        total_lines = facts.get("total_lines", 0)
        if total_lines > MAX_MODULE_LINES:
            smells.append(SmellDefect(
                rel_posix, 1, "GOD_COMPONENT", "MAJOR",
                f"Module exceeds {MAX_MODULE_LINES} lines ({total_lines} lines). High structural complexity.",
                "Decompose module into cohesive submodules or encapsulate into a dedicated subpackage.",
            ))
        top_defs = facts.get("top_level_defs", 0)
        if top_defs > MAX_TOP_LEVEL_DEFS:
            smells.append(SmellDefect(
                rel_posix, 1, "GOD_COMPONENT", "MAJOR",
                f"Module contains {top_defs} top-level definitions (threshold: {MAX_TOP_LEVEL_DEFS}).",
                "Refactor top-level procedures into cohesive domain classes or separate service modules.",
            ))
        for cls_name, cls_line, mcnt in facts.get("class_methods", ()):
            if mcnt > MAX_TOP_LEVEL_DEFS:
                smells.append(SmellDefect(
                    rel_posix, cls_line, "GOD_COMPONENT", "MAJOR",
                    f"Class '{cls_name}' defines {mcnt} methods (threshold: {MAX_TOP_LEVEL_DEFS}).",
                    "Decompose God class into focused collaborator classes or service modules.",
                ))
        for line_no, stype, sev, desc, rem in facts.get("smells", ()):
            smells.append(SmellDefect(rel_posix, line_no, stype, sev, desc, rem))

    for js_file in js_files:
        try:
            rel_posix = js_file.relative_to(root_path).as_posix()
            js_content = js_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not _is_exempt_file(js_content):
            js_lines = len(js_content.splitlines())
            if js_lines > MAX_MODULE_LINES:
                smells.append(SmellDefect(
                    rel_posix, 1, "GOD_COMPONENT", "MAJOR",
                    f"JS asset exceeds {MAX_MODULE_LINES} lines ({js_lines} lines). High frontend complexity.",
                    "Modularize frontend JS asset into focused ES submodules under assets/ <= 800 lines.",
                ))
            for line_no, stype, sev, desc, rem in _extract_js_cache_smells(rel_posix, js_content):
                smells.append(SmellDefect(rel_posix, line_no, stype, sev, desc, rem))
    return smells


def audit_import_boundaries(
    root_dir: Path, rules: Optional[List[BoundaryRule]] = None, parsed_cache: Optional[Dict[Path, Any]] = None, target_pkg: Optional[str] = None,
) -> List[BoundaryDefect]:
    """Audits source files under root_dir for illegal import boundaries."""
    active_rules = rules if rules is not None else DEFAULT_BOUNDARY_RULES
    if not active_rules:
        return []
    root_path = Path(root_dir).resolve()
    scan_dirs: List[Path] = []
    if target_pkg and (root_path / target_pkg).is_dir():
        scan_dirs = [root_path / target_pkg]
    else:
        concrete_roots: List[Path] = []
        has_wildcard_root = False
        for r in active_rules:
            first_seg = r.source_pattern.strip().replace("\\", "/").split("/", 1)[0]
            if not first_seg or any(ch in first_seg for ch in ("*", "?", "[")):
                has_wildcard_root = True
                break
            cand = root_path / first_seg
            if cand.is_dir():
                concrete_roots.append(cand)
        scan_dirs = [root_path] if has_wildcard_root else list(dict.fromkeys(concrete_roots))

    py_files_set: Set[Path] = set()
    for sdir in scan_dirs:
        py_files_set.update(_discover_workspace_files(sdir)[0])
    py_files = sorted(py_files_set)
    facts_by_file = _collect_pkg_facts(py_files, parsed_cache=parsed_cache, workspace_root=root_path)
    return _evaluate_boundaries(root_path, py_files, facts_by_file, active_rules)


def audit_dependency_cycles(
    root_dir: Path, target_pkg: str = "harness", parsed_cache: Optional[Dict[Path, Any]] = None,
) -> List[CycleDefect]:
    """Builds module dependency graph and detects circular dependency cycles across target_pkg."""
    root_path = Path(root_dir).resolve()
    pkg_dir = root_path / target_pkg if (root_path / target_pkg).is_dir() else root_path
    py_files, _ = _discover_workspace_files(pkg_dir)
    return _evaluate_cycles(root_path, py_files, _collect_pkg_facts(py_files, parsed_cache=parsed_cache, workspace_root=root_path))


def audit_structural_smells(
    root_dir: Path, target_pkg: str = "harness", parsed_cache: Optional[Dict[Path, Any]] = None,
) -> List[SmellDefect]:
    """Audits Python modules and JS assets for structural code smells."""
    root_path = Path(root_dir).resolve()
    pkg_dir = root_path / target_pkg if (root_path / target_pkg).is_dir() else root_path
    py_files, js_files = _discover_workspace_files(pkg_dir)
    return _evaluate_smells(root_path, py_files, js_files, _collect_pkg_facts(py_files, parsed_cache=parsed_cache, workspace_root=root_path))


def audit_architectural_fitness(
    workspace_root: Optional[Path] = None, rules: Optional[List[BoundaryRule]] = None, target_pkg: str = "harness",
) -> ArchitecturalFitnessReport:
    """Orchestrates the complete AFF audit suite in a single file-discovery walk and single AST extraction pass."""
    start_t = time.perf_counter()
    root = (Path(workspace_root) if workspace_root else Path.cwd()).resolve()
    pkg_dir = root / target_pkg if (root / target_pkg).is_dir() else root
    py_files, js_files = _discover_workspace_files(pkg_dir)
    active_rules = rules if rules is not None else DEFAULT_BOUNDARY_RULES

    parsed_cache: Dict[Path, Any] = {}
    facts_by_file = _collect_pkg_facts(py_files, parsed_cache=parsed_cache, workspace_root=root)
    if rules is None and target_pkg == "harness" and (root / "harness").is_dir():
        boundary_defects = _evaluate_boundaries(root, py_files, facts_by_file, active_rules)
    else:
        boundary_defects = audit_import_boundaries(root_dir=root, rules=active_rules, parsed_cache=parsed_cache, target_pkg=target_pkg)
    cycle_defects = _evaluate_cycles(root, py_files, facts_by_file)
    smell_defects = _evaluate_smells(root, py_files, js_files, facts_by_file)
    elapsed = time.perf_counter() - start_t

    score = 100.0
    for b in boundary_defects:
        score -= 25.0 if b.severity == "CRITICAL" else (10.0 if b.severity == "MAJOR" else 5.0)
    for c in cycle_defects:
        score -= 25.0 if c.severity == "CRITICAL" else 10.0
    for s in smell_defects:
        score -= 25.0 if s.severity == "CRITICAL" else (10.0 if s.severity == "MAJOR" else 5.0)
    score = max(0.0, min(100.0, score))

    all_defects = boundary_defects + cycle_defects + smell_defects
    if any(d.severity in ("CRITICAL", "MAJOR") for d in all_defects) or score < 80.0:
        status = "FAIL"
    elif all_defects or score < 100.0:
        status = "WARNING"
    else:
        status = "PASS"

    return ArchitecturalFitnessReport(
        status=status, score=score, boundary_defects=boundary_defects, cycle_defects=cycle_defects,
        smell_defects=smell_defects, benchmark_latency_s=elapsed,
        scanned_files_count=len(py_files), scanned_assets_count=len(js_files),
    )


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


def audit_test_fitness(workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """
    Compute AST/JS Mock Density Index (MDI = mocks / assertions) and anti-synthetic
    test smell metrics with blake2b disk caching (<50ms warm scan target).
    """
    start_t = time.perf_counter()
    root = (Path(workspace_root) if workspace_root else Path.cwd()).resolve()
    test_files = _discover_aff_test_files(root)

    cache_file = get_state_dir() / f"aff_test_facts_v{_AFF_CACHE_VERSION}.json"
    disk_cache: Dict[str, Dict[str, Any]] = {}
    if len(test_files) >= 8:
        try:
            if cache_file.is_file():
                loaded = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    keep = list(loaded.keys())[-MAX_AFF_DISK_CACHE:] if len(loaded) > MAX_AFF_DISK_CACHE else list(loaded.keys())
                    disk_cache = {k: loaded[k] for k in keep}
        except (OSError, json.JSONDecodeError, ValueError):
            disk_cache = {}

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
