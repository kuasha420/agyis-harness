# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Nested Sub-Package & Python `src/` Sub-Package Test Discovery Helpers (v1.2.11 / #159).

Leaf module (stdlib + `harness.discovery_manifest` only) providing:
- Nested Node sub-package ownership and capability detection
- Ancestor-aware Node package-manager resolution
- Subdir-relative and multi-package JS/TS runner command construction
- Python `src/<pkg>/<subpkg>/<mod>.py` -> `tests/` candidate resolution
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import shlex
import tomllib
from typing import Any, Dict, List, Optional, Set, Tuple

from harness.discovery_manifest import (
    NODE_LOCKFILES,
    _load_package_json,
    detect_node_runner_command,
    has_python_unittest_files,
    pm_exec_prefix,
    read_test_manifest,
    resolve_node_package_manager,
)
from harness.discovery_py_imports import build_unittest_cmd

_ROOT_NON_PNPM_LOCKFILES = (
    "yarn.lock",
    "package-lock.json",
    "bun.lockb",
    "bun.lock",
    "bunfig.toml",
    "npm-shrinkwrap.json",
)
_PM_DIR_FLAGS = {
    "pnpm": "--dir",
    "npm": "--prefix",
    "yarn": "--cwd",
    "bun": "--cwd",
}
_AMBIENT_DTS_SUFFIXES = (".d.ts", ".d.mts", ".d.cts")
_OVERLAY_ROOT_PARTS = frozenset({"overlays", "overlay"})
_GLOB_RE_CACHE_MAX = 256
_GLOB_RE_CACHE: Dict[str, re.Pattern[str]] = {}
_JS_TEST_NAME_RE = re.compile(
    r"(?:\.(?:test|spec)\.(?:ts|tsx|js|jsx|mts|mjs|cts|cjs)|_test\.(?:py|rs|go)|^test_.*\.py)$"
)
_PLACEHOLDER_TEST_RE = re.compile(r"no\s+test\s+specified", re.IGNORECASE)


class _NodeExclusionHelper:
    """Cohesive parser and matcher for tsconfig/vitest/manifest and subproject exclusions."""

    @staticmethod
    def is_test_filename_like(path_str: str) -> bool:
        p = Path(path_str)
        return any(part in ("tests", "test", "__tests__") for part in p.parts) or bool(_JS_TEST_NAME_RE.search(p.name))

    @staticmethod
    def pkg_deps(pkg_data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if not isinstance(pkg_data, dict):
            return {}
        raw_d = pkg_data.get("dependencies") if isinstance(pkg_data.get("dependencies"), dict) else {}
        raw_dev = pkg_data.get("devDependencies") if isinstance(pkg_data.get("devDependencies"), dict) else {}
        return {**raw_d, **raw_dev}

    @staticmethod
    def skip_js_string_or_comment(text: str, i: int) -> Optional[int]:
        n, ch = len(text), text[i]
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i + 2)
            return n if j == -1 else j + 1
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            return n if j == -1 else j + 2
        if ch in ("'", '"', "`"):
            j = i + 1
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if text[j] == ch:
                    return j + 1
                j += 1
            return n
        return None

    @classmethod
    def strip_jsonc(cls, text: str) -> str:
        out: List[str] = []
        i, n = 0, len(text)
        while i < n:
            if text[i] in ('"', "/"):
                nxt = cls.skip_js_string_or_comment(text, i)
                if nxt is not None:
                    if text[i] == '"':
                        out.append(text[i:nxt])
                    i = nxt
                    continue
            out.append(text[i])
            i += 1
        return re.sub(r",(\s*[}\]])", r"\1", "".join(out))

    @classmethod
    def extract_quoted_strings(cls, array_body: str) -> List[str]:
        items: List[str] = []
        i, n = 0, len(array_body)
        while i < n:
            ch = array_body[i]
            nxt = cls.skip_js_string_or_comment(array_body, i)
            if nxt is not None:
                if ch in ("'", '"', "`"):
                    end = nxt - 1 if nxt > i + 1 and array_body[nxt - 1] == ch else nxt
                    val = array_body[i + 1 : end].replace("\\'", "'").replace('\\"', '"').strip()
                    if val and not (ch == "`" and "${" in val):
                        items.append(val)
                i = nxt
                continue
            i += 1
        return items

    @classmethod
    def extract_vitest_exclude_items(cls, text: str) -> List[str]:
        results: List[str] = []
        i, n = 0, len(text)
        brace_stack: List[str] = []
        last_ident = pending_key = ""
        while i < n:
            skipped = cls.skip_js_string_or_comment(text, i)
            if skipped is not None:
                i = skipped
                continue
            ch = text[i]
            if ch.isalpha() or ch == "_":
                j = i + 1
                while j < n and (text[j].isalnum() or text[j] == "_"):
                    j += 1
                last_ident, i = text[i:j], j
                continue
            if ch == ":":
                pending_key = last_ident
            elif ch == "{":
                brace_stack.append(pending_key)
                pending_key = ""
            elif ch == "}":
                if brace_stack:
                    brace_stack.pop()
                pending_key = ""
            elif ch == "[" and pending_key == "exclude":
                in_coverage = "coverage" in brace_stack
                depth, start, i = 1, i + 1, i + 1
                while i < n and depth > 0:
                    sub_skip = cls.skip_js_string_or_comment(text, i)
                    if sub_skip is not None:
                        i = sub_skip
                        continue
                    depth += (1 if text[i] == "[" else (-1 if text[i] == "]" else 0))
                    i += 1
                if not in_coverage:
                    results.extend(cls.extract_quoted_strings(text[start : max(start, i - 1)]))
                pending_key = ""
                continue
            elif not ch.isspace():
                pending_key = ""
            i += 1
        return results

    @staticmethod
    def compile_glob_regex(pattern: str) -> re.Pattern[str]:
        cached = _GLOB_RE_CACHE.get(pattern)
        if cached is not None:
            return cached
        parts: List[str] = ["^"]
        i, n = 0, len(pattern)
        while i < n:
            if pattern[i : i + 3] == "**/":
                parts.append("(?:.*/)?")
                i += 3
            elif pattern[i : i + 2] == "**":
                parts.append(".*")
                i += 2
            elif pattern[i] in ("*", "?"):
                parts.append("[^/]*" if pattern[i] == "*" else "[^/]")
                i += 1
            else:
                parts.append(re.escape(pattern[i]))
                i += 1
        parts.append("$")
        compiled = re.compile("".join(parts))
        if len(_GLOB_RE_CACHE) >= _GLOB_RE_CACHE_MAX:
            _GLOB_RE_CACHE.pop(next(iter(_GLOB_RE_CACHE)))
        _GLOB_RE_CACHE[pattern] = compiled
        return compiled

    @staticmethod
    def read_manifest_exclusions(root: Path) -> Tuple[List[str], Set[str], Set[str]]:
        manifest = read_test_manifest(root)
        if not isinstance(manifest, dict):
            return ([], set(), set())
        raw_excl = manifest.get("mutation_exclude")
        mutation_exclude = [s.strip() for s in raw_excl if isinstance(s, str) and s.strip()] if isinstance(raw_excl, list) else []
        nested_dirs = {
            Path(rel.strip()).parent.as_posix()
            for rel in (manifest.get("nested_manifests") or [])
            if isinstance(rel, str) and rel.strip() and Path(rel.strip()).parent.as_posix() not in ("", ".")
        }
        tested_dirs: Set[str] = set()
        for sec in (manifest.get("secondary_runners") or []):
            if isinstance(sec, dict):
                mtype = str(sec.get("manifest_type") or "").strip()
                if mtype.endswith("package.json") and str(sec.get("test_framework") or "").strip().lower() != "playwright":
                    parent = Path(mtype).parent.as_posix()
                    if parent not in ("", "."):
                        tested_dirs.add(parent)
        for key, entry in (manifest.get("runners") or {}).items() if isinstance(manifest.get("runners"), dict) else ():
            if isinstance(entry, dict) and str(key).endswith("package.json"):
                parent = Path(str(key)).parent.as_posix()
                if parent not in ("", "."):
                    if entry.get("status") == "no_test_script" or entry.get("full") is None:
                        tested_dirs.discard(parent)
                    elif str(entry.get("framework") or "").lower() != "playwright":
                        tested_dirs.add(parent)
        return (mutation_exclude, nested_dirs, tested_dirs)

    @classmethod
    def has_unit_test_capability(cls, pkg_dir: Path, pkg_data: Optional[Dict[str, Any]]) -> bool:
        deps = cls.pkg_deps(pkg_data)
        if any(dep in deps for dep in ("vitest", "jest", "mocha", "ava", "tap")):
            return True
        scripts = pkg_data.get("scripts") if isinstance(pkg_data, dict) and isinstance(pkg_data.get("scripts"), dict) else {}
        for key, val in scripts.items():
            v = str(val or "").strip()
            if v and not _PLACEHOLDER_TEST_RE.search(v) and str(key) in (
                "test", "test:unit", "test:diff", "test:ci", "test:run", "test:full", "test:affected"
            ) and "playwright" not in v.lower():
                return True
        return any(next(pkg_dir.glob(pat), None) is not None for pat in ("vitest.config.*", "jest.config.*"))

    @staticmethod
    def is_excluded_overlay_dir(rel_dir: str) -> bool:
        parts = [p.lower() for p in Path(rel_dir).parts if p not in ("", ".")]
        return bool(parts) and (parts[0] == "e2e" or any(p in _OVERLAY_ROOT_PARTS for p in parts))

    @staticmethod
    def is_root_workspace_member(root: Path, rel_dir: str) -> bool:
        patterns: List[str] = []
        root_pkg = _load_package_json(root)
        ws_val = root_pkg.get("workspaces") if isinstance(root_pkg, dict) else None
        ws_list = ws_val if isinstance(ws_val, list) else (ws_val.get("packages") if isinstance(ws_val, dict) else None)
        if isinstance(ws_list, list):
            patterns.extend(str(p) for p in ws_list if isinstance(p, str))
        pnpm_ws = root / "pnpm-workspace.yaml"
        if pnpm_ws.is_file():
            try:
                in_pkgs = False
                for raw_line in pnpm_ws.read_text(encoding="utf-8", errors="replace").splitlines():
                    s = raw_line.strip()
                    if s.startswith("packages:"):
                        in_pkgs = True
                    elif in_pkgs and s.startswith("-"):
                        if val := s[1:].strip().strip("'\""):
                            patterns.append(val)
                    elif in_pkgs and s and not s.startswith("#"):
                        in_pkgs = False
            except OSError:
                pass
        return any(match_exclude_pattern(rel_dir, pat) for pat in patterns if not str(pat).strip().startswith("!"))

    @classmethod
    def is_subproject_without_tests(cls, root: Path, rel_path: str) -> bool:
        owner = find_owning_node_package(root, rel_path, require_test_capability=False)
        if owner is None:
            return False
        owner_rel, sub_pkg_data = owner
        owner_posix = owner_rel.as_posix()
        owner_dir = root / owner_rel
        if cls.is_excluded_overlay_dir(owner_posix):
            return True
        if cls.has_unit_test_capability(owner_dir, sub_pkg_data):
            return False
        if cls.is_test_filename_like(rel_path):
            return False
        has_own_lock = any((owner_dir / lf).is_file() for lf in NODE_LOCKFILES)
        has_scripts = isinstance(sub_pkg_data, dict) and isinstance(sub_pkg_data.get("scripts"), dict) and bool(sub_pkg_data.get("scripts"))
        return has_own_lock or has_scripts or not cls.is_root_workspace_member(root, owner_posix)


def is_ambient_declaration_file(path_str: str) -> bool:
    """Return True if `path_str` is an ambient TypeScript declaration file (`*.d.ts|d.mts|d.cts`)."""
    return Path(path_str).name.lower().endswith(_AMBIENT_DTS_SUFFIXES)


def parse_tsconfig_excludes(root: Path) -> List[str]:
    """Read `exclude` array patterns from `tsconfig.json` if present."""
    ts_path = root / "tsconfig.json"
    if not ts_path.is_file():
        return []
    try:
        data = json.loads(_NodeExclusionHelper.strip_jsonc(ts_path.read_text(encoding="utf-8", errors="replace")))
    except (OSError, json.JSONDecodeError, ValueError):
        return []
    raw = data.get("exclude") if isinstance(data, dict) else None
    return [item.strip() for item in raw if isinstance(item, str) and item.strip()] if isinstance(raw, list) else []


def parse_vitest_excludes(root: Path) -> List[str]:
    """Read `exclude: [...]` patterns from `vitest.config.*` files at `root`."""
    patterns: List[str] = []
    for cfg in sorted(root.glob("vitest.config.*")):
        if not cfg.is_file():
            continue
        try:
            content = cfg.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        patterns.extend(_NodeExclusionHelper.extract_vitest_exclude_items(content))
    return patterns


def match_exclude_pattern(rel_path: str, pattern: str) -> bool:
    """Match a repo-relative POSIX path against a tsconfig/vitest/manifest exclude pattern."""
    norm_path = str(rel_path or "").replace("\\", "/").strip().lstrip("./")
    pat = str(pattern or "").replace("\\", "/").strip().lstrip("./")
    if not norm_path or not pat or pat.startswith("!"):
        return False
    if not any(ch in pat for ch in ("*", "?")):
        dir_pat = pat.rstrip("/")
        return bool(dir_pat) and (norm_path == dir_pat or norm_path.startswith(dir_pat + "/"))
    if pat.endswith("/**"):
        prefix = pat[:-3].rstrip("/")
        if prefix and not any(ch in prefix for ch in ("*", "?")):
            return norm_path == prefix or norm_path.startswith(prefix + "/")
    return bool(_NodeExclusionHelper.compile_glob_regex(pat).match(norm_path))


def collect_nested_mutation_excludes(root: Path, nested_manifests: List[str]) -> List[str]:
    """Build `mutation_exclude` globs for nested/e2e packages lacking unit tests or under overlay roots."""
    excludes: List[str] = []
    seen: Set[str] = set()
    for rel in nested_manifests:
        rel_dir = Path(rel).parent.as_posix()
        if not rel_dir or rel_dir == ".":
            continue
        pkg_dir = root / rel_dir
        if _NodeExclusionHelper.is_excluded_overlay_dir(rel_dir) or not _NodeExclusionHelper.has_unit_test_capability(
            pkg_dir, _load_package_json(pkg_dir)
        ):
            glob_pat = f"{rel_dir}/**"
            if glob_pat not in seen:
                seen.add(glob_pat)
                excludes.append(glob_pat)
    return excludes


def detect_dir_vitest_jest(pkg_dir: Path, pkg_data: Optional[Dict[str, Any]]) -> Tuple[bool, bool]:
    """Return `(has_vitest, has_jest)` for a Node package directory."""
    deps = _NodeExclusionHelper.pkg_deps(pkg_data)
    scripts = pkg_data.get("scripts") if isinstance(pkg_data, dict) and isinstance(pkg_data.get("scripts"), dict) else {}
    test_body = str(scripts.get("test", ""))
    has_vitest = any(pkg_dir.glob("vitest.config.*")) or "vitest" in deps or "vitest" in test_body
    has_jest = any(pkg_dir.glob("jest.config.*")) or "jest" in deps or "jest" in test_body
    return (has_vitest, has_jest)


def is_excluded_from_mutation(root: Path, rel_path: str) -> bool:
    """Return True when `rel_path` is excluded by declaration status, config `exclude`, manifest, or no-test subproject."""
    if is_ambient_declaration_file(rel_path):
        return True
    mutation_exclude, nested_dirs, tested_dirs = _NodeExclusionHelper.read_manifest_exclusions(root)
    if any(match_exclude_pattern(rel_path, pat) for pat in mutation_exclude):
        return True

    owner = find_owning_node_package(root, rel_path, require_test_capability=False)
    if owner is not None:
        owner_posix = owner[0].as_posix()
        if owner_posix in nested_dirs and owner_posix not in tested_dirs:
            return True
    if _NodeExclusionHelper.is_subproject_without_tests(root, rel_path):
        return True

    if owner is None or not _NodeExclusionHelper.has_unit_test_capability(root / owner[0], owner[1]):
        config_excludes = parse_vitest_excludes(root) + parse_tsconfig_excludes(root)
        if any(match_exclude_pattern(rel_path, pat) for pat in config_excludes):
            return True
    return False


def has_node_test_capability(pkg_dir: Path, pkg_data: Optional[Dict[str, Any]]) -> bool:
    """Return True if `pkg_dir`/`pkg_data` declares Node test scripts, deps, or configs."""
    if isinstance(pkg_data, dict):
        scripts = pkg_data.get("scripts")
        if isinstance(scripts, dict):
            for key, val in scripts.items():
                if (key == "e2e" or str(key).startswith("test")) and str(val or "").strip():
                    return True
        raw_deps = pkg_data.get("dependencies") if isinstance(pkg_data.get("dependencies"), dict) else {}
        raw_dev = pkg_data.get("devDependencies") if isinstance(pkg_data.get("devDependencies"), dict) else {}
        deps = {**raw_deps, **raw_dev}
        if any(dep in deps for dep in ("vitest", "jest", "playwright", "@playwright/test", "mocha")):
            return True
    return any(next(pkg_dir.glob(pat), None) is not None for pat in ("vitest.config.*", "jest.config.*", "playwright.config.*"))


def find_owning_node_package(
    root: Path,
    rel_path: str,
    *,
    require_test_capability: bool = True,
) -> Optional[Tuple[Path, Optional[Dict[str, Any]]]]:
    """Find the innermost nested `package.json` owning `rel_path`."""
    for parent in Path(rel_path).parents:
        if parent == Path("."):
            continue
        if (root / parent / "package.json").is_file():
            sub_pkg_data = _load_package_json(root / parent)
            if not require_test_capability or not (root / "package.json").is_file() or has_node_test_capability(root / parent, sub_pkg_data):
                return (parent, sub_pkg_data)
            return None
    return None


def resolve_nested_node_package_manager(
    root: Path,
    pkg_dir: Path,
    sub_pkg_data: Optional[Dict[str, Any]],
) -> str:
    """Resolve Node package manager for a nested package, walking ancestors up to `root`."""
    if isinstance(sub_pkg_data, dict):
        raw_pm = sub_pkg_data.get("packageManager")
        if isinstance(raw_pm, str) and raw_pm.strip():
            return resolve_node_package_manager(pkg_dir, sub_pkg_data)

    if any((pkg_dir / lf).is_file() for lf in NODE_LOCKFILES):
        return resolve_node_package_manager(pkg_dir, sub_pkg_data)

    root_resolved = root.resolve()
    cur = pkg_dir.parent
    while True:
        try:
            cur_resolved = cur.resolve()
        except OSError:
            break
        if not (cur_resolved == root_resolved or cur_resolved.is_relative_to(root_resolved)):
            break
        if (cur / "pnpm-workspace.yaml").is_file():
            return "pnpm"
        anc_data = _load_package_json(cur)
        if isinstance(anc_data, dict):
            raw_pm = anc_data.get("packageManager")
            if isinstance(raw_pm, str) and raw_pm.strip():
                return resolve_node_package_manager(cur, anc_data)
        if any((cur / lf).is_file() for lf in NODE_LOCKFILES):
            return resolve_node_package_manager(cur, {})
        if cur_resolved == root_resolved or cur == cur.parent:
            break
        cur = cur.parent

    return "npm"


def build_js_file_runner_cmd(
    pkg_dir: Path,
    quoted_tests: str,
    pkg_data: Optional[Dict[str, Any]],
    pm: Optional[str] = None,
) -> str:
    """Build targeted JS/TS test runner command for `pkg_dir`."""
    resolved_pm = pm or resolve_node_package_manager(pkg_dir, pkg_data)
    has_node_markers = (pkg_dir / "package.json").is_file() or any(
        (pkg_dir / lf).is_file()
        for lf in ("pnpm-lock.yaml", ".pnpm-lock.yaml", "yarn.lock", "bun.lockb", "bun.lock", "bunfig.toml")
    )
    pm_exec = pm_exec_prefix(resolved_pm) if has_node_markers else ""

    scripts = pkg_data.get("scripts", {}) if isinstance(pkg_data, dict) and isinstance(pkg_data.get("scripts"), dict) else {}
    raw_deps = pkg_data.get("dependencies") if isinstance(pkg_data, dict) and isinstance(pkg_data.get("dependencies"), dict) else {}
    raw_dev = pkg_data.get("devDependencies") if isinstance(pkg_data, dict) and isinstance(pkg_data.get("devDependencies"), dict) else {}
    deps = {**raw_deps, **raw_dev}
    test_script = str(scripts.get("test", ""))

    if "@playwright/test" in deps or "playwright" in deps or any(pkg_dir.glob("playwright.config.*")):
        return f"{pm_exec}playwright test {quoted_tests}"
    if "node --test" in test_script or "node --test" in str(scripts):
        return f"node --test {quoted_tests}"
    if "tsx" in test_script:
        return f"{pm_exec}tsx --test {quoted_tests}"
    if not test_script:
        if "vitest" in deps or any(pkg_dir.glob("vitest.config.*")):
            return f"{pm_exec}vitest run {quoted_tests}"
        if "jest" in deps or any(pkg_dir.glob("jest.config.*")):
            return f"{pm_exec}jest --runInBand {quoted_tests}"
    if resolved_pm == "yarn":
        return f"yarn test {quoted_tests}"
    if resolved_pm == "bun":
        return f"bun run test -- {quoted_tests}" if (test_script and "bun test" not in test_script) else f"bun test {quoted_tests}"
    return f"{resolved_pm} test -- {quoted_tests}"


def resolve_nested_js_test_command(
    root: Path,
    sorted_tests: List[str],
    root_pkg_data: Optional[Dict[str, Any]],
) -> Tuple[str, Optional[str], Optional[str]]:
    """Resolve JS/TS test command, optional cwd, and package name across nested packages."""
    owners: List[Tuple[str, Optional[Tuple[Path, Optional[Dict[str, Any]]]]]] = [
        (t, find_owning_node_package(root, t)) for t in sorted_tests
    ]
    if all(owner is None for _, owner in owners):
        quoted_all = " ".join(shlex.quote(t) for t in sorted_tests)
        return (build_js_file_runner_cmd(root, quoted_all, root_pkg_data), None, None)

    distinct_owners = {owner[0] if owner is not None else Path(".") for _, owner in owners}
    if len(distinct_owners) == 1:
        owner_rel, sub_pkg_data = next(owner for _, owner in owners if owner is not None)
        quoted_rel = " ".join(shlex.quote(Path(t).relative_to(owner_rel).as_posix()) for t in sorted_tests)
        pkg_dir = root / owner_rel
        pm = resolve_nested_node_package_manager(root, pkg_dir, sub_pkg_data)
        cmd = build_js_file_runner_cmd(pkg_dir, quoted_rel, sub_pkg_data, pm=pm)
        detected_pkg = (sub_pkg_data.get("name") if isinstance(sub_pkg_data, dict) else None) or owner_rel.name
        return (cmd, owner_rel.as_posix(), detected_pkg)

    groups: Dict[Path, Tuple[Optional[Dict[str, Any]], List[str]]] = {}
    for t, owner in owners:
        key = owner[0] if owner is not None else Path(".")
        data = owner[1] if owner is not None else root_pkg_data
        if key not in groups:
            groups[key] = (data, [])
        groups[key][1].append(t)

    segments: List[str] = []
    for owner_rel, (grp_data, grp_tests) in groups.items():
        if owner_rel == Path("."):
            quoted = " ".join(shlex.quote(t) for t in grp_tests)
            segments.append(build_js_file_runner_cmd(root, quoted, root_pkg_data))
            continue
        pkg_dir = root / owner_rel
        pm = resolve_nested_node_package_manager(root, pkg_dir, grp_data)
        rel_quoted = " ".join(shlex.quote(Path(t).relative_to(owner_rel).as_posix()) for t in grp_tests)
        sub_cmd = build_js_file_runner_cmd(pkg_dir, rel_quoted, grp_data, pm=pm)
        if sub_cmd.startswith(f"{pm} "):
            flag = _PM_DIR_FLAGS.get(pm, "--prefix")
            rest = sub_cmd[len(pm) + 1:]
            segments.append(f"{pm} {flag} {shlex.quote(owner_rel.as_posix())} {rest}")
        else:
            repo_quoted = " ".join(shlex.quote(t) for t in grp_tests)
            segments.append(build_js_file_runner_cmd(pkg_dir, repo_quoted, grp_data, pm=pm))

    return (" && ".join(segments), None, None)


def resolve_nested_node_fallback(
    root: Path,
    files: List[str],
) -> Optional[Tuple[str, Optional[str], str]]:
    """Resolve Level 3 nested `package.json` fallback command, cwd, and package name."""
    for f in files:
        p = Path(f)
        for parent in [p] + list(p.parents):
            if parent == Path("."):
                continue
            pkg_manifest = root / parent / "package.json"
            if not pkg_manifest.is_file():
                continue
            data = _load_package_json(root / parent)
            pkg_dir = root / parent
            if not has_node_test_capability(pkg_dir, data):
                continue
            detected_pkg = (data.get("name") if isinstance(data, dict) else None) or parent.name
            has_local_pm_or_lock = bool(
                isinstance(data, dict)
                and isinstance(data.get("packageManager"), str)
                and data["packageManager"].strip()
            ) or any((pkg_dir / lf).is_file() for lf in NODE_LOCKFILES)
            has_root_non_pnpm_lock = any((root / lf).is_file() for lf in _ROOT_NON_PNPM_LOCKFILES)
            if (root / "pnpm-workspace.yaml").is_file() or (not has_local_pm_or_lock and not has_root_non_pnpm_lock):
                return (f"pnpm --filter {detected_pkg} test", None, detected_pkg)
            pm = resolve_nested_node_package_manager(root, pkg_dir, data)
            cmd = detect_node_runner_command(pkg_dir) or f"{pm} test"
            return (cmd, parent.as_posix(), detected_pkg)
    return None


def read_pyproject_pytest_testpaths(root: Path) -> List[str]:
    """Read normalized relative `[tool.pytest(.ini_options)].testpaths` entries from `pyproject.toml`."""
    pyproject_path = root / "pyproject.toml"
    if not pyproject_path.is_file():
        return []
    try:
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(data, dict):
        return []
    tool_tbl = data.get("tool")
    if not isinstance(tool_tbl, dict):
        return []
    pytest_tbl = tool_tbl.get("pytest")
    if not isinstance(pytest_tbl, dict):
        return []
    ini_opts = pytest_tbl.get("ini_options")
    raw_tp = ini_opts.get("testpaths") if isinstance(ini_opts, dict) and "testpaths" in ini_opts else pytest_tbl.get("testpaths")
    if isinstance(raw_tp, str):
        raw_items = [raw_tp]
    elif isinstance(raw_tp, list):
        raw_items = [item for item in raw_tp if isinstance(item, str)]
    else:
        return []

    out: List[str] = []
    seen: set[str] = set()
    for item in raw_items:
        norm = item.replace("\\", "/").strip()
        while norm.startswith("./"):
            norm = norm[2:]
        norm = norm.rstrip("/")
        if not norm or norm == ".":
            continue
        p = Path(norm)
        if p.is_absolute() or ".." in p.parts:
            continue
        posix = p.as_posix()
        if posix not in seen:
            seen.add(posix)
            out.append(posix)
    return out


def resolve_python_testpaths_candidates(root: Path, rel_file: str, testpaths: List[str]) -> List[Path]:
    """Return candidate test paths under configured pytest `testpaths` for a Python source file."""
    _ = root
    p = Path(rel_file)
    if p.suffix.lower() not in (".py", ".pyi"):
        return []
    stem = p.stem
    cands: List[Path] = []
    seen: set[str] = set()

    def _add(cand: Path) -> None:
        key = cand.as_posix()
        if key not in seen:
            seen.add(key)
            cands.append(cand)

    for raw_tp in testpaths:
        norm = str(raw_tp or "").replace("\\", "/").strip().rstrip("/")
        while norm.startswith("./"):
            norm = norm[2:]
        if not norm:
            continue
        tp_path = Path(norm)
        if tp_path.is_absolute() or ".." in tp_path.parts:
            continue
        _add(tp_path / f"test_{stem}.py")
        _add(tp_path / f"{stem}_test.py")
        if p.parent != Path("."):
            _add(tp_path / p.parent.name / f"test_{stem}.py")
    return cands


def find_python_src_subpkg_tests(root: Path, rel_file: str) -> Tuple[List[Path], List[Path]]:
    """Return `(exact_stem_candidates, subpkg_fallback_candidates)` for Python `src/` and sibling layouts."""
    p = Path(rel_file)
    if p.suffix.lower() not in (".py", ".pyi"):
        return ([], [])

    stem = p.stem
    exact_cands: List[Path] = []
    subpkg_cands: List[Path] = []
    _ = root  # Reserved for future root-relative layout checks.

    if p.parts and p.parts[0] == "src" and len(p.parts) >= 4:
        pkg_name = p.parts[1]
        sub_rel = Path(*p.parts[2:-1])
        exact_cands.extend([
            Path("tests") / sub_rel / f"test_{stem}.py",
            Path("tests") / sub_rel / f"{stem}_test.py",
            Path("tests") / f"{stem}_test.py",
            p.parent / f"{stem}_test.py",
        ])
        for seg in reversed(p.parts[2:-1]):
            subpkg_cands.extend([
                Path("tests") / f"test_{seg}.py",
                Path("tests") / f"{seg}_test.py",
                Path("tests") / f"test_{pkg_name}_{seg}.py",
                Path("tests") / seg / f"test_{seg}.py",
            ])
    elif p.parts and p.parts[0] == "src" and len(p.parts) == 3:
        pkg_name = p.parts[1]
        exact_cands.extend([
            Path("tests") / f"{stem}_test.py",
            p.parent / f"{stem}_test.py",
        ])
        subpkg_cands.extend([
            Path("tests") / f"test_{pkg_name}.py",
            Path("tests") / f"{pkg_name}_test.py",
        ])
    elif len(p.parts) >= 2 and p.parent.name not in {"src", "lib", "pkg", "packages", "apps", "tests", "test"}:
        subpkg_cands.extend([
            Path("tests") / f"test_{p.parent.name}.py",
            Path("tests") / f"{p.parent.name}_test.py",
        ])

    if p.parent != Path("."):
        exact_cands.extend([
            p.parent / "tests" / f"test_{stem}.py",
            p.parent / "tests" / f"{stem}_test.py",
        ])
        for anc in p.parents:
            if anc != Path(".") and anc != p.parent:
                exact_cands.extend([
                    anc / "tests" / f"test_{stem}.py",
                    anc / "tests" / f"{stem}_test.py",
                ])

    return (exact_cands, subpkg_cands)


def resolve_python_test_cmd(root: Path, quoted_tests: str) -> str:
    """Resolve `pytest` or `python3 -m unittest` command for Python test files."""
    if (root / "pyproject.toml").exists() or (root / "pytest.ini").exists() or (root / "setup.cfg").exists():
        return f"pytest {quoted_tests}"
    return build_unittest_cmd(quoted_tests)


def resolve_python_fallback_cmd(
    root: Path,
    py_testpaths: Optional[List[str]] = None,
) -> Optional[str]:
    """Resolve Python-specific Level 3 fallback runner for Python-only diffs in polyglot repos (#163)."""
    manifest = read_test_manifest(root)
    if isinstance(manifest, dict):
        runners = manifest.get("runners")
        if isinstance(runners, dict):
            for key in ("pytest", "unittest"):
                entry = runners.get(key)
                if isinstance(entry, dict):
                    cmd = str(entry.get("diff") or "").strip() or str(entry.get("full") or "").strip()
                    if cmd:
                        return cmd

        secondary_runners = manifest.get("secondary_runners")
        if isinstance(secondary_runners, list):
            for sec in secondary_runners:
                if not isinstance(sec, dict):
                    continue
                tf = str(sec.get("test_framework") or "").strip().lower()
                mt = str(sec.get("manifest_type") or "").strip()
                if tf in ("pytest", "unittest") or mt in ("pyproject.toml", "pytest.ini", "setup.cfg", "setup.py"):
                    cmd = (
                        str(sec.get("diff") or "").strip()
                        or str(sec.get("full") or "").strip()
                        or str(sec.get("command") or "").strip()
                    )
                    if cmd:
                        return cmd

    if (root / "pyproject.toml").is_file() or (root / "pytest.ini").is_file() or (root / "setup.cfg").is_file():
        tps = py_testpaths if py_testpaths is not None else read_pyproject_pytest_testpaths(root)
        existing_tps = [tp for tp in tps if (root / tp).is_dir()]
        if existing_tps:
            return f"pytest {' '.join(shlex.quote(tp) for tp in existing_tps)}"
        return "pytest"

    if has_python_unittest_files(root / "tests"):
        return "python3 -m unittest discover -s tests"

    return None
