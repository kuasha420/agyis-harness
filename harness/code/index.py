# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Lazy On-Demand SQLite + FTS5 Code Index Engine (`<repo>/.agyis/code_index.db`).

- Externalized SQL schema loaded via `importlib.resources` (`assets/schema.sql`)
- Respects `.gitignore` and skips `.git`, `.dirtyroom`, `node_modules`, `.venv`,
  `__pycache__`, `dist`, `build`, `.next`, `.turbo`, `data/`
- Incremental refresh via `(mtime_ns, size_bytes)` stat check (`<25ms` warm),
  pruning deleted files in WAL mode
- Deterministic `test_map` builder linking source modules to unit tests via import
  graph + filename convention (integrating `harness.discovery_py_imports`)
- Strictly lazy on-demand: never triggered at SessionStart or PostToolUse
"""

from __future__ import annotations

import fnmatch
import importlib.resources
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from harness.code.parsers import is_supported_file, parse_file
from harness.discovery_py_imports import _expand_module_part_lists
from harness.utils.sqlite import get_db_connection

SCHEMA_VERSION = "1"
SCHEMA_SQL = importlib.resources.files("harness.code.assets").joinpath("schema.sql").read_text(encoding="utf-8")

SKIP_DIRS: frozenset[str] = frozenset({
    ".git",
    ".dirtyroom",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".next",
    ".turbo",
    "data",
    ".agyis",
    ".psl",
    ".cache",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "target",
    "coverage",
    ".system_generated",
})

_JS_TEST_RE = re.compile(r"^(.+)\.(?:test|spec)\.(ts|tsx|js|jsx|mjs|cjs|mts|cts)$", re.IGNORECASE)
_CPP_TEST_SUFFIX_RE = re.compile(r"^(.+)_test\.(c|cpp|cc|cxx)$", re.IGNORECASE)
_CPP_TEST_PREFIX_RE = re.compile(r"^test_(.+)\.(c|cpp|cc|cxx)$", re.IGNORECASE)
_JS_RESOLVE_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
_TEST_DIR_NAMES = frozenset({"tests", "test", "__tests__", "spec", "specs"})
_SOURCE_ROOT_NAMES = frozenset({"harness", "pipeline", "server", "src", "lib", "app", "pkg"})


def default_db_path(repo_root: Path | str) -> Path:
    """Return canonical lazy index database path `<repo_root>/.agyis/code_index.db`."""
    return Path(repo_root).resolve() / ".agyis" / "code_index.db"


def _has_skipped_dir(rel_posix: str) -> bool:
    parts = rel_posix.split("/")
    return any(part in SKIP_DIRS for part in parts[:-1])


def _load_gitignore_patterns(gitignore_path: Path) -> List[str]:
    if not gitignore_path.is_file():
        return []
    patterns: List[str] = []
    try:
        for raw in gitignore_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or line.startswith("!"):
                continue
            patterns.append(line)
    except OSError:
        return []
    return patterns


def _matches_gitignore(rel_posix: str, name: str, is_dir: bool, patterns: Sequence[str]) -> bool:
    for pat in patterns:
        dir_only = pat.endswith("/")
        clean = pat.rstrip("/").lstrip("/")
        if not clean:
            continue
        if dir_only and not is_dir:
            if rel_posix.startswith(clean + "/") or f"/{clean}/" in f"/{rel_posix}":
                return True
            continue
        if "/" in clean:
            if fnmatch.fnmatch(rel_posix, clean) or fnmatch.fnmatch(rel_posix, f"{clean}/*"):
                return True
        else:
            if fnmatch.fnmatch(name, clean) or fnmatch.fnmatch(rel_posix, f"*/{clean}"):
                return True
    return False


def discover_indexable_files(repo_root: Path) -> List[Tuple[str, Path]]:
    """Discover supported workspace source files respecting `.gitignore` and `SKIP_DIRS`."""
    root = Path(repo_root).resolve()
    if (root / ".git").exists():
        try:
            proc = subprocess.run(
                ["git", "-C", str(root), "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                capture_output=True,
                timeout=5.0,
                check=False,
            )
            if proc.returncode == 0:
                results: List[Tuple[str, Path]] = []
                seen: Set[str] = set()
                for raw_item in proc.stdout.split(b"\0"):
                    if not raw_item:
                        continue
                    rel = raw_item.decode("utf-8", errors="replace").replace("\\", "/")
                    if rel in seen or _has_skipped_dir(rel) or not is_supported_file(rel):
                        continue
                    abs_path = root / rel
                    if abs_path.is_file() and not abs_path.is_symlink():
                        seen.add(rel)
                        results.append((rel, abs_path))
                results.sort(key=lambda pair: pair[0])
                return results
        except (OSError, subprocess.SubprocessError):
            pass

    root_patterns = _load_gitignore_patterns(root / ".gitignore")
    results = []
    for dirpath, dirnames, filenames in os.walk(root):
        dir_path = Path(dirpath)
        rel_dir = "" if dir_path == root else dir_path.relative_to(root).as_posix()
        local_patterns = root_patterns if not rel_dir else [
            *root_patterns,
            *_load_gitignore_patterns(dir_path / ".gitignore"),
        ]
        kept_dirs: List[str] = []
        for d in sorted(dirnames):
            if d in SKIP_DIRS:
                continue
            cand_rel = f"{rel_dir}/{d}" if rel_dir else d
            if _matches_gitignore(cand_rel, d, True, local_patterns):
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            if not is_supported_file(fname):
                continue
            rel = f"{rel_dir}/{fname}" if rel_dir else fname
            if _matches_gitignore(rel, fname, False, local_patterns):
                continue
            abs_path = dir_path / fname
            if abs_path.is_file() and not abs_path.is_symlink():
                results.append((rel, abs_path))
    results.sort(key=lambda pair: pair[0])
    return results


def is_code_test_file(rel_path: str) -> bool:
    """Return True if `rel_path` is a recognized unit/integration test file across supported languages."""
    p = Path(rel_path)
    name = p.name
    low = name.lower()
    parent_parts = p.parts[:-1]
    has_test_parent = any(part in _TEST_DIR_NAMES for part in parent_parts)
    has_source_parent = any(part in _SOURCE_ROOT_NAMES for part in parent_parts)
    if low.endswith(".py"):
        if low.endswith("_test.py"):
            return True
        if low.startswith("test_"):
            return has_test_parent or not has_source_parent
        return False
    if _JS_TEST_RE.match(name):
        return True
    if low.endswith("_test.go"):
        return True
    if low.endswith("_test.rs"):
        return True
    if low.endswith(".rs") and has_test_parent:
        return True
    if _CPP_TEST_SUFFIX_RE.match(name):
        return True
    if _CPP_TEST_PREFIX_RE.match(name):
        return has_test_parent or not has_source_parent
    return False


def _lang_family(lang: str) -> str:
    if lang in ("typescript", "javascript"):
        return "js"
    if lang in ("c", "cpp"):
        return "c"
    return lang


def _test_target_stem(rel_path: str) -> Optional[str]:
    """Derive the canonical source stem tested by `rel_path`, or None if non-conventional."""
    p = Path(rel_path)
    name = p.name
    low = name.lower()
    if low.endswith(".py"):
        if low.startswith("test_"):
            return p.stem[5:]
        if low.endswith("_test.py"):
            return p.stem[:-5]
        return None
    m_js = _JS_TEST_RE.match(name)
    if m_js:
        return m_js.group(1)
    if low.endswith("_test.go"):
        return p.stem[:-5]
    if low.endswith("_test.rs"):
        return p.stem[:-5]
    if low.endswith(".rs") and any(part in ("tests", "test") for part in p.parts[:-1]):
        stem = p.stem
        return stem[5:] if stem.startswith("test_") else stem
    m_cs = _CPP_TEST_SUFFIX_RE.match(name)
    if m_cs:
        return m_cs.group(1)
    m_cp = _CPP_TEST_PREFIX_RE.match(name)
    if m_cp:
        return m_cp.group(1)
    return None


def build_module_lookup(files_by_path: Dict[str, str]) -> Dict[str, Set[str]]:
    """Build deterministic module/import key -> set of file paths lookup across indexed files."""
    lookup: Dict[str, Set[str]] = {}

    def _add(key: str, path: str) -> None:
        if key:
            lookup.setdefault(key, set()).add(path)

    for rel, lang in files_by_path.items():
        p = Path(rel)
        if lang == "python":
            parts = list(p.parts)
            mod_parts = parts[:-1] if parts[-1] in ("__init__.py", "__init__.pyi") else (parts[:-1] + [p.stem])
            if mod_parts:
                for cand in _expand_module_part_lists(mod_parts):
                    _add(".".join(cand), rel)
        elif lang == "go":
            parent = p.parent.as_posix()
            if parent and parent != ".":
                _add(f"go:{parent}", rel)
                _add(f"go:{p.parent.name}", rel)
            else:
                _add("go:.", rel)
        elif lang == "rust":
            stem = p.stem
            parts = list(p.parts)
            if parts and parts[0] == "src":
                parts = parts[1:]
            if parts:
                mod_parts = parts[:-1] if stem in ("mod", "lib", "main") else (parts[:-1] + [stem])
                if mod_parts:
                    _add("rs:" + "::".join(mod_parts), rel)
                _add(f"rs:{stem}", rel)
        elif lang in ("c", "cpp"):
            _add(f"inc:{rel}", rel)
            _add(f"inc:{p.name}", rel)
    return lookup


def _resolve_ts_js_import(importer_path: str, spec: str, all_files: Dict[str, str]) -> List[str]:
    clean = spec.split("?", 1)[0].split("#", 1)[0].strip()
    if not clean:
        return []
    candidates: List[str] = []
    if clean.startswith("."):
        base_dir = Path(importer_path).parent
        norm_rel = os.path.normpath((base_dir / clean).as_posix()).replace("\\", "/")
        if norm_rel.startswith(".."):
            return []
        candidates.append(norm_rel)
        if Path(norm_rel).suffix in _JS_RESOLVE_EXTS:
            stem = norm_rel[: -len(Path(norm_rel).suffix)]
            for ext in _JS_RESOLVE_EXTS:
                candidates.append(stem + ext)
        else:
            for ext in _JS_RESOLVE_EXTS:
                candidates.append(norm_rel + ext)
                candidates.append(f"{norm_rel}/index{ext}")
        return [c for c in dict.fromkeys(candidates) if c in all_files]

    # Package-local alias like @/utils/foo or src/utils/foo
    stripped = clean[2:] if clean.startswith("@/") else clean
    if "/" not in stripped:
        return []
    suffixes = tuple(f"/{stripped}{ext}" for ext in ("", *_JS_RESOLVE_EXTS))
    exact_matches = [
        fp for fp, flang in all_files.items()
        if flang in ("typescript", "javascript")
        and (fp == stripped or f"/{fp}".endswith(suffixes))
    ]
    return exact_matches


def resolve_import_targets(
    importer_path: str,
    importer_lang: str,
    imported_module: str,
    imported_name: str,
    module_lookup: Dict[str, Set[str]],
    all_files: Dict[str, str],
) -> Set[str]:
    """Resolve a single import edge to matching indexed workspace file paths."""
    targets: Set[str] = set()
    if not imported_module:
        return targets

    if importer_lang == "python":
        if imported_name and imported_name != "*":
            targets.update(module_lookup.get(f"{imported_module}.{imported_name}", ()))
        targets.update(module_lookup.get(imported_module, ()))
    elif importer_lang in ("typescript", "javascript"):
        targets.update(_resolve_ts_js_import(importer_path, imported_module, all_files))
    elif importer_lang == "rust":
        cleaned = imported_module.strip()
        for prefix in ("crate::", "self::", "super::"):
            if cleaned.startswith(prefix):
                cleaned = cleaned[len(prefix):]
        segs = [s for s in cleaned.split("::") if s]
        for end in range(len(segs), 0, -1):
            key = "rs:" + "::".join(segs[:end])
            if key in module_lookup:
                targets.update(module_lookup[key])
                break
        if not targets and segs:
            targets.update(module_lookup.get(f"rs:{segs[0]}", ()))
    elif importer_lang == "go":
        parts = [seg for seg in imported_module.strip().split("/") if seg]
        for start in range(len(parts)):
            sub = "/".join(parts[start:])
            if f"go:{sub}" in module_lookup:
                targets.update(module_lookup[f"go:{sub}"])
                break
    elif importer_lang in ("c", "cpp"):
        norm_inc = imported_module.replace("\\", "/").lstrip("./")
        rel_inc = os.path.normpath((Path(importer_path).parent / norm_inc).as_posix()).replace("\\", "/")
        for cand_key in (f"inc:{rel_inc}", f"inc:{norm_inc}", f"inc:{Path(norm_inc).name}"):
            matched_hdrs = module_lookup.get(cand_key)
            if matched_hdrs:
                targets.update(matched_hdrs)
                for hdr in matched_hdrs:
                    hp = Path(hdr)
                    for impl_ext in (".c", ".cpp", ".cc", ".cxx"):
                        companion = hp.with_suffix(impl_ext).as_posix()
                        if companion in all_files:
                            targets.add(companion)
                break

    targets.discard(importer_path)
    return targets


def _rebuild_test_map(conn: sqlite3.Connection) -> int:
    """Deterministically rebuild `test_map` from indexed `files` and `imports`."""
    file_rows = conn.execute("SELECT path, lang FROM files").fetchall()
    all_files: Dict[str, str] = {str(r[0]): str(r[1]) for r in file_rows}
    if not all_files:
        conn.execute("DELETE FROM test_map")
        return 0

    test_files: Set[str] = {fp for fp in all_files if is_code_test_file(fp)}
    source_files: Dict[str, str] = {fp: lg for fp, lg in all_files.items() if fp not in test_files}
    module_lookup = build_module_lookup(all_files)

    relations: Dict[Tuple[str, str], Set[str]] = {}

    def _link(src: str, tst: str, rel_kind: str) -> None:
        if src == tst or src not in source_files or tst not in test_files:
            return
        relations.setdefault((src, tst), set()).add(rel_kind)

    # 1. Import-graph links
    imp_rows = conn.execute("SELECT file_path, imported_module, imported_name FROM imports").fetchall()
    for file_path, imp_mod, imp_name in imp_rows:
        fp = str(file_path)
        if fp not in test_files:
            continue
        lang = all_files.get(fp, "")
        for target in resolve_import_targets(fp, lang, str(imp_mod), str(imp_name), module_lookup, all_files):
            if target in source_files:
                _link(target, fp, "import")

    # 2. Go same-package convention (foo_test.go tests sibling *.go in same dir)
    go_sources_by_dir: Dict[str, List[str]] = {}
    for sp, sl in source_files.items():
        if sl == "go":
            go_sources_by_dir.setdefault(Path(sp).parent.as_posix(), []).append(sp)
    for tf in test_files:
        if all_files.get(tf) == "go":
            for sp in go_sources_by_dir.get(Path(tf).parent.as_posix(), ()):
                _link(sp, tf, "filename")

    # 3. Filename convention links (foo.py <-> test_foo.py, foo.ts <-> foo.test.ts/foo.spec.ts, etc.)
    sources_by_family_stem: Dict[Tuple[str, str], List[str]] = {}
    for sp, sl in source_files.items():
        stem = Path(sp).stem
        if stem in ("__init__", "index", "mod", "main"):
            continue
        sources_by_family_stem.setdefault((_lang_family(sl), stem.lower()), []).append(sp)

    for tf in sorted(test_files):
        t_lang = all_files.get(tf, "")
        stem = _test_target_stem(tf)
        if not stem:
            continue
        candidates = sources_by_family_stem.get((_lang_family(t_lang), stem.lower()), ())
        if not candidates:
            continue
        tf_parent = Path(tf).parent.as_posix()
        same_dir = [c for c in candidates if Path(c).parent.as_posix() == tf_parent]
        if same_dir:
            for c in same_dir:
                _link(c, tf, "filename")
        else:
            for c in candidates:
                _link(c, tf, "filename")

    rows = [
        (src, tst, "+".join(sorted(kinds)))
        for (src, tst), kinds in sorted(relations.items())
    ]
    conn.execute("DELETE FROM test_map")
    if rows:
        conn.executemany(
            "INSERT INTO test_map(source_path, test_path, relation) VALUES (?, ?, ?)",
            rows,
        )
    return len(rows)


def open_code_index(
    repo_root: Path | str,
    *,
    db_path: Optional[Path | str] = None,
    read_only: bool = False,
) -> sqlite3.Connection:
    """Open `.agyis/code_index.db` in WAL mode and ensure schema is initialized."""
    target_db = Path(db_path).resolve() if db_path is not None else default_db_path(repo_root)
    conn = get_db_connection(target_db, timeout=15.0, row_factory=True, read_only=read_only, wal_mode=True)
    try:
        if not read_only:
            needs_init = True
            try:
                row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
                if row is not None and str(row[0]) == SCHEMA_VERSION:
                    needs_init = False
            except sqlite3.OperationalError:
                needs_init = True
            if needs_init:
                conn.executescript(SCHEMA_SQL)
                conn.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                    ("schema_version", SCHEMA_VERSION),
                )
                conn.commit()
    except BaseException:
        conn.close()
        raise
    return conn


def _delete_file_records(conn: sqlite3.Connection, rel_paths: Sequence[str]) -> None:
    """Explicitly delete symbols, imports, and file rows so FTS5 delete triggers fire cleanly."""
    if not rel_paths:
        return
    params = [(p,) for p in rel_paths]
    conn.executemany("DELETE FROM symbols WHERE file_path = ?", params)
    conn.executemany("DELETE FROM imports WHERE file_path = ?", params)
    conn.executemany("DELETE FROM files WHERE path = ?", params)


def refresh_index(
    repo_root: Path | str,
    *,
    db_path: Optional[Path | str] = None,
    force_rebuild: bool = False,
) -> Dict[str, Any]:
    """
    Lazily create or incrementally refresh `.agyis/code_index.db`.

    Uses `(mtime_ns, size_bytes)` stat checks for `<25ms` warm refreshes, prunes
    deleted files, updates FTS5 via SQLite triggers, and rebuilds `test_map`.
    """
    start_t = time.perf_counter()
    root = Path(repo_root).resolve()
    target_db = Path(db_path).resolve() if db_path is not None else default_db_path(root)

    conn = open_code_index(root, db_path=target_db, read_only=False)
    try:
        discovered = discover_indexable_files(root)
        current_stats: Dict[str, Tuple[Path, int, int]] = {}
        for rel, abs_path in discovered:
            try:
                st = os.stat(abs_path)
            except OSError:
                continue
            current_stats[rel] = (abs_path, st.st_mtime_ns, st.st_size)

        if force_rebuild:
            existing: Dict[str, Tuple[int, int]] = {}
            with conn:
                conn.execute("DELETE FROM symbols")
                conn.execute("DELETE FROM imports")
                conn.execute("DELETE FROM test_map")
                conn.execute("DELETE FROM files")
        else:
            existing = {
                str(r[0]): (int(r[1]), int(r[2]))
                for r in conn.execute("SELECT path, mtime_ns, size_bytes FROM files").fetchall()
            }

        to_delete = sorted(p for p in existing if p not in current_stats)
        to_index: List[Tuple[str, Path, int, int]] = []
        unchanged = 0
        for rel, (abs_path, mtime_ns, size_bytes) in current_stats.items():
            prev = existing.get(rel)
            if prev is not None and prev == (mtime_ns, size_bytes):
                unchanged += 1
                continue
            to_index.append((rel, abs_path, mtime_ns, size_bytes))

        if not to_delete and not to_index and not force_rebuild:
            elapsed_ms = (time.perf_counter() - start_t) * 1000.0
            return {
                "db_path": str(target_db),
                "indexed": 0,
                "deleted": 0,
                "unchanged": unchanged,
                "total_files": len(current_stats),
                "rebuilt": False,
                "elapsed_ms": round(elapsed_ms, 2),
            }

        parsed_batch = []
        for rel, abs_path, mtime_ns, size_bytes in to_index:
            try:
                parsed = parse_file(abs_path, rel)
            except OSError:
                continue
            parsed_batch.append((rel, mtime_ns, size_bytes, parsed))

        modified_paths = [item[0] for item in parsed_batch]
        with conn:
            _delete_file_records(conn, [*to_delete, *modified_paths])
            file_rows = [
                (rel, parsed.lang, mtime_ns, size_bytes, parsed.line_count, parsed.sha256)
                for rel, mtime_ns, size_bytes, parsed in parsed_batch
            ]
            if file_rows:
                conn.executemany(
                    "INSERT INTO files(path, lang, mtime_ns, size_bytes, line_count, sha256) VALUES (?, ?, ?, ?, ?, ?)",
                    file_rows,
                )

            sym_rows = [
                (rel, sym.name, sym.qualified_name, sym.kind, sym.start_line, sym.end_line, sym.signature, sym.doc_summary)
                for rel, _, _, parsed in parsed_batch
                for sym in parsed.symbols
            ]
            if sym_rows:
                conn.executemany(
                    "INSERT INTO symbols(file_path, name, qualified_name, kind, start_line, end_line, signature, doc_summary) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    sym_rows,
                )

            imp_rows = [
                (rel, imp.imported_module, imp.imported_name, imp.line_no)
                for rel, _, _, parsed in parsed_batch
                for imp in parsed.imports
            ]
            if imp_rows:
                conn.executemany(
                    "INSERT INTO imports(file_path, imported_module, imported_name, line_no) VALUES (?, ?, ?, ?)",
                    imp_rows,
                )

            test_map_count = _rebuild_test_map(conn)
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                ("last_refresh_ns", str(time.time_ns())),
            )

        elapsed_ms = (time.perf_counter() - start_t) * 1000.0
        return {
            "db_path": str(target_db),
            "indexed": len(parsed_batch),
            "deleted": len(to_delete),
            "unchanged": unchanged,
            "total_files": len(current_stats),
            "test_map_edges": test_map_count,
            "rebuilt": force_rebuild,
            "elapsed_ms": round(elapsed_ms, 2),
        }
    finally:
        conn.close()


def rebuild_index(repo_root: Path | str, *, db_path: Optional[Path | str] = None) -> Dict[str, Any]:
    """Force a clean full rebuild of `.agyis/code_index.db`."""
    return refresh_index(repo_root, db_path=db_path, force_rebuild=True)


__all__ = [
    "SCHEMA_SQL",
    "SCHEMA_VERSION",
    "SKIP_DIRS",
    "build_module_lookup",
    "default_db_path",
    "discover_indexable_files",
    "is_code_test_file",
    "open_code_index",
    "rebuild_index",
    "refresh_index",
    "resolve_import_targets",
]
