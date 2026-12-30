# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Headless Ghidra-to-SQLite Symbol Synchronization (ADR-028, PSL-RE-001).
Exports functions, RTTI vtables, bounded xrefs, and strings from a
pre-analyzed Ghidra project into `.dirtyroom/symbols/dirtyroom.db`.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import importlib.resources
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

from harness.re.knowledge import ensure_schema_v2
from harness.re.registry import resolve_nondot_ghidra_dir
from harness.re.scaffold import (
    get_dirtyroom_db,
    get_dirtyroom_root,
    init_dirtyroom_db,
    resolve_binary_path,
)


def ensure_re_schema_v2(conn: sqlite3.Connection) -> None:
    """Delegates schema v2 upgrade (xrefs + overlay tables) to knowledge.ensure_schema_v2."""
    ensure_schema_v2(conn)


def load_export_script_source() -> str:
    """Loads externalized Ghidra Jython/Python-compatible export_symbols.py source."""
    return importlib.resources.files("harness.re.assets").joinpath("export_symbols.py").read_text(encoding="utf-8")


def _table_columns(conn: sqlite3.Connection, table_name: str) -> Set[str]:
    try:
        return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}
    except sqlite3.Error:
        return set()


def _upsert_binary_row(conn: sqlite3.Connection, b_name: str) -> int:
    """Returns binary_id for b_name, preserving existing metadata on conflict."""
    row = conn.execute("SELECT id FROM binaries WHERE name = ?", (b_name,)).fetchone()
    if row is not None:
        return int(row[0])
    now_iso = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO binaries (name, sha256, file_size, architecture, format, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (b_name, "", 0, "", "", now_iso),
    )
    row = conn.execute("SELECT id FROM binaries WHERE name = ?", (b_name,)).fetchone()
    if row is None:
        raise RuntimeError(f"Failed to upsert binaries row for '{b_name}'")
    return int(row[0])


def _prepare_function_rows(
    raw_funcs: Any,
    binary_id: int,
    now_iso: str,
) -> List[Tuple[int, str, int, int, str, int, str]]:
    rows: List[Tuple[int, str, int, int, str, int, str]] = []
    seen: Set[Tuple[int, str]] = set()
    if not isinstance(raw_funcs, list):
        return rows
    for entry in raw_funcs:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name or entry.get("address") is None:
            continue
        addr = int(entry["address"])
        key = (addr, name)
        if key in seen:
            continue
        seen.add(key)
        size = int(entry.get("size") or 0)
        sig = str(entry.get("signature") or "")
        is_exp = 1 if entry.get("is_exported") else 0
        rows.append((binary_id, name, addr, size, sig, is_exp, now_iso))
    return rows


def _prepare_rtti_rows(
    raw_rtti: Any,
    binary_id: int,
    rtti_cols: Set[str],
) -> Tuple[Optional[str], List[Tuple[Any, ...]]]:
    """Builds INSERT SQL + deduplicated rows for Schema A (vtable_addr) or B (vtable_address)."""
    if not isinstance(raw_rtti, list) or not raw_rtti:
        return None, []
    is_schema_a = "vtable_addr" in rtti_cols and "vtable_address" not in rtti_cols
    name_col = "class_name" if ("class_name" in rtti_cols and "name" not in rtti_cols) else "name"
    vt_col = "vtable_addr" if is_schema_a else "vtable_address"
    has_bases = "base_classes" in rtti_cols
    cols = ["binary_id", name_col, vt_col]
    if has_bases:
        cols.append("base_classes")
    placeholders = ", ".join("?" for _ in cols)
    sql = f"INSERT INTO rtti_classes ({', '.join(cols)}) VALUES ({placeholders})"

    rows: List[Tuple[Any, ...]] = []
    seen: Set[Tuple[int, Optional[int]]] = set()
    seen_name_addr: Set[Tuple[str, Optional[int]]] = set()
    for entry in raw_rtti:
        if not isinstance(entry, dict):
            continue
        cls_name = str(entry.get("name") or entry.get("class_name") or "").strip()
        if not cls_name:
            continue
        vt_raw = entry.get("vtable_address")
        if vt_raw is None:
            vt_raw = entry.get("vtable_addr")
        vt_val = int(vt_raw) if vt_raw is not None else None
        na_key = (cls_name, vt_val)
        if na_key in seen_name_addr:
            continue
        seen_name_addr.add(na_key)
        # Guard against uq_rtti_bin_vtable on (binary_id, vt_col) if present.
        if vt_val is not None and (binary_id, vt_val) in seen:
            continue
        if vt_val is not None:
            seen.add((binary_id, vt_val))
        row_vals: List[Any] = [binary_id, cls_name, vt_val]
        if has_bases:
            bases = entry.get("base_classes", "[]")
            row_vals.append(bases if isinstance(bases, str) else json.dumps(bases))
        rows.append(tuple(row_vals))
    return sql, rows


def _prepare_xref_rows(raw_xrefs: Any, binary_id: int) -> List[Tuple[int, int, int, str]]:
    rows: List[Tuple[int, int, int, str]] = []
    seen: Set[Tuple[int, int, str]] = set()
    if not isinstance(raw_xrefs, list):
        return rows
    for entry in raw_xrefs:
        if not isinstance(entry, dict):
            continue
        if entry.get("from_addr") is None or entry.get("to_addr") is None:
            continue
        from_addr = int(entry["from_addr"])
        to_addr = int(entry["to_addr"])
        xref_type = str(entry.get("xref_type") or "unknown")
        key = (from_addr, to_addr, xref_type)
        if key in seen:
            continue
        seen.add(key)
        rows.append((binary_id, from_addr, to_addr, xref_type))
    return rows


def _prepare_string_rows(raw_strings: Any, binary_id: int) -> List[Tuple[int, str, Optional[int], int, str]]:
    rows: List[Tuple[int, str, Optional[int], int, str]] = []
    seen: Set[Tuple[Optional[int], str]] = set()
    if not isinstance(raw_strings, list):
        return rows
    for entry in raw_strings:
        if not isinstance(entry, dict):
            continue
        val = entry.get("value")
        if val is None:
            continue
        val_str = str(val)
        if not val_str:
            continue
        addr = int(entry["address"]) if entry.get("address") is not None else None
        key = (addr, val_str)
        if key in seen:
            continue
        seen.add(key)
        length = int(entry.get("length") if entry.get("length") is not None else len(val_str))
        enc = str(entry.get("encoding") or "utf-8")
        rows.append((binary_id, val_str, addr, length, enc))
    return rows


def import_ghidra_export_json(
    export_path: Path,
    db_conn: sqlite3.Connection,
    *,
    binary_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Atomically imports a Ghidra export_symbols.py JSON file into dirtyroom.db."""
    path = Path(export_path)
    if not path.is_file():
        return {"success": False, "error": f"Export JSON not found: {path}"}

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"success": False, "error": f"Failed to parse export JSON '{path}': {exc}"}

    if not isinstance(payload, dict):
        return {"success": False, "error": "Export JSON root must be an object."}

    b_name = (binary_name or str(payload.get("binary_name") or "")).strip()
    if not b_name:
        return {"success": False, "error": "binary_name missing in export JSON and arguments."}

    ensure_re_schema_v2(db_conn)
    rtti_cols = _table_columns(db_conn, "rtti_classes")
    now_iso = datetime.now(timezone.utc).isoformat()

    funcs_rows = _prepare_function_rows(payload.get("functions"), 0, now_iso)
    rtti_sql, rtti_rows = _prepare_rtti_rows(payload.get("rtti_classes"), 0, rtti_cols)
    xref_rows = _prepare_xref_rows(payload.get("xrefs"), 0)
    str_rows = _prepare_string_rows(payload.get("strings"), 0)

    with db_conn:
        binary_id = _upsert_binary_row(db_conn, b_name)

        db_conn.execute("DELETE FROM functions WHERE binary_id = ?", (binary_id,))
        if funcs_rows:
            bound_funcs = [(binary_id,) + r[1:] for r in funcs_rows]
            db_conn.executemany(
                "INSERT INTO functions (binary_id, name, address, size, signature, is_exported, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                bound_funcs,
            )

        db_conn.execute("DELETE FROM rtti_classes WHERE binary_id = ?", (binary_id,))
        if rtti_sql and rtti_rows:
            bound_rtti = [(binary_id,) + r[1:] for r in rtti_rows]
            db_conn.executemany(rtti_sql, bound_rtti)

        db_conn.execute("DELETE FROM xrefs WHERE binary_id = ?", (binary_id,))
        if xref_rows:
            bound_xrefs = [(binary_id,) + r[1:] for r in xref_rows]
            db_conn.executemany(
                "INSERT INTO xrefs (binary_id, from_addr, to_addr, xref_type) "
                "VALUES (?, ?, ?, ?)",
                bound_xrefs,
            )

        if str_rows:
            db_conn.execute("DELETE FROM strings WHERE binary_id = ?", (binary_id,))
            bound_strs = [(binary_id,) + r[1:] for r in str_rows]
            db_conn.executemany(
                "INSERT INTO strings (binary_id, value, address, length, encoding) "
                "VALUES (?, ?, ?, ?, ?)",
                bound_strs,
            )

    return {
        "success": True,
        "binary": b_name,
        "binary_id": binary_id,
        "counts": {
            "functions": len(funcs_rows),
            "rtti_classes": len(rtti_rows),
            "xrefs": len(xref_rows),
            "strings": len(str_rows),
        },
    }


def _resolve_project_name(ghidra_dir: Path, project_name: Optional[str]) -> str:
    if project_name:
        return project_name
    env_proj = os.environ.get("REA_GHIDRA_PROJECT_NAME")
    if env_proj:
        return env_proj
    if ghidra_dir.is_dir():
        gprs = sorted(ghidra_dir.glob("*.gpr"))
        if len(gprs) == 1:
            return gprs[0].stem
    return "DirtyProject"


def _headless_cmd_prefix(headless: Path) -> List[str]:
    """Return executable argv prefix for analyzeHeadless across POSIX and Windows."""
    if sys.platform != "win32" or headless.suffix.lower() in (".exe", ".com", ".bat", ".cmd"):
        return [str(headless)]
    try:
        with open(headless, "rb") as fh:
            first_line = fh.readline(256).decode("utf-8", errors="ignore").strip()
    except OSError:
        return [str(headless)]
    if first_line.startswith("#!"):
        interp = first_line[2:].strip().lower()
        if "python" in interp:
            return [sys.executable, str(headless)]
        if "sh" in interp and (sh_bin := shutil.which("sh")):
            return [sh_bin, str(headless)]
    return [str(headless)]


def _find_ghidra_headless() -> Optional[Path]:
    """Discovers analyzeHeadless binary in PATH or standard installations."""
    names = ("analyzeHeadless.bat", "analyzeHeadless.cmd", "analyzeHeadless") if sys.platform == "win32" else ("analyzeHeadless",)
    for name in names:
        cand = shutil.which(name)
        if cand:
            return Path(cand).resolve()
    ghidra_home = os.environ.get("GHIDRA_INSTALL_DIR") or os.environ.get("GHIDRA_HOME")
    if ghidra_home:
        for name in names:
            p = Path(ghidra_home) / "support" / name
            if p.is_file() and (sys.platform == "win32" or os.access(p, os.X_OK)):
                return p.resolve()
    for base in (
        Path("/opt/ghidra/support/analyzeHeadless"),
        Path("/usr/share/ghidra/support/analyzeHeadless"),
        Path.home() / ".local" / "share" / "ghidra" / "support" / "analyzeHeadless",
    ):
        if base.is_file() and os.access(base, os.X_OK):
            return base.resolve()
    return None


@contextmanager
def _nondot_ghidra_dir(root: Path, ghidra_dir: Path) -> Iterator[Path]:
    """Provides a dot-free path for Ghidra headless invocation."""
    nondot = resolve_nondot_ghidra_dir(root)
    if nondot is not None and not any(p.startswith(".") and p not in (".", "..") for p in nondot.parts):
        yield nondot
        return
    if not any(p.startswith(".") and p not in (".", "..") for p in ghidra_dir.parts):
        yield ghidra_dir
        return
    tmp_base = Path(tempfile.gettempdir())
    if any(p.startswith(".") and p not in (".", "..") for p in tmp_base.parts):
        tmp_base = Path("/tmp")
    with tempfile.TemporaryDirectory(prefix="agyis_ghidra_", dir=str(tmp_base)) as td:
        link_path = Path(td) / "ghidra"
        link_path.symlink_to(ghidra_dir.resolve(), target_is_directory=True)
        yield link_path


def _open_or_init_db(root: Path) -> sqlite3.Connection:
    conn = get_dirtyroom_db(root)
    if conn is not None:
        return conn
    db_path = root / "symbols" / "dirtyroom.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_dirtyroom_db(db_path)
    conn = get_dirtyroom_db(root)
    if conn is None:
        raise RuntimeError(f"Unable to open initialized dirtyroom database at {db_path}")
    return conn


def sync_ghidra_symbols_to_db(
    binary_name: Optional[str] = None,
    *,
    project_name: Optional[str] = None,
    from_json: Optional[Path] = None,
    dirtyroom_root: Optional[Path] = None,
    timeout_seconds: int = 180,
) -> Dict[str, Any]:
    """Exports Ghidra project symbols via headless post-script (or JSON file) into dirtyroom.db."""
    root = Path(dirtyroom_root).resolve() if dirtyroom_root is not None else get_dirtyroom_root()
    if root is None:
        return {"success": False, "error": "No .dirtyroom workspace found."}

    conn = _open_or_init_db(root)
    try:
        if from_json is not None:
            return import_ghidra_export_json(Path(from_json), conn, binary_name=binary_name)

        headless = _find_ghidra_headless()
        if headless is None:
            return {
                "success": False,
                "error": "analyzeHeadless not found. Set GHIDRA_INSTALL_DIR or install Ghidra.",
            }

        ghidra_dir = root / "ghidra"
        if not ghidra_dir.is_dir():
            return {"success": False, "error": f"Ghidra project directory not found: {ghidra_dir}"}

        proj_name = _resolve_project_name(ghidra_dir, project_name)
        target_name = binary_name
        if not target_name:
            resolved_bin = resolve_binary_path(None, root)
            target_name = resolved_bin.name if resolved_bin is not None else None
        if not target_name:
            return {"success": False, "error": "Could not determine target binary name. Pass --binary <name>."}

        log_path = root / "logs" / f"ghidra_sync_db_{Path(target_name).name}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        script_src = load_export_script_source()

        with tempfile.TemporaryDirectory(prefix="agyis_ghidra_script_") as script_td, \
             tempfile.TemporaryDirectory(prefix="agyis_ghidra_export_") as out_td, \
             _nondot_ghidra_dir(root, ghidra_dir) as proj_loc:
            script_path = Path(script_td) / "export_symbols.py"
            script_path.write_text(script_src, encoding="utf-8")
            out_json = Path(out_td) / "export.json"

            cmd = [
                *_headless_cmd_prefix(headless),
                str(proj_loc),
                proj_name,
                "-process",
                Path(target_name).name,
                "-noanalysis",
                "-readOnly",
                "-scriptPath",
                str(script_td),
                "-postScript",
                "export_symbols.py",
                str(out_json),
            ]
            try:
                with open(log_path, "w", encoding="utf-8") as log_f:
                    proc = subprocess.run(
                        cmd,
                        stdout=log_f,
                        stderr=subprocess.STDOUT,
                        timeout=timeout_seconds,
                        check=False,
                    )
            except subprocess.TimeoutExpired:
                return {
                    "success": False,
                    "error": f"Headless Ghidra export timed out after {timeout_seconds}s.",
                    "log_path": str(log_path),
                }
            except OSError as exc:
                return {
                    "success": False,
                    "error": f"Failed to execute analyzeHeadless: {exc}",
                    "log_path": str(log_path),
                }

            if proc.returncode != 0:
                return {
                    "success": False,
                    "error": f"analyzeHeadless exited with status {proc.returncode}.",
                    "exit_code": proc.returncode,
                    "log_path": str(log_path),
                }
            if not out_json.is_file():
                return {
                    "success": False,
                    "error": "analyzeHeadless succeeded but did not produce export JSON.",
                    "log_path": str(log_path),
                }

            res = import_ghidra_export_json(out_json, conn, binary_name=Path(target_name).name)
            res["log_path"] = str(log_path)
            res["project"] = proj_name
            return res
    finally:
        conn.close()


def execute_cmd_sync_db(args: argparse.Namespace) -> int:
    """CLI handler for `agyis re sync-db`."""
    raw_json = getattr(args, "from_json", None)
    res = sync_ghidra_symbols_to_db(
        binary_name=getattr(args, "binary", None),
        project_name=getattr(args, "project", None),
        from_json=Path(raw_json) if raw_json else None,
        timeout_seconds=int(getattr(args, "timeout", 180) or 180),
    )
    if getattr(args, "json", False):
        print(json.dumps(res, indent=2))
    elif res.get("success"):
        c = res.get("counts", {})
        print(
            f"sync-db {res['binary']}: "
            f"{c.get('functions', 0)} functions, "
            f"{c.get('rtti_classes', 0)} rtti_classes, "
            f"{c.get('xrefs', 0)} xrefs, "
            f"{c.get('strings', 0)} strings"
        )
    else:
        sys.stderr.write(f"[!] sync-db failed: {res.get('error', 'unknown error')}\n")
    return 0 if res.get("success") else 1


__all__ = [
    "ensure_re_schema_v2",
    "execute_cmd_sync_db",
    "import_ghidra_export_json",
    "load_export_script_source",
    "sync_ghidra_symbols_to_db",
]
