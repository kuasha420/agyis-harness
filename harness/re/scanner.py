# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Bounded byte-pattern, ModRM displacement, immediate & vtable scanner (PSL-RE-001)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import sqlite3
import struct
import subprocess
import sys
from typing import Any, BinaryIO, Dict, Iterator, List, Optional, Sequence, Tuple

from harness.re.address import parse_binary_sections, parse_int_address
from harness.re.scaffold import get_dirtyroom_db, get_dirtyroom_root, resolve_binary_path
from harness.re.scanner_x86 import classify_imm_hit, classify_modrm_access, intersect_match_sets
from harness.utils import theme

_CHUNK_BYTES, _DEFAULT_LIMIT, _HARD_LIMIT = 1024 * 1024, 50, 500
_VALID_ACCESS = frozenset({"all", "read", "write"})


def _clamp_limit(limit: Optional[int], hard: int = _HARD_LIMIT) -> int:
    return _DEFAULT_LIMIT if limit is None else max(1, min(int(limit), hard))


def _as_str_list(val: Any) -> List[str]:
    if val is None:
        return []
    return [str(v) for v in val if v is not None and str(v) != ""] if isinstance(val, (list, tuple)) else ([str(val)] if str(val) != "" else [])


def _parse_hex_pattern(pattern_str: str) -> List[Optional[int]]:
    tokens = pattern_str.strip().replace(",", " ").replace("\\x", " ").split()
    if len(tokens) == 1 and not tokens[0].lower().startswith("0x") and len(tokens[0]) > 2 and len(tokens[0]) % 2 == 0:
        tokens = [tokens[0][i : i + 2] for i in range(0, len(tokens[0]), 2)]
    out: List[Optional[int]] = []
    for tok in tokens:
        t = tok.strip().lower()
        if t in ("?", "??"):
            out.append(None)
            continue
        t = t[2:] if t.startswith("0x") else t
        if not t or len(t) > 2:
            raise ValueError(f"Invalid hex byte token: '{tok}'")
        out.append(int(t, 16))
    if not out:
        raise ValueError("Empty byte pattern")
    return out


def _lookup_function_at(conn: Optional[sqlite3.Connection], va: int) -> Optional[str]:
    if conn is None:
        return None
    try:
        cur = conn.cursor()
        row = cur.execute("SELECT name FROM functions WHERE address <= ? AND address + size > ? ORDER BY address DESC LIMIT 1", (va, va)).fetchone() or cur.execute("SELECT name FROM functions WHERE address = ? LIMIT 1", (va,)).fetchone()
        return str(row[0]) if row else None
    except sqlite3.Error:
        return None


def _rtti_schema(cur: sqlite3.Cursor) -> Optional[Tuple[str, str, str]]:
    cols = [c[1] for c in cur.execute("PRAGMA table_info(rtti_classes)").fetchall()]
    if "class_name" in cols:
        vt = "vtable_addr" if "vtable_addr" in cols else "vtable_address"
        return ("COALESCE(demangled_name, class_name)", "demangled_name LIKE ? OR class_name LIKE ?", vt) if "demangled_name" in cols else ("class_name", "class_name LIKE ?", vt)
    return ("name", "name LIKE ?", "vtable_address" if "vtable_address" in cols else "vtable_addr") if "name" in cols else None


def _lookup_rtti_by_va(conn: Optional[sqlite3.Connection], vt_va: int) -> Optional[str]:
    if conn is None:
        return None
    try:
        cur = conn.cursor()
        schema = _rtti_schema(cur)
        row = cur.execute(f"SELECT {schema[0]} FROM rtti_classes WHERE {schema[2]} = ? LIMIT 1", (vt_va,)).fetchone() if schema else None
        return str(row[0]) if row and row[0] else None
    except sqlite3.Error:
        return None


def _resolve_func_range(conn: Optional[sqlite3.Connection], func_arg: Optional[str]) -> Optional[Tuple[str, int, int]]:
    if not func_arg or conn is None:
        return None
    cur, va = conn.cursor(), parse_int_address(func_arg)
    if va is not None:
        row = cur.execute("SELECT name, address, size FROM functions WHERE address <= ? AND address + size > ? ORDER BY address DESC LIMIT 1", (va, va)).fetchone() or cur.execute("SELECT name, address, size FROM functions WHERE address = ? LIMIT 1", (va,)).fetchone()
    else:
        row = cur.execute("SELECT name, address, size FROM functions WHERE name = ? LIMIT 1", (func_arg,)).fetchone()
    return (str(row[0]), int(row[1]), max(int(row[2] or 0), 1)) if (row and row[1] is not None) else None


def _iter_target_sections(sec_info: Any, section_filter: Optional[str] = None, code_only: bool = False) -> List[Dict[str, Any]]:
    return [s for s in sec_info.sections if s.get("raw_size", 0) > 0 and (not code_only or s.get("is_code")) and (not section_filter or s.get("name") == section_filter)]


def _iter_section_stream(fh: BinaryIO, raw_off: int, start: int, end: int, overlap: int) -> Iterator[Tuple[int, bytes]]:
    pos, tail = start, b""
    fh.seek(raw_off + start)
    while pos < end:
        chunk = fh.read(min(_CHUNK_BYTES, end - pos))
        if not chunk:
            break
        buf = tail + chunk
        yield pos - len(tail), buf
        pos += len(chunk)
        tail = buf[-overlap:] if overlap > 0 and len(buf) >= overlap else buf


def _objdump_snippet(binary_path: Path, va: int, arch: Optional[str]) -> Optional[str]:
    objdump_bin = shutil.which("objdump")
    if not objdump_bin:
        return None
    cmd = [objdump_bin, "-d", f"--start-address=0x{max(0, va - 6):x}", f"--stop-address=0x{va + 8:x}", *(["-M", "intel"] if arch in ("x86", "x86_64") else []), str(binary_path)]
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=False, timeout=2.0)
        lines = [ln.strip() for ln in (res.stdout or "").splitlines() if ":\t" in ln] if res.returncode == 0 else []
        return lines[-1] if lines else None
    except (subprocess.SubprocessError, OSError):
        return None


def _scope_bounds(sec_va: int, raw_size: int, func_scope: Optional[Tuple[str, int, int]]) -> Optional[Tuple[int, int]]:
    if func_scope is None:
        return (0, raw_size)
    _, f_va, f_size = func_scope
    return None if (f_va + f_size <= sec_va or f_va >= sec_va + raw_size) else (max(0, f_va - sec_va), min(raw_size, (f_va + f_size) - sec_va))


def _resolve_binary_for_scan(args: argparse.Namespace, root: Optional[Path], conn: Optional[sqlite3.Connection]) -> Optional[Path]:
    bin_arg = getattr(args, "binary", None)
    if not bin_arg and conn is not None:
        try:
            row = conn.execute("SELECT name FROM binaries ORDER BY id LIMIT 1").fetchone()
            bin_arg = str(row[0]) if row else None
        except sqlite3.Error:
            pass
    return resolve_binary_path(bin_arg, dirtyroom_root=root) if bin_arg else resolve_binary_path(dirtyroom_root=root)


def _find_disp_candidates(buf: bytes, disp32: bytes, disp8: Optional[bytes]) -> List[int]:
    hits: set[int] = set()
    for pat in (disp32, disp8):
        if pat is None:
            continue
        pos = 1
        while (idx := buf.find(pat, pos)) != -1:
            hits.add(idx)
            pos = idx + 1
    return sorted(hits)


def _match_disp_encoding(buf: bytes, i: int, disp32: bytes, disp8: Optional[bytes]) -> Optional[Tuple[str, int]]:
    if i + 4 <= len(buf) and buf[i : i + 4] == disp32:
        if (buf[i - 1] >> 6) == 0b10 and (buf[i - 1] & 0x07) != 0x04:
            return ("disp32", i - 1)
        if i >= 2 and (buf[i - 2] >> 6) == 0b10 and (buf[i - 2] & 0x07) == 0x04:
            return ("disp32+sib", i - 2)
    if disp8 is not None and buf[i] == disp8[0]:
        if (buf[i - 1] >> 6) == 0b01 and (buf[i - 1] & 0x07) != 0x04:
            return ("disp8", i - 1)
        if i >= 2 and (buf[i - 2] >> 6) == 0b01 and (buf[i - 2] & 0x07) == 0x04:
            return ("disp8+sib", i - 2)
    return None


def _pack_imm(imm_val: int, imm_size: str) -> Tuple[int, bytes]:
    norm = str(imm_size or "auto").strip().lower()
    if norm == "auto":
        size = 8 if (imm_val > 0xFFFFFFFF or imm_val < -0x80000000) else 4
    elif norm in ("1", "2", "4", "8"):
        size = int(norm)
    else:
        raise ValueError(f"Invalid imm-size '{imm_size}'; expected auto, 1, 2, 4, or 8")
    return size, struct.pack({1: "<B", 2: "<H", 4: "<I", 8: "<Q"}[size], imm_val & ((1 << (size * 8)) - 1))


def scan_bytes(
    binary_path: Path, pattern_str: str, *, section: Optional[str] = None,
    limit: int = _DEFAULT_LIMIT, conn: Optional[sqlite3.Connection] = None, _hard_limit: int = _HARD_LIMIT,
) -> Dict[str, Any]:
    """Stream-scan mapped sections in 1 MiB chunks for a hex byte pattern with ?? wildcards."""
    pat, eff_limit = _parse_hex_pattern(pattern_str), _clamp_limit(limit, hard=_hard_limit)
    pat_len, sec_info = len(pat), parse_binary_sections(binary_path)
    fixed_idx = next((i for i, b in enumerate(pat) if b is not None), None)
    fixed_byte = bytes([pat[fixed_idx]]) if fixed_idx is not None else b""
    matches: List[Dict[str, Any]] = []
    seen_vas: set[int] = set()
    truncated = False
    with open(binary_path, "rb") as fh:
        for sec in _iter_target_sections(sec_info, section_filter=section):
            if truncated:
                break
            raw_off, raw_size, sec_va = int(sec["raw_offset"]), int(sec["raw_size"]), int(sec_info.image_base) + int(sec["rva"])
            for buf_start, buf in _iter_section_stream(fh, raw_off, 0, raw_size, overlap=pat_len - 1):
                max_i, i = len(buf) - pat_len, 0
                while i <= max_i:
                    if fixed_idx is not None:
                        found = buf.find(fixed_byte, i + fixed_idx, max_i + fixed_idx + 1)
                        if found == -1:
                            break
                        i = found - fixed_idx
                    if all(pat[k] is None or buf[i + k] == pat[k] for k in range(pat_len)):
                        sec_rel = buf_start + i
                        va = sec_va + sec_rel
                        if va not in seen_vas:
                            seen_vas.add(va)
                            matches.append({"va": f"0x{va:x}", "file_offset": f"0x{raw_off + sec_rel:x}", "section": sec["name"], "function": _lookup_function_at(conn, va)})
                            if len(matches) >= eff_limit:
                                truncated = True
                                break
                    i += 1
                if truncated:
                    break
    return {"mode": "bytes", "pattern": pattern_str, "count": len(matches), "truncated": truncated, "matches": matches}


def scan_disp(
    binary_path: Path, disp_str: str, *, section: Optional[str] = None, func: Optional[str] = None,
    access: str = "all", limit: int = _DEFAULT_LIMIT, conn: Optional[sqlite3.Connection] = None, _hard_limit: int = _HARD_LIMIT,
) -> Dict[str, Any]:
    """Stream-scan executable sections for x86/x86_64 ModRM disp32/disp8 with read/write filter."""
    access_norm = (access or "all").strip().lower()
    if access_norm not in _VALID_ACCESS:
        raise ValueError(f"Invalid access filter '{access}'; expected one of: all, read, write")
    disp_val = parse_int_address(disp_str)
    if disp_val is None:
        raise ValueError(f"Invalid displacement value: '{disp_str}'")
    eff_limit, sec_info = _clamp_limit(limit, hard=_hard_limit), parse_binary_sections(binary_path)
    func_scope = _resolve_func_range(conn, func) if func else None
    if func and func_scope is None:
        raise ValueError(f"Function '{func}' not found in dirtyroom SQLite index")
    disp32 = struct.pack("<I", disp_val & 0xFFFFFFFF)
    disp8 = bytes([disp_val & 0xFF]) if -128 <= disp_val <= 127 else None
    matches: List[Dict[str, Any]] = []
    seen_vas: set[int] = set()
    truncated = False
    with open(binary_path, "rb") as fh:
        for sec in _iter_target_sections(sec_info, section_filter=section, code_only=True):
            if truncated:
                break
            raw_off, raw_size, sec_va = int(sec["raw_offset"]), int(sec["raw_size"]), int(sec_info.image_base) + int(sec["rva"])
            bounds = _scope_bounds(sec_va, raw_size, func_scope)
            if bounds is None:
                continue
            for buf_start, buf in _iter_section_stream(fh, raw_off, bounds[0], bounds[1], overlap=16):
                for i in _find_disp_candidates(buf, disp32, disp8):
                    enc = _match_disp_encoding(buf, i, disp32, disp8)
                    if enc is None:
                        continue
                    hit_kind, modrm_idx = enc
                    sec_rel, va = buf_start + i, sec_va + buf_start + i
                    if va in seen_vas:
                        continue
                    acc, instr_start, op_hex = classify_modrm_access(buf, modrm_idx)
                    if access_norm != "all" and acc != access_norm:
                        continue
                    seen_vas.add(va)
                    entry: Dict[str, Any] = {
                        "va": f"0x{va:x}", "instr_va": f"0x{sec_va + buf_start + instr_start:x}",
                        "file_offset": f"0x{raw_off + sec_rel:x}", "section": sec["name"],
                        "encoding": hit_kind, "access": acc, "opcode": op_hex,
                        "function": func_scope[0] if func_scope else _lookup_function_at(conn, va),
                    }
                    if len(matches) < 20 and (snip := _objdump_snippet(binary_path, va, sec_info.architecture)):
                        entry["disasm"] = snip
                    matches.append(entry)
                    if len(matches) >= eff_limit:
                        truncated = True
                        break
                if truncated:
                    break
    return {"mode": "disp", "disp": hex(disp_val), "access": access_norm, "count": len(matches), "truncated": truncated, "matches": matches}


def scan_imm(
    binary_path: Path, imm_str: str, *, imm_size: str = "auto", section: Optional[str] = None,
    func: Optional[str] = None, limit: int = _DEFAULT_LIMIT, conn: Optional[sqlite3.Connection] = None, _hard_limit: int = _HARD_LIMIT,
) -> Dict[str, Any]:
    """Stream-scan executable sections for verified x86/x86_64 immediate constants."""
    imm_val = parse_int_address(imm_str)
    if imm_val is None:
        raise ValueError(f"Invalid immediate constant: '{imm_str}'")
    size_bytes, imm_bytes = _pack_imm(imm_val, imm_size)
    eff_limit, sec_info = _clamp_limit(limit, hard=_hard_limit), parse_binary_sections(binary_path)
    func_scope = _resolve_func_range(conn, func) if func else None
    if func and func_scope is None:
        raise ValueError(f"Function '{func}' not found in dirtyroom SQLite index")
    matches: List[Dict[str, Any]] = []
    seen_vas: set[int] = set()
    truncated = False
    with open(binary_path, "rb") as fh:
        for sec in _iter_target_sections(sec_info, section_filter=section, code_only=True):
            if truncated:
                break
            raw_off, raw_size, sec_va = int(sec["raw_offset"]), int(sec["raw_size"]), int(sec_info.image_base) + int(sec["rva"])
            bounds = _scope_bounds(sec_va, raw_size, func_scope)
            if bounds is None:
                continue
            for buf_start, buf in _iter_section_stream(fh, raw_off, bounds[0], bounds[1], overlap=15):
                pos = 1
                while (idx := buf.find(imm_bytes, pos)) != -1:
                    pos = idx + 1
                    hit = classify_imm_hit(buf, idx, size_bytes)
                    if hit is None:
                        continue
                    sec_rel, va = buf_start + idx, sec_va + buf_start + idx
                    if va in seen_vas:
                        continue
                    seen_vas.add(va)
                    matches.append({
                        "va": f"0x{va:x}", "instr_va": f"0x{sec_va + buf_start + hit[1]:x}",
                        "file_offset": f"0x{raw_off + sec_rel:x}", "section": sec["name"],
                        "encoding": hit[0], "function": func_scope[0] if func_scope else _lookup_function_at(conn, va),
                    })
                    if len(matches) >= eff_limit:
                        truncated = True
                        break
                if truncated:
                    break
    return {"mode": "imm", "imm": hex(imm_val), "imm_size": size_bytes, "count": len(matches), "truncated": truncated, "matches": matches}


def scan_intersect(
    binary_path: Path, predicates: Sequence[Tuple[str, str]], *, section: Optional[str] = None,
    func: Optional[str] = None, access: str = "all", imm_size: str = "auto",
    window: int = 64, limit: int = _DEFAULT_LIMIT, conn: Optional[sqlite3.Connection] = None,
) -> Dict[str, Any]:
    """Intersect 2+ scan predicates (--disp/--imm/--bytes) by function or +/- window bytes."""
    if len(predicates) < 2:
        raise ValueError("Specify at least 2 predicates (--disp/--imm/--bytes) with --intersect")
    eff_limit, cap = _clamp_limit(limit), min(_HARD_LIMIT * 4, 2000)
    match_sets: List[List[Dict[str, Any]]] = []
    for kind, val in predicates:
        if kind == "bytes":
            res = scan_bytes(binary_path, val, section=section, limit=cap, conn=conn, _hard_limit=cap)
        elif kind == "disp":
            res = scan_disp(binary_path, val, section=section, func=func, access=access, limit=cap, conn=conn, _hard_limit=cap)
        elif kind == "imm":
            res = scan_imm(binary_path, val, imm_size=imm_size, section=section, func=func, limit=cap, conn=conn, _hard_limit=cap)
        else:
            raise ValueError(f"Unsupported intersect predicate kind: '{kind}'")
        match_sets.append(res["matches"])
    out = intersect_match_sets(match_sets, window=window, limit=eff_limit)
    out["predicates"] = [{"kind": k, "value": v} for k, v in predicates]
    return out


def _dump_vtable_slots(binary_path: Path, sec_info: Any, vt_va: int, limit: int, conn: Optional[sqlite3.Connection]) -> List[Dict[str, Any]]:
    ptr_size, ptr_fmt = (8, "<Q") if sec_info.is_64bit else (4, "<I")
    code_ranges = [(int(sec_info.image_base) + int(s["rva"]), int(sec_info.image_base) + int(s["rva"]) + int(s["virtual_size"])) for s in sec_info.sections if s.get("is_code")]
    vt_off = next((int(s["raw_offset"]) + (vt_va - (int(sec_info.image_base) + int(s["rva"]))) for s in sec_info.sections if int(sec_info.image_base) + int(s["rva"]) <= vt_va < int(sec_info.image_base) + int(s["rva"]) + int(s["raw_size"])), None)
    if vt_off is None:
        return []
    slots: List[Dict[str, Any]] = []
    with open(binary_path, "rb") as fh:
        fh.seek(vt_off)
        for idx in range(limit):
            raw = fh.read(ptr_size)
            if len(raw) < ptr_size:
                break
            target_va = struct.unpack(ptr_fmt, raw)[0]
            if not any(lo <= target_va < hi for lo, hi in code_ranges):
                break
            slots.append({"index": idx, "slot_va": f"0x{vt_va + idx * ptr_size:x}", "target_va": f"0x{target_va:x}", "function": _lookup_function_at(conn, target_va)})
    return slots


def scan_vtable(binary_path: Path, vtable_arg: str, *, limit: int = _DEFAULT_LIMIT, conn: Optional[sqlite3.Connection] = None) -> Dict[str, Any]:
    """Dump bounded vtable pointer slots by hex VA or SQLite rtti_classes class name."""
    eff_limit, sec_info, vt_va = _clamp_limit(limit), parse_binary_sections(binary_path), parse_int_address(vtable_arg)
    is_hex_va = vt_va is not None and (vtable_arg.strip().lower().startswith("0x") or all(c in "0123456789abcdefABCDEF" for c in vtable_arg.strip()))
    vtables: List[Dict[str, Any]] = []
    if is_hex_va and vt_va is not None:
        vtables.append({"class": _lookup_rtti_by_va(conn, vt_va), "vtable_va": f"0x{vt_va:x}", "slots": _dump_vtable_slots(binary_path, sec_info, vt_va, eff_limit, conn)})
    else:
        if conn is None:
            raise ValueError("Dirtyroom SQLite database required for class name vtable lookup")
        cur = conn.cursor()
        schema = _rtti_schema(cur)
        like_pat = f"%{vtable_arg}%"
        rows = cur.execute(f"SELECT {schema[0]}, {schema[2]} FROM rtti_classes WHERE {schema[1]} LIMIT ?", (like_pat, like_pat, eff_limit) if "OR" in schema[1] else (like_pat, eff_limit)).fetchall() if schema else []
        for cls_name, raw_vt in rows:
            if (parsed_vt := parse_int_address(raw_vt)) is not None:
                vtables.append({"class": str(cls_name), "vtable_va": f"0x{parsed_vt:x}", "slots": _dump_vtable_slots(binary_path, sec_info, parsed_vt, eff_limit, conn)})
    return {"mode": "vtable", "query": vtable_arg, "count": len(vtables), "vtables": vtables}


def _print_compact_vtables(res: Dict[str, Any]) -> None:
    if not res["vtables"]:
        print(f"vtable '{res['query']}': 0 match(es)")
        return
    for vt in res["vtables"]:
        cls_tag = f" ({vt['class']})" if vt.get("class") else ""
        print(f"vtable {vt['vtable_va']}{cls_tag} [{len(vt['slots'])} slots]")
        base_va = int(vt["vtable_va"], 16)
        for sl in vt["slots"]:
            fn = f"  {sl['function']}" if sl.get("function") else ""
            print(f"  [{sl['index']:02d}] +0x{int(sl['slot_va'], 16) - base_va:02x}  {sl['slot_va']} -> {sl['target_va']}{fn}")


def execute_cmd_vtable(args: argparse.Namespace, conn: Optional[sqlite3.Connection] = None) -> int:
    """CLI handler for first-class 'agyis re vtable' subcommand (compact, no banners)."""
    query = getattr(args, "query", None) or getattr(args, "vtable", None)
    if not query:
        print(theme.badge("FAIL", "Specify a vtable hex VA or RTTI class name.", stream=sys.stderr), file=sys.stderr)
        return 1
    root, owned = get_dirtyroom_root(), conn is None
    db_conn = get_dirtyroom_db(root) if (owned and root) else conn
    try:
        bin_path = _resolve_binary_for_scan(args, root, db_conn)
        if not bin_path or not bin_path.is_file():
            print(theme.badge("FAIL", f"Binary not found: {getattr(args, 'binary', None) or '(auto)'}", stream=sys.stderr), file=sys.stderr)
            return 1
        res = scan_vtable(bin_path, str(query), limit=getattr(args, "limit", _DEFAULT_LIMIT), conn=db_conn)
    except ValueError as exc:
        print(theme.badge("FAIL", str(exc), stream=sys.stderr), file=sys.stderr)
        return 1
    finally:
        if owned and db_conn is not None:
            db_conn.close()
    print(json.dumps(res, indent=2)) if getattr(args, "json", False) else _print_compact_vtables(res)
    return 0


def execute_cmd_scan(args: argparse.Namespace) -> int:
    """CLI handler for 'agyis re scan' (v2: --bytes, --disp, --imm, --intersect, --vtable)."""
    root = get_dirtyroom_root()
    conn = get_dirtyroom_db(root) if root else None
    try:
        bin_path = _resolve_binary_for_scan(args, root, conn)
        if not bin_path or not bin_path.is_file():
            print(theme.badge("FAIL", f"Binary not found: {getattr(args, 'binary', None) or '(auto)'}", stream=sys.stderr), file=sys.stderr)
            return 1
        limit, section, func = getattr(args, "limit", _DEFAULT_LIMIT), getattr(args, "section", None), getattr(args, "func", None)
        access, imm_size = getattr(args, "access", "all") or "all", getattr(args, "imm_size", "auto") or "auto"
        b_list, d_list, i_list = _as_str_list(getattr(args, "bytes", None)), _as_str_list(getattr(args, "disp", None)), _as_str_list(getattr(args, "imm", None))
        if getattr(args, "intersect", False):
            preds = [("bytes", b) for b in b_list] + [("disp", d) for d in d_list] + [("imm", i) for i in i_list]
            res = scan_intersect(bin_path, preds, section=section, func=func, access=access, imm_size=imm_size, window=getattr(args, "window", 64), limit=limit, conn=conn)
        elif b_list:
            res = scan_bytes(bin_path, b_list[0], section=section, limit=limit, conn=conn)
        elif d_list:
            res = scan_disp(bin_path, d_list[0], section=section, func=func, access=access, limit=limit, conn=conn)
        elif i_list:
            res = scan_imm(bin_path, i_list[0], imm_size=imm_size, section=section, func=func, limit=limit, conn=conn)
        elif getattr(args, "vtable", None):
            res = scan_vtable(bin_path, args.vtable, limit=limit, conn=conn)
        else:
            print(theme.badge("FAIL", "Specify one of --bytes, --disp, --imm, or --vtable.", stream=sys.stderr), file=sys.stderr)
            return 1
    except ValueError as exc:
        print(theme.badge("FAIL", str(exc), stream=sys.stderr), file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()
    if getattr(args, "json", False):
        print(json.dumps(res, indent=2))
        return 0
    if res["mode"] == "vtable":
        _print_compact_vtables(res)
        return 0
    print(f"scan {res['mode']}: {res['count']} match(es)")
    if res["mode"] == "intersect":
        for it in res["intersections"]:
            print(f"  [{it['match_basis']}] {it['first_va']} ({it['function'] or it['section']}, dist={it['min_distance']}B)")
    else:
        for m in res["matches"]:
            print(f"  {m['va']} ({m['section']} @ {m['file_offset']})" + (f" [{m['access']}]" if m.get("access") else "") + (f" in {m['function']}" if m.get("function") else "") + (f" | {m['disasm']}" if m.get("disasm") else ""))
    if res.get("truncated"):
        print(f"  ... truncated at limit={_clamp_limit(getattr(args, 'limit', _DEFAULT_LIMIT))}")
    return 0
