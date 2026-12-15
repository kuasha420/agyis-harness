# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Symbol Database Correlation Helpers for Binary Address Inspection (ADR-028, PSL-RE-001).
"""

from __future__ import annotations

import sqlite3
import sys
from typing import Any, Dict, List, Optional, Tuple

from harness.utils import theme

_HEX_LETTER_CHARS = frozenset("abcdefABCDEF")


def parse_int_address(val: Any, default: Optional[int] = None) -> Optional[int]:
    """Parses an integer, hex string ('0x...' or unprefixed hex), or NULL safely."""
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        cleaned = val.strip()
        if not cleaned:
            return default
        try:
            low = cleaned.lower()
            if low.startswith(("0x", "-0x", "+0x")):
                return int(cleaned, 16)
            if any(ch in _HEX_LETTER_CHARS for ch in cleaned):
                return int(cleaned, 16)
            if len(cleaned) >= 8 and cleaned.startswith("0") and all(ch in "0123456789" for ch in cleaned):
                return int(cleaned, 16)
            return int(cleaned, 10)
        except ValueError:
            return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _open_symbol_conn(db_conn: Optional[sqlite3.Connection]) -> Tuple[Optional[sqlite3.Connection], bool]:
    """Returns (connection, own_conn) using caller connection or dirtyroom DB."""
    if db_conn is not None:
        return db_conn, False
    try:
        from harness.re.scaffold import get_dirtyroom_db

        conn = get_dirtyroom_db()
        return conn, conn is not None
    except (sqlite3.Error, OSError, ImportError) as exc:
        sys.stderr.write(
            theme.badge("WARN", f"Warning: Could not open dirtyroom symbol database: {exc}", stream=sys.stderr) + "\n"
        )
        return None, False


def _resolve_binary_id(cur: sqlite3.Cursor, bin_name: str) -> Optional[int]:
    """Looks up binary_id in the binaries table if available."""
    try:
        cur.execute("SELECT id FROM binaries WHERE name = ? LIMIT 1", (bin_name,))
        row = cur.fetchone()
        return row[0] if row else None
    except sqlite3.Error:
        return None


def _lookup_function_symbol(
    cur: sqlite3.Cursor,
    va: int,
    binary_id: Optional[int],
    *,
    exact_or_range: bool,
) -> Optional[Dict[str, Any]]:
    """Queries functions table for containing function or nearest preceding function."""
    if exact_or_range:
        cond = "((COALESCE(size, 0) > 0 AND address <= ? AND address + COALESCE(size, 0) > ?) OR address = ?)"
        params: Tuple[Any, ...] = (va, va, va)
        sym_type = "function"
    else:
        cond = "address <= ?"
        params = (va,)
        sym_type = "nearest_function"

    if binary_id is not None:
        sql = f"SELECT name, address, COALESCE(size, 0) FROM functions WHERE binary_id = ? AND {cond} ORDER BY address DESC LIMIT 1"
        params = (binary_id, *params)
    else:
        sql = f"SELECT name, address, COALESCE(size, 0) FROM functions WHERE {cond} ORDER BY address DESC LIMIT 1"

    cur.execute(sql, params)
    row = cur.fetchone()
    if not row:
        return None
    fn_addr = parse_int_address(row[1], default=0) or 0
    fn_size = parse_int_address(row[2], default=0) or 0
    delta = va - fn_addr
    return {
        "type": sym_type,
        "name": row[0],
        "base_address": fn_addr,
        "base_address_hex": f"0x{fn_addr:x}",
        "size": fn_size,
        "offset": delta,
        "delta_str": f"+0x{delta:x}" if delta > 0 else "+0x0",
    }


def _lookup_string_symbol(
    cur: sqlite3.Cursor,
    va: int,
    binary_id: Optional[int],
) -> Optional[Dict[str, Any]]:
    """Queries strings table for a matching string at or containing va."""
    try:
        str_cols = [col[1] for col in cur.execute("PRAGMA table_info(strings)").fetchall()]
        st_col = "string_type" if "string_type" in str_cols else ("encoding" if "encoding" in str_cols else "'ascii'")
        cond = "(address = ? OR (COALESCE(length, 0) > 0 AND address <= ? AND address + COALESCE(length, 0) > ?))"
        params: Tuple[Any, ...] = (va, va, va)
        if binary_id is not None and "binary_id" in str_cols:
            cond = f"binary_id = ? AND {cond}"
            params = (binary_id, *params)
        cur.execute(
            f"SELECT address, value, {st_col}, COALESCE(length, 0) FROM strings WHERE {cond} LIMIT 1",
            params,
        )
        s_row = cur.fetchone()
        if not s_row:
            return None
        s_addr = parse_int_address(s_row[0], default=0) or 0
        s_len = parse_int_address(s_row[3], default=0) or 0
        delta = va - s_addr
        return {
            "type": "string",
            "address": s_addr,
            "address_hex": f"0x{s_addr:x}",
            "value": s_row[1],
            "string_type": s_row[2],
            "length": s_len,
            "offset": delta,
            "delta_str": f"+0x{delta:x}" if delta > 0 else "+0x0",
        }
    except sqlite3.Error:
        return None


def _lookup_rtti_symbol(
    cur: sqlite3.Cursor,
    va: int,
    binary_id: Optional[int],
) -> Optional[Dict[str, Any]]:
    """Queries rtti_classes table (Schema A & B) for vtable or type descriptor matches."""
    try:
        rtti_cols = [col[1] for col in cur.execute("PRAGMA table_info(rtti_classes)").fetchall()]
        if "class_name" in rtti_cols:
            vt_col = "vtable_addr" if "vtable_addr" in rtti_cols else "vtable_address"
            td_col = "type_descriptor_addr" if "type_descriptor_addr" in rtti_cols else None
            td_expr = td_col if td_col else "NULL"
            if td_col:
                cond = f"({vt_col} = ? OR {td_col} = ? OR ({vt_col} <= ? AND {vt_col} + 1024 > ?))"
                params: List[Any] = [va, va, va, va]
            else:
                cond = f"({vt_col} = ? OR ({vt_col} <= ? AND {vt_col} + 1024 > ?))"
                params = [va, va, va]
            if binary_id is not None and "binary_id" in rtti_cols:
                cond = f"binary_id = ? AND {cond}"
                params.insert(0, binary_id)
            cur.execute(
                f"SELECT class_name, demangled_name, {vt_col}, {td_expr} FROM rtti_classes WHERE {cond} LIMIT 1",
                tuple(params),
            )
            r_row = cur.fetchone()
            if not r_row:
                return None
            class_name, demangled_raw, vt_raw, td_raw = r_row[0], r_row[1] or r_row[0], r_row[2], r_row[3]
        elif "name" in rtti_cols:
            vt_col = "vtable_address" if "vtable_address" in rtti_cols else "vtable_addr"
            cond = f"({vt_col} = ? OR ({vt_col} <= ? AND {vt_col} + 1024 > ?))"
            params = [va, va, va]
            if binary_id is not None and "binary_id" in rtti_cols:
                cond = f"binary_id = ? AND {cond}"
                params.insert(0, binary_id)
            cur.execute(
                f"SELECT name, {vt_col} FROM rtti_classes WHERE {cond} LIMIT 1",
                tuple(params),
            )
            r_row = cur.fetchone()
            if not r_row:
                return None
            class_name, demangled_raw, vt_raw, td_raw = r_row[0], r_row[0], r_row[1], None
        else:
            return None

        vt_addr = parse_int_address(vt_raw, default=0) or 0
        td_addr = parse_int_address(td_raw, default=None)
        offset = (va - vt_addr) if vt_addr else 0
        return {
            "type": "rtti",
            "class_name": class_name,
            "demangled_name": demangled_raw,
            "vtable_addr": vt_addr,
            "vtable_addr_hex": f"0x{vt_addr:x}" if vt_addr else None,
            "type_descriptor_addr": td_addr,
            "offset": offset,
            "delta_str": f"+0x{offset:x}" if vt_addr and offset > 0 else "+0x0",
        }
    except sqlite3.Error:
        return None


def correlate_address_symbol(
    bin_name: str,
    va: int,
    sec: Optional[Dict[str, Any]],
    db_conn: Optional[sqlite3.Connection] = None,
) -> Optional[Dict[str, Any]]:
    """Correlates a virtual address against functions, strings, RTTI, and nearest function."""
    conn, own_conn = _open_symbol_conn(db_conn)
    if conn is None:
        return None
    try:
        cur = conn.cursor()
        binary_id = _resolve_binary_id(cur, bin_name)
        symbol_info = _lookup_function_symbol(cur, va, binary_id, exact_or_range=True)
        if symbol_info:
            return symbol_info
        symbol_info = _lookup_string_symbol(cur, va, binary_id)
        if symbol_info:
            return symbol_info
        symbol_info = _lookup_rtti_symbol(cur, va, binary_id)
        if symbol_info:
            return symbol_info
        if sec and sec.get("is_code"):
            try:
                return _lookup_function_symbol(cur, va, binary_id, exact_or_range=False)
            except sqlite3.Error:
                return None
        return None
    finally:
        if own_conn:
            conn.close()
