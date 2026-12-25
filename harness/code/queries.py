# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Query Engine for `agyis code` (`outline`, `symbol`, `refs`, `impacted`).

All queries return structured dictionaries compatible with the flat
`{v: 1, items: [...], truncated: bool, total: int}` CLI JSON contract.
"""

from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from harness.code.index import (
    SKIP_DIRS,
    build_module_lookup,
    default_db_path,
    discover_indexable_files,
    is_code_test_file,
    open_code_index,
    refresh_index,
    resolve_import_targets,
)
from harness.code.parsers import detect_language, parse_file
from harness.discovery_git import get_git_modified_files
from harness.utils.git import run_git_stdout

_MAX_REF_LINE_LEN = 240
_MAX_PY_REF_FILE_BYTES = 2 * 1024 * 1024
_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")


def _normalize_rel_path(repo_root: Path, file_path: str | Path) -> Tuple[Path, str]:
    root = Path(repo_root).resolve()
    raw = Path(file_path)
    target = raw.resolve() if raw.is_absolute() else (root / raw).resolve()
    try:
        rel = target.relative_to(root).as_posix()
    except ValueError:
        rel = target.as_posix()
    return target, rel


def _assign_outline_depths(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Compute nesting depth for each symbol based on enclosing symbol spans."""
    stack: List[int] = []
    out: List[Dict[str, Any]] = []
    for item in rows:
        s_line = int(item["start_line"])
        e_line = int(item["end_line"])
        while stack and s_line > stack[-1]:
            stack.pop()
        enriched = dict(item)
        enriched["depth"] = len(stack)
        out.append(enriched)
        if e_line >= s_line and item["kind"] in ("class", "struct", "interface", "enum", "trait", "mod", "function", "method"):
            stack.append(e_line)
    return out


def query_outline(
    repo_root: Path | str,
    file_path: str | Path,
    *,
    db_path: Optional[Path | str] = None,
    refresh: bool = True,
) -> Dict[str, Any]:
    """Return hierarchical symbol outline with `[Lstart-Lend]` spans & signatures for `file_path`."""
    root = Path(repo_root).resolve()
    target, rel = _normalize_rel_path(root, file_path)
    if not target.is_file():
        raise FileNotFoundError(f"File not found: {rel}")

    target_db = Path(db_path).resolve() if db_path is not None else default_db_path(root)
    if refresh or not target_db.is_file():
        refresh_index(root, db_path=target_db)

    conn = open_code_index(root, db_path=target_db, read_only=False)
    try:
        file_row = conn.execute(
            "SELECT path, lang, line_count FROM files WHERE path = ?",
            (rel,),
        ).fetchone()
        if file_row is not None:
            sym_rows = conn.execute(
                "SELECT name, qualified_name, kind, start_line, end_line, signature, doc_summary "
                "FROM symbols WHERE file_path = ? ORDER BY start_line ASC, id ASC",
                (rel,),
            ).fetchall()
            raw_items = [
                {
                    "file_path": rel,
                    "name": str(r[0]),
                    "qualified_name": str(r[1]),
                    "kind": str(r[2]),
                    "start_line": int(r[3]),
                    "end_line": int(r[4]),
                    "signature": str(r[5]),
                    "doc_summary": str(r[6]),
                }
                for r in sym_rows
            ]
            lang = str(file_row[1])
            line_count = int(file_row[2])
        else:
            parsed = parse_file(target, rel)
            lang = parsed.lang
            line_count = parsed.line_count
            raw_items = [
                {
                    "file_path": rel,
                    "name": sym.name,
                    "qualified_name": sym.qualified_name,
                    "kind": sym.kind,
                    "start_line": sym.start_line,
                    "end_line": sym.end_line,
                    "signature": sym.signature,
                    "doc_summary": sym.doc_summary,
                }
                for sym in parsed.symbols
            ]
    finally:
        conn.close()

    items = _assign_outline_depths(raw_items)
    return {
        "v": 1,
        "file_path": rel,
        "lang": lang,
        "line_count": line_count,
        "items": items,
        "truncated": False,
        "total": len(items),
    }


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _build_fts_query(raw_query: str) -> str:
    tokens = _FTS_TOKEN_RE.findall(raw_query)
    if not tokens:
        return ""
    return " AND ".join(f'"{tok}"*' for tok in tokens[:12])


def _row_to_symbol_item(row: sqlite3.Row, match_type: str) -> Dict[str, Any]:
    return {
        "id": int(row[0]),
        "file_path": str(row[1]),
        "name": str(row[2]),
        "qualified_name": str(row[3]),
        "kind": str(row[4]),
        "start_line": int(row[5]),
        "end_line": int(row[6]),
        "signature": str(row[7]),
        "doc_summary": str(row[8]),
        "match_type": match_type,
    }


def query_symbol(
    repo_root: Path | str,
    query: str,
    *,
    kind: Optional[str] = None,
    limit: int = 50,
    db_path: Optional[Path | str] = None,
    refresh: bool = True,
) -> Dict[str, Any]:
    """Lookup symbols via ranked Exact -> Prefix -> FTS5 search (`<10ms` warm)."""
    root = Path(repo_root).resolve()
    needle = query.strip()
    bounded_limit = max(1, min(int(limit), 500))
    if not needle:
        return {"v": 1, "query": needle, "items": [], "truncated": False, "total": 0}

    target_db = Path(db_path).resolve() if db_path is not None else default_db_path(root)
    if refresh or not target_db.is_file():
        refresh_index(root, db_path=target_db)

    conn = open_code_index(root, db_path=target_db, read_only=False)
    try:
        collected: List[Dict[str, Any]] = []
        seen_ids: Set[int] = set()
        kind_clause = " AND s.kind = ?" if kind else ""
        kind_params: Tuple[Any, ...] = (kind,) if kind else ()
        cols = "s.id, s.file_path, s.name, s.qualified_name, s.kind, s.start_line, s.end_line, s.signature, s.doc_summary"

        def _ingest(rows: Sequence[sqlite3.Row], mtype: str) -> None:
            for r in rows:
                sid = int(r[0])
                if sid not in seen_ids:
                    seen_ids.add(sid)
                    collected.append(_row_to_symbol_item(r, mtype))

        # 1. Exact match (case-sensitive then case-insensitive)
        exact_rows = conn.execute(
            f"SELECT {cols} FROM symbols s WHERE (s.name = ? OR s.qualified_name = ?){kind_clause} "
            "ORDER BY s.file_path, s.start_line LIMIT 200",
            (needle, needle, *kind_params),
        ).fetchall()
        _ingest(exact_rows, "exact")

        # 2. Prefix match (case-insensitive index range scan)
        needle_lo = needle.lower()
        last_cp = ord(needle_lo[-1])
        if last_cp < 0x10FFFF:
            prefix_hi = needle_lo[:-1] + chr(last_cp + 1)
            prefix_rows = conn.execute(
                f"SELECT {cols} FROM symbols s "
                f"WHERE ((s.name COLLATE NOCASE >= ? AND s.name COLLATE NOCASE < ?) "
                f"OR (s.qualified_name COLLATE NOCASE >= ? AND s.qualified_name COLLATE NOCASE < ?)){kind_clause} "
                "ORDER BY length(s.name), s.file_path, s.start_line LIMIT 200",
                (needle_lo, prefix_hi, needle_lo, prefix_hi, *kind_params),
            ).fetchall()
            _ingest(prefix_rows, "prefix")

        # 3. FTS5 ranked search
        fts_expr = _build_fts_query(needle)
        if fts_expr:
            try:
                fts_rows = conn.execute(
                    f"SELECT {cols} FROM symbols_fts f JOIN symbols s ON s.id = f.rowid "
                    f"WHERE symbols_fts MATCH ?{kind_clause} ORDER BY bm25(symbols_fts), s.file_path, s.start_line LIMIT 250",
                    (fts_expr, *kind_params),
                ).fetchall()
                _ingest(fts_rows, "fts5")
            except sqlite3.OperationalError:
                esc = _escape_like(needle)
                like_rows = conn.execute(
                    f"SELECT {cols} FROM symbols s "
                    f"WHERE (s.name LIKE ? ESCAPE '\\' OR s.qualified_name LIKE ? ESCAPE '\\' OR s.signature LIKE ? ESCAPE '\\')"
                    f"{kind_clause} ORDER BY s.file_path, s.start_line LIMIT 200",
                    (f"%{esc}%", f"%{esc}%", f"%{esc}%", *kind_params),
                ).fetchall()
                _ingest(like_rows, "substring")
    finally:
        conn.close()

    total = len(collected)
    items = collected[:bounded_limit]
    return {
        "v": 1,
        "query": needle,
        "kind": kind,
        "items": items,
        "truncated": total > len(items),
        "total": total,
    }


def _refs_via_rg(root: Path, rg_bin: str, symbol: str, limit: int) -> Optional[Dict[str, Any]]:
    cmd = [
        rg_bin,
        "--json",
        "--fixed-strings",
        "--word-regexp",
        "--no-heading",
    ]
    for skip in sorted(SKIP_DIRS):
        cmd.extend(["--glob", f"!{skip}/**", "--glob", f"!**/{skip}/**"])
    cmd.extend(["--", symbol, "."])

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=5.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    if proc.returncode not in (0, 1):
        return None

    items: List[Dict[str, Any]] = []
    total = 0
    for raw_line in proc.stdout.splitlines():
        if not raw_line.strip():
            continue
        try:
            evt = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if evt.get("type") != "match":
            continue
        data = evt.get("data") or {}
        path_txt = str((data.get("path") or {}).get("text") or "").replace("\\", "/")
        if path_txt.startswith("./"):
            path_txt = path_txt[2:]
        line_no = int(data.get("line_number") or 0)
        line_txt = str((data.get("lines") or {}).get("text") or "").rstrip("\r\n")
        if len(line_txt) > _MAX_REF_LINE_LEN:
            line_txt = line_txt[: _MAX_REF_LINE_LEN - 3] + "..."
        submatches = data.get("submatches") or []
        col = int(submatches[0].get("start", 0)) + 1 if submatches and isinstance(submatches[0], dict) else 1
        total += 1
        if len(items) < limit:
            items.append({
                "file_path": path_txt,
                "line": line_no,
                "col": col,
                "text": line_txt,
            })

    return {
        "v": 1,
        "symbol": symbol,
        "engine": "rg",
        "items": items,
        "truncated": total > len(items),
        "total": total,
    }


def _refs_via_python(root: Path, symbol: str, limit: int) -> Dict[str, Any]:
    use_word = bool(re.match(r"^[A-Za-z0-9_]+$", symbol))
    pattern = re.compile(rf"\b{re.escape(symbol)}\b" if use_word else re.escape(symbol))
    items: List[Dict[str, Any]] = []
    total = 0

    for rel, abs_path in discover_indexable_files(root):
        try:
            st = os.stat(abs_path)
            if st.st_size > _MAX_PY_REF_FILE_BYTES:
                continue
            content = abs_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for idx, line in enumerate(content.splitlines(), start=1):
            m = pattern.search(line)
            if not m:
                continue
            total += 1
            if len(items) < limit:
                txt = line if len(line) <= _MAX_REF_LINE_LEN else (line[: _MAX_REF_LINE_LEN - 3] + "...")
                items.append({
                    "file_path": rel,
                    "line": idx,
                    "col": m.start() + 1,
                    "text": txt,
                })

    return {
        "v": 1,
        "symbol": symbol,
        "engine": "python",
        "items": items,
        "truncated": total > len(items),
        "total": total,
    }


def query_refs(
    repo_root: Path | str,
    symbol: str,
    *,
    limit: int = 100,
    use_rg: bool = True,
) -> Dict[str, Any]:
    """Search symbol references via opportunistic `rg --json` with pure-Python fallback."""
    root = Path(repo_root).resolve()
    needle = symbol.strip()
    bounded_limit = max(1, min(int(limit), 500))
    if not needle:
        return {"v": 1, "symbol": needle, "engine": "none", "items": [], "truncated": False, "total": 0}

    if use_rg:
        rg_bin = shutil.which("rg")
        if rg_bin:
            rg_res = _refs_via_rg(root, rg_bin, needle, bounded_limit)
            if rg_res is not None:
                return rg_res

    return _refs_via_python(root, needle, bounded_limit)


def _collect_changed_files(root: Path, git_ref: Optional[str], files: Optional[Sequence[str]]) -> List[str]:
    if files is not None:
        normalized: List[str] = []
        seen: Set[str] = set()
        for raw in files:
            item = str(raw or "").strip().replace("\\", "/")
            while item.startswith("./"):
                item = item[2:]
            if not item:
                continue
            p = Path(item)
            if p.is_absolute():
                try:
                    item = p.resolve().relative_to(root).as_posix()
                except ValueError:
                    item = p.resolve().as_posix()
            if item not in seen:
                seen.add(item)
                normalized.append(item)
        return sorted(normalized)

    if git_ref and ".." in git_ref:
        out = run_git_stdout(["diff", "--name-only", git_ref], cwd=root, strip=False)
        raw_changed = (
            sorted({ln.strip().replace("\\", "/") for ln in out.splitlines() if ln.strip()})
            if out is not None
            else []
        )
    else:
        raw_changed = get_git_modified_files(cwd=root, branch=git_ref)

    return [
        rel
        for rel in raw_changed
        if not any(part in SKIP_DIRS for part in Path(rel).parts[:-1])
    ]


def query_impacted(
    repo_root: Path | str,
    *,
    git_ref: Optional[str] = None,
    files: Optional[Sequence[str]] = None,
    max_depth: int = 3,
    db_path: Optional[Path | str] = None,
    refresh: bool = True,
) -> Dict[str, Any]:
    """
    Map changed files from `git diff` (or explicit `files`) through `imports` + `test_map`
    to affected source modules and test files.
    """
    root = Path(repo_root).resolve()
    changed = _collect_changed_files(root, git_ref, files)
    if not changed:
        return {
            "v": 1,
            "git_ref": git_ref,
            "changed_files": [],
            "affected_sources": [],
            "affected_tests": [],
            "items": [],
            "truncated": False,
            "total": 0,
        }

    target_db = Path(db_path).resolve() if db_path is not None else default_db_path(root)
    if refresh or not target_db.is_file():
        refresh_index(root, db_path=target_db)

    conn = open_code_index(root, db_path=target_db, read_only=False)
    try:
        all_files: Dict[str, str] = {
            str(r[0]): str(r[1])
            for r in conn.execute("SELECT path, lang FROM files").fetchall()
        }
        module_lookup = build_module_lookup(all_files)

        reverse_importers: Dict[str, Set[str]] = {}
        for fp, imp_mod, imp_name in conn.execute(
            "SELECT file_path, imported_module, imported_name FROM imports"
        ).fetchall():
            importer = str(fp)
            importer_lang = all_files.get(importer) or detect_language(importer) or ""
            for target in resolve_import_targets(
                importer, importer_lang, str(imp_mod), str(imp_name), module_lookup, all_files
            ):
                reverse_importers.setdefault(target, set()).add(importer)

        tests_by_source: Dict[str, List[Tuple[str, str]]] = {}
        for src_p, tst_p, rel_kind in conn.execute(
            "SELECT source_path, test_path, relation FROM test_map"
        ).fetchall():
            tests_by_source.setdefault(str(src_p), []).append((str(tst_p), str(rel_kind)))
    finally:
        conn.close()

    depth_cap = max(0, min(int(max_depth), 10))
    source_depth: Dict[str, int] = {}
    test_reasons: Dict[str, Tuple[str, int]] = {}
    queue: deque[Tuple[str, int]] = deque()

    for cf in changed:
        if is_code_test_file(cf):
            if (root / cf).is_file():
                test_reasons[cf] = ("modified_test", 0)
        else:
            source_depth[cf] = 0
            queue.append((cf, 0))

    while queue:
        curr, depth = queue.popleft()
        for tst_path, rel_kind in tests_by_source.get(curr, ()):
            if (root / tst_path).is_file() and tst_path not in test_reasons:
                test_reasons[tst_path] = (rel_kind, depth)
        if depth >= depth_cap:
            continue
        for importer in sorted(reverse_importers.get(curr, ())):
            if is_code_test_file(importer):
                if (root / importer).is_file() and importer not in test_reasons:
                    test_reasons[importer] = ("import", depth + 1)
            elif importer not in source_depth:
                source_depth[importer] = depth + 1
                queue.append((importer, depth + 1))

    affected_sources = sorted(source_depth.keys())
    affected_tests = sorted(test_reasons.keys())

    items: List[Dict[str, Any]] = []
    for sp in affected_sources:
        d = source_depth[sp]
        items.append({
            "path": sp,
            "role": "source",
            "reason": "changed" if d == 0 else "reverse_import",
            "depth": d,
        })
    for tp in affected_tests:
        reason, d = test_reasons[tp]
        items.append({
            "path": tp,
            "role": "test",
            "reason": reason,
            "depth": d,
        })

    return {
        "v": 1,
        "git_ref": git_ref,
        "changed_files": changed,
        "affected_sources": affected_sources,
        "affected_tests": affected_tests,
        "items": items,
        "truncated": False,
        "total": len(items),
    }


__all__ = [
    "default_db_path",
    "query_impacted",
    "query_outline",
    "query_refs",
    "query_symbol",
]
