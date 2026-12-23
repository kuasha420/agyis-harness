# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Quarantined RE Knowledge Overlay & Schema v2 Helpers (ADR-028, PSL-RE-001).

Stores reverse-engineering annotations, struct layouts, open unknowns, and
session working-set manifests strictly inside `.dirtyroom/symbols/dirtyroom.db`.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import sqlite3
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from harness.re.scaffold import SCHEMA_SQL, discover_dirtyroom_dbs, get_dirtyroom_root
from harness.utils.sqlite import open_readonly_sqlite

VALID_CONFIDENCES: Tuple[str, ...] = ("inferred", "derived", "observed", "verified")
VALID_UNKNOWN_STATUSES: Tuple[str, ...] = ("open", "investigating", "blocked", "contradicted", "resolved")
_CONFIDENCE_RANK: Dict[str, int] = {"inferred": 1, "derived": 2, "observed": 3, "verified": 4}
_HEX_VA_RE = re.compile(r"(?<![+\-#])\b0[xX]([0-9a-fA-F]{4,16})\b")
_OBJDUMP_LINE_VA_RE = re.compile(r"^\s*([0-9a-fA-F]{3,16}):(?=\s|$)")
_OBJDUMP_BRANCH_VA_RE = re.compile(
    r"\b(?:(?:callq?|jmpq?|j[a-z]{1,4}|loop[a-z]{0,2}|b(?:l|lx|x|\.[a-z]{2})?)\s+|"
    r"cbn?z\s+\w+,\s*|"
    r"tbn?z\s+\w+,\s*#?[^,\s]+,\s*)"
    r"(?:0[xX])?([0-9a-fA-F]{3,16})(?=\s|$|<)",
    re.IGNORECASE,
)
_OBJDUMP_COMMENT_VA_RE = re.compile(r"(?<=\s)#\s+(?:0[xX])?([0-9a-fA-F]{3,16})(?=\s|$|<)")
_LINE_VA_PATTERNS = (_HEX_VA_RE, _OBJDUMP_LINE_VA_RE, _OBJDUMP_BRANCH_VA_RE, _OBJDUMP_COMMENT_VA_RE)
_MAX_DECORATE_VAS = 200
_BATCH_CHUNK_SIZE = 500
_SQLITE_MAX_INT64 = (1 << 63) - 1
_ANN_COLS = "id, binary_name, va, symbol_name, signature, summary, confidence, evidence_ref, updated_at"
_UNK_COLS = "id, binary_name, va, question, status, resolution, evidence_ref, updated_at"


def _validate_sqlite_va(va: int) -> int:
    """Converts and validates that a VA fits within SQLite's non-negative signed 64-bit INTEGER range."""
    vi = int(va)
    if vi < 0 or vi > _SQLITE_MAX_INT64:
        raise ValueError(f"VA out of SQLite signed 64-bit range (0..0x{_SQLITE_MAX_INT64:x}): {vi}")
    return vi


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row_to_ann(r: Sequence[Any]) -> Dict[str, Any]:
    return {
        "id": r[0], "binary_name": r[1], "va": int(r[2]), "va_hex": f"0x{int(r[2]):x}",
        "symbol_name": r[3], "signature": r[4], "summary": r[5],
        "confidence": r[6], "evidence_ref": r[7], "updated_at": r[8],
    }


def _row_to_unk(r: Sequence[Any]) -> Dict[str, Any]:
    return {
        "id": r[0], "binary_name": r[1], "va": r[2],
        "va_hex": f"0x{int(r[2]):x}" if r[2] is not None else None,
        "question": r[3], "status": r[4], "resolution": r[5],
        "evidence_ref": r[6], "updated_at": r[7],
    }


def _table_columns(conn: sqlite3.Connection, table_name: str) -> List[str]:
    try:
        return [str(r[1]) for r in conn.execute(f"PRAGMA table_info({table_name})").fetchall()]
    except sqlite3.Error:
        return []


def _dedup_and_unique_index(
    conn: sqlite3.Connection,
    table_name: str,
    index_name: str,
    index_cols: Sequence[str],
    dedup_cols: Optional[Sequence[str]] = None,
) -> None:
    """Safely deduplicates exact duplicate rows and creates a UNIQUE index if columns exist."""
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name=? LIMIT 1", (index_name,)
    ).fetchone():
        return
    cols = set(_table_columns(conn, table_name))
    if not cols or not all(c in cols for c in index_cols):
        return
    d_cols = list(dedup_cols or index_cols)
    if "id" in cols and all(c in cols for c in d_cols):
        group_expr = ", ".join(d_cols)
        conn.execute(
            f"DELETE FROM {table_name} WHERE id NOT IN "
            f"(SELECT MIN(id) FROM {table_name} GROUP BY {group_expr})"
        )
    try:
        conn.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {index_name} ON {table_name}({', '.join(index_cols)})")
    except sqlite3.IntegrityError:
        return  # Preserve distinct legacy rows sharing non-null values (e.g. shared vtables).


def ensure_schema_v2(conn: sqlite3.Connection) -> None:
    """Idempotently upgrades any dirtyroom.db (v1 or legacy Schema A/B) to schema v2."""
    qo_row = conn.execute("PRAGMA query_only").fetchone()
    if qo_row and qo_row[0]:
        return
    conn.execute("PRAGMA foreign_keys = ON")
    for raw_stmt in SCHEMA_SQL.split(";"):
        stmt = "\n".join(
            ln for ln in raw_stmt.splitlines() if not ln.strip().startswith("--")
        ).strip()
        if not stmt:
            continue
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError as exc:
            # Legacy Schema A rtti_classes uses class_name/vtable_addr instead of name/vtable_address.
            if stmt.upper().startswith("CREATE INDEX") and "no such column" in str(exc).lower():
                continue
            raise
    _dedup_and_unique_index(conn, "functions", "uq_functions_bin_addr_name", ("binary_id", "address", "name"))
    _dedup_and_unique_index(conn, "strings", "uq_strings_bin_addr_val", ("binary_id", "address", "value"))
    rtti_cols = set(_table_columns(conn, "rtti_classes"))
    if "binary_id" in rtti_cols:
        vt_col = "vtable_addr" if "vtable_addr" in rtti_cols else (
            "vtable_address" if "vtable_address" in rtti_cols else None
        )
        name_col = "class_name" if "class_name" in rtti_cols else ("name" if "name" in rtti_cols else None)
        if vt_col:
            d_cols = ("binary_id", name_col, vt_col) if name_col else ("binary_id", vt_col)
            _dedup_and_unique_index(conn, "rtti_classes", "uq_rtti_bin_vtable", ("binary_id", vt_col), d_cols)
    conn.commit()


def upsert_annotation(
    conn: sqlite3.Connection,
    binary_name: str,
    va: int,
    *,
    symbol_name: Optional[str] = None,
    signature: Optional[str] = None,
    summary: Optional[str] = None,
    confidence: str = "inferred",
    evidence_ref: Optional[str] = None,
) -> Dict[str, Any]:
    """Upserts an annotation row using COALESCE so partial updates never wipe existing fields."""
    if confidence not in VALID_CONFIDENCES:
        raise ValueError(f"Invalid confidence '{confidence}'. Expected one of: {', '.join(VALID_CONFIDENCES)}")
    ensure_schema_v2(conn)
    va_int = _validate_sqlite_va(va)
    conn.execute(
        "INSERT INTO annotations (binary_name, va, symbol_name, signature, summary, confidence, evidence_ref, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(binary_name, va) DO UPDATE SET "
        "symbol_name = COALESCE(excluded.symbol_name, annotations.symbol_name), "
        "signature = COALESCE(excluded.signature, annotations.signature), "
        "summary = COALESCE(excluded.summary, annotations.summary), "
        "confidence = CASE WHEN excluded.confidence = 'inferred' AND annotations.confidence != 'inferred' "
        "THEN annotations.confidence ELSE excluded.confidence END, "
        "evidence_ref = COALESCE(excluded.evidence_ref, annotations.evidence_ref), "
        "updated_at = excluded.updated_at",
        (binary_name, va_int, symbol_name, signature, summary, confidence, evidence_ref, _utc_now_iso()),
    )
    conn.commit()
    row = conn.execute(
        f"SELECT {_ANN_COLS} FROM annotations WHERE binary_name = ? AND va = ?", (binary_name, va_int)
    ).fetchone()
    return _row_to_ann(row)


def upsert_struct(
    conn: sqlite3.Connection,
    name: str,
    *,
    size_bytes: Optional[int] = None,
    notes: Optional[str] = None,
) -> Dict[str, Any]:
    """Creates or updates a struct header row without clobbering unspecified fields."""
    ensure_schema_v2(conn)
    sz = int(size_bytes) if size_bytes is not None else 0
    conn.execute(
        "INSERT INTO structs (name, size_bytes, notes, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(name) DO UPDATE SET "
        "size_bytes = CASE WHEN ? IS NOT NULL THEN excluded.size_bytes ELSE structs.size_bytes END, "
        "notes = COALESCE(excluded.notes, structs.notes), updated_at = excluded.updated_at",
        (name, sz, notes, _utc_now_iso(), size_bytes),
    )
    conn.commit()
    r = conn.execute("SELECT name, size_bytes, notes, updated_at FROM structs WHERE name = ?", (name,)).fetchone()
    return {"name": r[0], "size_bytes": r[1], "notes": r[2], "updated_at": r[3]}


def upsert_struct_field(
    conn: sqlite3.Connection,
    struct_name: str,
    offset: int,
    field_name: str,
    field_type: str,
    *,
    verified_by: Optional[str] = None,
) -> Dict[str, Any]:
    """Upserts a struct field at offset, ensuring parent struct row exists."""
    ensure_schema_v2(conn)
    now, off_int = _utc_now_iso(), int(offset)
    conn.execute("INSERT OR IGNORE INTO structs (name, size_bytes, notes, updated_at) VALUES (?, 0, NULL, ?)", (struct_name, now))
    conn.execute(
        "INSERT INTO struct_fields (struct_name, offset, field_name, field_type, verified_by, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(struct_name, offset) DO UPDATE SET "
        "field_name = excluded.field_name, field_type = excluded.field_type, "
        "verified_by = COALESCE(excluded.verified_by, struct_fields.verified_by), updated_at = excluded.updated_at",
        (struct_name, off_int, field_name, field_type, verified_by, now),
    )
    conn.commit()
    r = conn.execute(
        "SELECT id, struct_name, offset, field_name, field_type, verified_by, updated_at "
        "FROM struct_fields WHERE struct_name = ? AND offset = ?",
        (struct_name, off_int),
    ).fetchone()
    return {
        "id": r[0], "struct_name": r[1], "offset": r[2], "offset_hex": f"+0x{r[2]:04x}",
        "field_name": r[3], "field_type": r[4], "verified_by": r[5], "updated_at": r[6],
    }


def get_struct(conn: sqlite3.Connection, name: str) -> Optional[Dict[str, Any]]:
    """Returns a struct definition with offset-sorted fields, or None if not found."""
    ensure_schema_v2(conn)
    sr = conn.execute("SELECT name, size_bytes, notes, updated_at FROM structs WHERE name = ?", (name,)).fetchone()
    if not sr:
        return None
    frows = conn.execute(
        "SELECT offset, field_name, field_type, verified_by, updated_at "
        "FROM struct_fields WHERE struct_name = ? ORDER BY offset ASC",
        (name,),
    ).fetchall()
    return {
        "name": sr[0], "size_bytes": sr[1], "notes": sr[2], "updated_at": sr[3],
        "fields": [
            {"offset": f[0], "offset_hex": f"+0x{f[0]:04x}", "field_name": f[1],
             "field_type": f[2], "verified_by": f[3], "updated_at": f[4]}
            for f in frows
        ],
    }


def list_structs(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Lists all structs with field counts ordered by name."""
    ensure_schema_v2(conn)
    rows = conn.execute(
        "SELECT s.name, s.size_bytes, s.notes, s.updated_at, COUNT(f.id) "
        "FROM structs s LEFT JOIN struct_fields f ON f.struct_name = s.name "
        "GROUP BY s.name ORDER BY s.name ASC"
    ).fetchall()
    return [{"name": r[0], "size_bytes": r[1], "notes": r[2], "updated_at": r[3], "field_count": r[4]} for r in rows]


def add_unknown(
    conn: sqlite3.Connection,
    binary_name: str,
    question: str,
    *,
    va: Optional[int] = None,
    evidence_ref: Optional[str] = None,
) -> Dict[str, Any]:
    """Inserts a cleanroom/RE unknown with deterministic ID `unk_<8hex>`."""
    ensure_schema_v2(conn)
    q_clean = question.strip()
    va_int = _validate_sqlite_va(va) if va is not None else None
    digest = hashlib.sha256(f"{binary_name}:{'' if va_int is None else va_int}:{q_clean}".encode("utf-8")).hexdigest()[:8]
    uid = f"unk_{digest}"
    conn.execute(
        "INSERT INTO unknowns (id, binary_name, va, question, status, resolution, evidence_ref, updated_at) "
        "VALUES (?, ?, ?, ?, 'open', NULL, ?, ?) ON CONFLICT(id) DO UPDATE SET "
        "evidence_ref = COALESCE(excluded.evidence_ref, unknowns.evidence_ref), updated_at = excluded.updated_at",
        (uid, binary_name, va_int, q_clean, evidence_ref, _utc_now_iso()),
    )
    conn.commit()
    return _row_to_unk(conn.execute(f"SELECT {_UNK_COLS} FROM unknowns WHERE id = ?", (uid,)).fetchone())


def resolve_unknown(
    conn: sqlite3.Connection,
    unknown_id: str,
    resolution: str,
    *,
    status: str = "resolved",
    evidence_ref: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Updates an unknown's status and resolution; returns None if ID does not exist."""
    if status not in VALID_UNKNOWN_STATUSES:
        raise ValueError(f"Invalid unknown status '{status}'. Expected one of: {', '.join(VALID_UNKNOWN_STATUSES)}")
    ensure_schema_v2(conn)
    cur = conn.execute(
        "UPDATE unknowns SET status = ?, resolution = ?, evidence_ref = COALESCE(?, evidence_ref), "
        "updated_at = ? WHERE id = ?",
        (status, resolution.strip(), evidence_ref, _utc_now_iso(), unknown_id),
    )
    conn.commit()
    if cur.rowcount == 0:
        return None
    return _row_to_unk(conn.execute(f"SELECT {_UNK_COLS} FROM unknowns WHERE id = ?", (unknown_id,)).fetchone())


def list_unknowns(
    conn: sqlite3.Connection,
    *,
    status: Optional[str] = None,
    binary_name: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Lists unknowns optionally filtered by status and binary name."""
    ensure_schema_v2(conn)
    clauses: List[str] = []
    params: List[Any] = []
    if status and status != "all":
        if status not in VALID_UNKNOWN_STATUSES:
            raise ValueError(f"Invalid unknown status '{status}'. Expected one of: {', '.join(VALID_UNKNOWN_STATUSES)}")
        clauses.append("status = ?")
        params.append(status)
    if binary_name:
        clauses.append("binary_name = ?")
        params.append(binary_name)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT {_UNK_COLS} FROM unknowns{where} ORDER BY updated_at DESC, id ASC", tuple(params)
    ).fetchall()
    return [_row_to_unk(r) for r in rows]


def record_working_set(
    conn: sqlite3.Connection,
    session_id: str,
    binary_name: str,
    va: int,
    tool: str,
    *,
    cache_path: Optional[str] = None,
    summary: Optional[str] = None,
    step_idx: int = 0,
) -> Dict[str, Any]:
    """Records or refreshes a session working-set entry for a queried virtual address."""
    ensure_schema_v2(conn)
    va_int, step_val, now = _validate_sqlite_va(va), int(step_idx), _utc_now_iso()
    conn.execute(
        "INSERT INTO working_set (session_id, binary_name, va, tool, cache_path, summary, step_idx, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(session_id, binary_name, va, tool) DO UPDATE SET "
        "cache_path = COALESCE(excluded.cache_path, working_set.cache_path), "
        "summary = COALESCE(excluded.summary, working_set.summary), "
        "step_idx = CASE WHEN excluded.step_idx > working_set.step_idx THEN excluded.step_idx ELSE working_set.step_idx END, "
        "updated_at = excluded.updated_at",
        (session_id, binary_name, va_int, tool, cache_path, summary, step_val, now),
    )
    conn.commit()
    return {
        "session_id": session_id, "binary_name": binary_name, "va": va_int, "va_hex": f"0x{va_int:x}",
        "tool": tool, "cache_path": cache_path, "summary": summary, "step_idx": step_val, "updated_at": now,
    }


def _collect_manifest_items(
    conn: sqlite3.Connection,
    tables: set[str],
    *,
    session_id: Optional[str],
    binary_name: Optional[str],
    limit: int,
) -> Tuple[int, List[List[Any]]]:
    """Collects ranked working-set + annotation items capped at limit."""
    merged: Dict[Tuple[str, int], Dict[str, Any]] = {}
    if "working_set" in tables:
        clauses, params = [], []
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if binary_name:
            clauses.append("binary_name = ?")
            params.append(binary_name)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        for bname, va, cache_path, summary, updated_at in conn.execute(
            f"SELECT binary_name, va, cache_path, summary, updated_at FROM working_set{where} ORDER BY updated_at DESC",
            tuple(params),
        ).fetchall():
            key = (str(bname), int(va))
            entry = merged.setdefault(key, {
                "va": int(va), "sym": "", "summary": "", "has_cache": False, "confidence": "inferred", "updated_at": "",
            })
            if not entry["summary"] and summary:
                entry["summary"] = str(summary).strip()
            if cache_path and str(cache_path).strip():
                entry["has_cache"] = True
            entry["updated_at"] = max(entry["updated_at"], str(updated_at or ""))

    if "annotations" in tables:
        ann_sql = "SELECT binary_name, va, symbol_name, summary, confidence, updated_at FROM annotations"
        ann_args: Tuple[Any, ...] = (binary_name,) if binary_name else ()
        if binary_name:
            ann_sql += " WHERE binary_name = ?"
        for bname, va, sym, summary, conf, updated_at in conn.execute(ann_sql, ann_args).fetchall():
            key = (str(bname), int(va))
            entry = merged.setdefault(key, {
                "va": int(va), "sym": "", "summary": "", "has_cache": False, "confidence": "inferred", "updated_at": "",
            })
            if sym:
                entry["sym"] = str(sym).strip()
            if summary:
                entry["summary"] = str(summary).strip()
            conf_str = str(conf or "inferred")
            if _CONFIDENCE_RANK.get(conf_str, 0) >= _CONFIDENCE_RANK.get(entry["confidence"], 0):
                entry["confidence"] = conf_str
            entry["updated_at"] = max(entry["updated_at"], str(updated_at or ""))

    ranked = sorted(
        merged.values(),
        key=lambda e: (1 if e["confidence"] == "verified" else 0, e["updated_at"], e["va"]),
        reverse=True,
    )
    items: List[List[Any]] = []
    for e in ranked[:limit]:
        s = " ".join(e["summary"].split())
        if len(s) > 48:
            s = s[:45].rstrip() + "..."
        items.append([f"0x{e['va']:x}", e["sym"], s, bool(e["has_cache"])])
    return len(ranked), items


def get_working_set_manifest(
    dirtyroom_root: Optional[Path] = None,
    *,
    session_id: Optional[str] = None,
    binary_name: Optional[str] = None,
    limit: int = 30,
) -> Dict[str, Any]:
    """Returns bounded RE working-set manifest for `agyis re context` and wakeup hydration."""
    root = Path(dirtyroom_root) if dirtyroom_root is not None else get_dirtyroom_root()
    eff_limit = max(1, min(int(limit), 200))
    empty: Dict[str, Any] = {
        "binary": binary_name, "dirtyroom_root": str(root) if root else None,
        "analyzed_total": 0, "structs_count": 0, "open_unknowns_count": 0, "items": [],
    }
    if not root or not root.is_dir():
        return empty
    cands = discover_dirtyroom_dbs(root)
    if not cands:
        return empty
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = open_readonly_sqlite(cands[0], timeout=0.5)
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        resolved_bin = binary_name
        for tbl in ("working_set", "annotations", "binaries"):
            if resolved_bin or tbl not in tables:
                continue
            col, order = ("name", "id ASC") if tbl == "binaries" else ("binary_name", "updated_at DESC")
            r = conn.execute(f"SELECT {col} FROM {tbl} ORDER BY {order} LIMIT 1").fetchone()
            if r and r[0]:
                resolved_bin = str(r[0])
        structs_count = int(conn.execute("SELECT COUNT(*) FROM structs").fetchone()[0]) if "structs" in tables else 0
        open_unk = 0
        if "unknowns" in tables:
            sql = "SELECT COUNT(*) FROM unknowns WHERE status IN ('open', 'investigating')"
            u_args: Tuple[Any, ...] = (binary_name,) if binary_name else ()
            if binary_name:
                sql += " AND binary_name = ?"
            open_unk = int(conn.execute(sql, u_args).fetchone()[0])
        total, items = _collect_manifest_items(
            conn, tables, session_id=session_id, binary_name=binary_name, limit=eff_limit
        )
        return {
            "binary": resolved_bin, "dirtyroom_root": str(root), "analyzed_total": total,
            "structs_count": structs_count, "open_unknowns_count": open_unk, "items": items,
        }
    except (sqlite3.Error, OSError):
        return empty
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


def lookup_annotations_batch(
    conn: sqlite3.Connection,
    vas: Iterable[int],
    binary_name: Optional[str] = None,
) -> Dict[int, Dict[str, Any]]:
    """Batch-fetches overlay annotations for an iterable of integer VAs."""
    unique_vas: List[int] = []
    seen: set[int] = set()
    for v in vas:
        try:
            vi = int(v)
        except (TypeError, ValueError):
            continue
        if vi < 0 or vi > _SQLITE_MAX_INT64:
            continue
        if vi not in seen:
            seen.add(vi)
            unique_vas.append(vi)
    if not unique_vas:
        return {}
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='annotations' LIMIT 1").fetchone():
            return {}
        out: Dict[int, Dict[str, Any]] = {}
        for i in range(0, len(unique_vas), _BATCH_CHUNK_SIZE):
            chunk = unique_vas[i : i + _BATCH_CHUNK_SIZE]
            ph = ",".join("?" for _ in chunk)
            params: List[Any] = list(chunk)
            bin_clause = ""
            if binary_name:
                bin_clause = " AND binary_name = ?"
                params.append(binary_name)
            sql = (
                f"SELECT {_ANN_COLS} FROM annotations WHERE va IN ({ph}){bin_clause} "
                "ORDER BY CASE confidence WHEN 'verified' THEN 4 WHEN 'observed' THEN 3 "
                "WHEN 'derived' THEN 2 ELSE 1 END ASC, updated_at ASC"
            )
            for r in conn.execute(sql, tuple(params)).fetchall():
                out[int(r[2])] = _row_to_ann(r)
        return out
    except (sqlite3.Error, OverflowError):
        return {}


def format_regent_tag(ann: Dict[str, Any], *, max_summary: int = 80) -> str:
    """Formats an annotation dict into `[regent: <name> — <summary>]`."""
    sym = str(ann.get("symbol_name") or "").strip()
    summary = " ".join(str(ann.get("summary") or "").split())
    if max_summary > 3 and len(summary) > max_summary:
        summary = summary[: max_summary - 3].rstrip() + "..."
    if sym and summary:
        return f"[regent: {sym} — {summary}]"
    if sym:
        return f"[regent: {sym}]"
    return f"[regent: {summary}]" if summary else ""


def _extract_line_vas(line: str) -> List[int]:
    """Extracts unique hex VAs from one line left-to-right (0x-prefixed and structured objdump forms)."""
    if not line:
        return []
    hits: List[Tuple[int, int]] = []
    for pat in _LINE_VA_PATTERNS:
        for m in pat.finditer(line):
            hits.append((m.start(), int(m.group(1), 16)))
    if not hits:
        return []
    hits.sort(key=lambda pair: pair[0])
    out: List[int] = []
    seen: set[int] = set()
    for _, vi in hits:
        if vi not in seen:
            seen.add(vi)
            out.append(vi)
    return out


def decorate_text_with_overlay(
    text: str,
    *,
    dirtyroom_root: Optional[Path] = None,
    binary_name: Optional[str] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> str:
    """Idempotently appends `[regent: ...]` tags to lines containing annotated hex VAs (fail-open)."""
    if not text:
        return text
    raw_lines = text.splitlines(keepends=True)
    line_vas_list: List[List[int]] = []
    found_vas: List[int] = []
    seen_vas: set[int] = set()
    for raw_line in raw_lines:
        if "[regent:" in raw_line:
            line_vas_list.append([])
            continue
        body = raw_line[:-2] if raw_line.endswith("\r\n") else (raw_line[:-1] if raw_line.endswith("\n") else raw_line)
        lvas = _extract_line_vas(body)
        line_vas_list.append(lvas)
        if len(found_vas) < _MAX_DECORATE_VAS:
            for vi in lvas:
                if vi < 0 or vi > _SQLITE_MAX_INT64:
                    continue
                if vi not in seen_vas:
                    seen_vas.add(vi)
                    found_vas.append(vi)
                    if len(found_vas) >= _MAX_DECORATE_VAS:
                        break
    if not found_vas:
        return text
    own_conn, active_conn = False, conn
    try:
        if active_conn is None:
            root = Path(dirtyroom_root) if dirtyroom_root is not None else get_dirtyroom_root()
            cands = discover_dirtyroom_dbs(root) if (root and root.is_dir()) else []
            if not cands:
                return text
            active_conn, own_conn = open_readonly_sqlite(cands[0], timeout=0.5), True
        ann_map = lookup_annotations_batch(active_conn, found_vas, binary_name=binary_name)
    except (sqlite3.Error, OSError, OverflowError):
        return text
    finally:
        if own_conn and active_conn is not None:
            try:
                active_conn.close()
            except sqlite3.Error:
                pass
    if not ann_map:
        return text
    out_lines: List[str] = []
    for raw_line, lvas in zip(raw_lines, line_vas_list):
        if not lvas:
            out_lines.append(raw_line)
            continue
        body, eol = (raw_line[:-2], "\r\n") if raw_line.endswith("\r\n") else (
            (raw_line[:-1], "\n") if raw_line.endswith("\n") else (raw_line, "")
        )
        tags: List[str] = []
        for vi in lvas:
            if vi not in ann_map:
                continue
            tag = format_regent_tag(ann_map[vi])
            if tag:
                tags.append(tag)
                if len(tags) >= 2:
                    break
        out_lines.append(f"{body}  {' '.join(tags)}{eol}" if tags else raw_line)
    return "".join(out_lines)


__all__ = [
    "VALID_CONFIDENCES", "VALID_UNKNOWN_STATUSES", "add_unknown", "decorate_text_with_overlay",
    "ensure_schema_v2", "format_regent_tag", "get_struct", "get_working_set_manifest",
    "list_structs", "list_unknowns", "lookup_annotations_batch", "record_working_set",
    "resolve_unknown", "upsert_annotation", "upsert_struct", "upsert_struct_field",
]
