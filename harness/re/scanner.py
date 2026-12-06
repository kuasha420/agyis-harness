# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Bounded Binary Byte-Pattern, ModRM Displacement & Vtable Scanner (PSL-RE-001).
Provides sub-second chunked streaming scans with SQLite symbol attribution.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import sqlite3
import struct
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

from harness.re.address import parse_binary_sections, parse_int_address
from harness.re.scaffold import get_dirtyroom_db, get_dirtyroom_root, resolve_binary_path
from harness.utils import theme

_CHUNK_BYTES = 1024 * 1024
_DEFAULT_LIMIT = 50
_HARD_LIMIT = 500


def _clamp_limit(limit: Optional[int]) -> int:
    if limit is None:
        return _DEFAULT_LIMIT
    return max(1, min(int(limit), _HARD_LIMIT))


def _parse_hex_pattern(pattern_str: str) -> List[Optional[int]]:
    """Parse hex byte pattern like '48 8B ?? 00' or '0x48,0x8b' into byte/None list."""
    cleaned = pattern_str.strip().replace(",", " ").replace("\\x", " ")
    tokens = cleaned.split()
    if len(tokens) == 1 and not tokens[0].lower().startswith("0x") and len(tokens[0]) > 2 and len(tokens[0]) % 2 == 0:
        tok = tokens[0]
        tokens = [tok[i : i + 2] for i in range(0, len(tok), 2)]
    out: List[Optional[int]] = []
    for tok in tokens:
        t = tok.strip().lower()
        if t in ("?", "??"):
            out.append(None)
            continue
        if t.startswith("0x"):
            t = t[2:]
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
        row = cur.execute(
            "SELECT name FROM functions WHERE address <= ? AND address + size > ? ORDER BY address DESC LIMIT 1",
            (va, va),
        ).fetchone() or cur.execute("SELECT name FROM functions WHERE address = ? LIMIT 1", (va,)).fetchone()
        return str(row[0]) if row else None
    except sqlite3.Error:
        return None


def _resolve_func_range(
    conn: Optional[sqlite3.Connection],
    func_arg: Optional[str],
) -> Optional[Tuple[str, int, int]]:
    if not func_arg or conn is None:
        return None
    cur = conn.cursor()
    va = parse_int_address(func_arg)
    if va is not None:
        row = cur.execute(
            "SELECT name, address, size FROM functions WHERE address <= ? AND address + size > ? ORDER BY address DESC LIMIT 1",
            (va, va),
        ).fetchone() or cur.execute("SELECT name, address, size FROM functions WHERE address = ? LIMIT 1", (va,)).fetchone()
    else:
        row = cur.execute("SELECT name, address, size FROM functions WHERE name = ? LIMIT 1", (func_arg,)).fetchone()
    if not row or row[1] is None:
        return None
    return str(row[0]), int(row[1]), max(int(row[2] or 0), 1)


def _iter_target_sections(
    sec_info: Any,
    section_filter: Optional[str] = None,
    code_only: bool = False,
) -> List[Dict[str, Any]]:
    return [
        sec for sec in sec_info.sections
        if sec.get("raw_size", 0) > 0
        and (not code_only or sec.get("is_code"))
        and (not section_filter or sec.get("name") == section_filter)
    ]


def _objdump_snippet(binary_path: Path, va: int, arch: Optional[str]) -> Optional[str]:
    objdump_bin = shutil.which("objdump")
    if not objdump_bin:
        return None
    cmd = [objdump_bin, "-d", f"--start-address=0x{max(0, va - 6):x}", f"--stop-address=0x{va + 8:x}"]
    if arch in ("x86", "x86_64"):
        cmd.extend(["-M", "intel"])
    cmd.append(str(binary_path))
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=False, timeout=2.0)
        if res.returncode != 0 or not res.stdout:
            return None
        lines = [ln.strip() for ln in res.stdout.splitlines() if ":\t" in ln]
        return lines[-1] if lines else None
    except (subprocess.SubprocessError, OSError):
        return None


def scan_bytes(
    binary_path: Path,
    pattern_str: str,
    *,
    section: Optional[str] = None,
    limit: int = _DEFAULT_LIMIT,
    conn: Optional[sqlite3.Connection] = None,
) -> Dict[str, Any]:
    """Stream-scan mapped sections in 1 MiB chunks for a hex byte pattern with ?? wildcards."""
    pat = _parse_hex_pattern(pattern_str)
    pat_len = len(pat)
    eff_limit = _clamp_limit(limit)
    sec_info = parse_binary_sections(binary_path)
    targets = _iter_target_sections(sec_info, section_filter=section, code_only=False)

    matches: List[Dict[str, Any]] = []
    truncated = False
    fixed_idx = next((i for i, b in enumerate(pat) if b is not None), None)

    with open(binary_path, "rb") as fh:
        for sec in targets:
            if truncated:
                break
            raw_off = int(sec["raw_offset"])
            raw_size = int(sec["raw_size"])
            sec_va = int(sec_info.image_base) + int(sec["rva"])
            overlap = pat_len - 1
            pos = 0
            tail = b""
            fh.seek(raw_off)
            while pos < raw_size:
                to_read = min(_CHUNK_BYTES, raw_size - pos)
                chunk = fh.read(to_read)
                if not chunk:
                    break
                buf = tail + chunk
                buf_start_off = pos - len(tail)
                max_i = len(buf) - pat_len
                if max_i >= 0:
                    i = 0
                    while i <= max_i:
                        if fixed_idx is not None:
                            found = buf.find(bytes([pat[fixed_idx]]), i + fixed_idx, max_i + fixed_idx + 1)  # type: ignore[arg-type]
                            if found == -1:
                                break
                            i = found - fixed_idx
                        if all(pat[k] is None or buf[i + k] == pat[k] for k in range(pat_len)):
                            sec_rel = buf_start_off + i
                            va = sec_va + sec_rel
                            matches.append({"va": f"0x{va:x}", "file_offset": f"0x{raw_off + sec_rel:x}", "section": sec["name"], "function": _lookup_function_at(conn, va)})
                            if len(matches) >= eff_limit:
                                truncated = True
                                break
                        i += 1
                if truncated:
                    break
                pos += len(chunk)
                tail = buf[-overlap:] if overlap > 0 and len(buf) >= overlap else buf
    return {"mode": "bytes", "pattern": pattern_str, "count": len(matches), "truncated": truncated, "matches": matches}


def scan_disp(
    binary_path: Path,
    disp_str: str,
    *,
    section: Optional[str] = None,
    func: Optional[str] = None,
    limit: int = _DEFAULT_LIMIT,
    conn: Optional[sqlite3.Connection] = None,
) -> Dict[str, Any]:
    """Scan executable sections for x86/x86_64 ModRM disp32 (mod=10) or disp8 (mod=01) offsets."""
    disp_val = parse_int_address(disp_str)
    if disp_val is None:
        raise ValueError(f"Invalid displacement value: '{disp_str}'")
    eff_limit = _clamp_limit(limit)
    sec_info = parse_binary_sections(binary_path)
    targets = _iter_target_sections(sec_info, section_filter=section, code_only=True)

    func_scope = _resolve_func_range(conn, func) if func else None
    if func and func_scope is None:
        raise ValueError(f"Function '{func}' not found in dirtyroom SQLite index")

    disp32_bytes = struct.pack("<i" if disp_val < 0 else "<I", disp_val & 0xFFFFFFFF)
    check_disp8 = -128 <= disp_val <= 127
    disp8_byte = (disp_val & 0xFF) if check_disp8 else None

    matches: List[Dict[str, Any]] = []
    truncated = False

    with open(binary_path, "rb") as fh:
        for sec in targets:
            if truncated:
                break
            raw_off = int(sec["raw_offset"])
            raw_size = int(sec["raw_size"])
            sec_va = int(sec_info.image_base) + int(sec["rva"])
            scan_start = 0
            scan_end = raw_size
            if func_scope is not None:
                _, f_va, f_size = func_scope
                if f_va + f_size <= sec_va or f_va >= sec_va + raw_size:
                    continue
                scan_start = max(0, f_va - sec_va)
                scan_end = min(raw_size, (f_va + f_size) - sec_va)

            fh.seek(raw_off + scan_start)
            buf = fh.read(max(0, scan_end - scan_start))
            for i in range(1, len(buf)):
                hit_kind: Optional[str] = None
                if i + 4 <= len(buf) and buf[i : i + 4] == disp32_bytes:
                    modrm = buf[i - 1]
                    if (modrm >> 6) == 0b10 and (modrm & 0x07) != 0x04:
                        hit_kind = "disp32"
                    elif i >= 2:
                        modrm_sib = buf[i - 2]
                        if (modrm_sib >> 6) == 0b10 and (modrm_sib & 0x07) == 0x04:
                            hit_kind = "disp32+sib"
                if hit_kind is None and disp8_byte is not None and buf[i] == disp8_byte:
                    modrm = buf[i - 1]
                    if (modrm >> 6) == 0b01 and (modrm & 0x07) != 0x04:
                        hit_kind = "disp8"
                    elif i >= 2:
                        modrm_sib = buf[i - 2]
                        if (modrm_sib >> 6) == 0b01 and (modrm_sib & 0x07) == 0x04:
                            hit_kind = "disp8+sib"
                if hit_kind:
                    sec_rel = scan_start + i
                    va = sec_va + sec_rel
                    entry: Dict[str, Any] = {
                        "va": f"0x{va:x}",
                        "file_offset": f"0x{raw_off + sec_rel:x}",
                        "section": sec["name"],
                        "encoding": hit_kind,
                        "function": func_scope[0] if func_scope else _lookup_function_at(conn, va),
                    }
                    if len(matches) < 20:
                        snip = _objdump_snippet(binary_path, va, sec_info.architecture)
                        if snip:
                            entry["disasm"] = snip
                    matches.append(entry)
                    if len(matches) >= eff_limit:
                        truncated = True
                        break
    return {"mode": "disp", "disp": f"0x{disp_val:x}", "count": len(matches), "truncated": truncated, "matches": matches}


def _dump_vtable_slots(
    binary_path: Path,
    sec_info: Any,
    vt_va: int,
    limit: int,
    conn: Optional[sqlite3.Connection],
) -> List[Dict[str, Any]]:
    ptr_size = 8 if sec_info.is_64bit else 4
    ptr_fmt = "<Q" if sec_info.is_64bit else "<I"
    code_ranges = [
        (int(sec_info.image_base) + int(s["rva"]), int(sec_info.image_base) + int(s["rva"]) + int(s["virtual_size"]))
        for s in sec_info.sections
        if s.get("is_code")
    ]
    vt_off: Optional[int] = None
    for s in sec_info.sections:
        s_va = int(sec_info.image_base) + int(s["rva"])
        s_raw = int(s["raw_size"])
        if s_va <= vt_va < s_va + s_raw:
            vt_off = int(s["raw_offset"]) + (vt_va - s_va)
            break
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


def scan_vtable(
    binary_path: Path,
    vtable_arg: str,
    *,
    limit: int = _DEFAULT_LIMIT,
    conn: Optional[sqlite3.Connection] = None,
) -> Dict[str, Any]:
    """Dump bounded vtable pointer slots by hex VA or SQLite rtti_classes class name."""
    eff_limit = _clamp_limit(limit)
    sec_info = parse_binary_sections(binary_path)
    vt_va = parse_int_address(vtable_arg)
    is_hex_va = vt_va is not None and (
        vtable_arg.strip().lower().startswith("0x")
        or all(ch in "0123456789abcdefABCDEF" for ch in vtable_arg.strip())
    )
    vtables: List[Dict[str, Any]] = []
    if is_hex_va and vt_va is not None:
        slots = _dump_vtable_slots(binary_path, sec_info, vt_va, eff_limit, conn)
        vtables.append({"class": None, "vtable_va": f"0x{vt_va:x}", "slots": slots})
    else:
        if conn is None:
            raise ValueError("Dirtyroom SQLite database required for class name vtable lookup")
        cur = conn.cursor()
        cols = [c[1] for c in cur.execute("PRAGMA table_info(rtti_classes)").fetchall()]
        like_pat = f"%{vtable_arg}%"
        rows: List[Tuple[str, Any]] = []
        if "class_name" in cols:
            vt_col = "vtable_addr" if "vtable_addr" in cols else "vtable_address"
            name_expr = "COALESCE(demangled_name, class_name)" if "demangled_name" in cols else "class_name"
            where = "demangled_name LIKE ? OR class_name LIKE ?" if "demangled_name" in cols else "class_name LIKE ?"
            params = (like_pat, like_pat, eff_limit) if "demangled_name" in cols else (like_pat, eff_limit)
            rows = cur.execute(f"SELECT {name_expr}, {vt_col} FROM rtti_classes WHERE {where} LIMIT ?", params).fetchall()
        elif "name" in cols:
            vt_col = "vtable_address" if "vtable_address" in cols else "vtable_addr"
            rows = cur.execute(f"SELECT name, {vt_col} FROM rtti_classes WHERE name LIKE ? LIMIT ?", (like_pat, eff_limit)).fetchall()
        for cls_name, raw_vt in rows:
            parsed_vt = parse_int_address(raw_vt)
            if parsed_vt is None:
                continue
            slots = _dump_vtable_slots(binary_path, sec_info, parsed_vt, eff_limit, conn)
            vtables.append({"class": str(cls_name), "vtable_va": f"0x{parsed_vt:x}", "slots": slots})
    return {"mode": "vtable", "query": vtable_arg, "count": len(vtables), "vtables": vtables}


def execute_cmd_scan(args: argparse.Namespace) -> int:
    """CLI handler for 'agyis re scan'."""
    root = get_dirtyroom_root()
    conn = get_dirtyroom_db(root) if root else None
    try:
        bin_arg = getattr(args, "binary", None)
        if not bin_arg and conn is not None:
            try:
                row = conn.execute("SELECT name FROM binaries ORDER BY id LIMIT 1").fetchone()
                if row:
                    bin_arg = str(row[0])
            except sqlite3.Error:
                pass
        bin_path = resolve_binary_path(bin_arg, dirtyroom_root=root) if bin_arg else resolve_binary_path(dirtyroom_root=root)
        if not bin_path or not bin_path.is_file():
            print(theme.badge("FAIL", f"Binary not found: {bin_arg or '(auto)'}", stream=sys.stderr), file=sys.stderr)
            return 1
        limit = getattr(args, "limit", _DEFAULT_LIMIT)
        section = getattr(args, "section", None)
        if getattr(args, "bytes", None):
            res = scan_bytes(bin_path, args.bytes, section=section, limit=limit, conn=conn)
        elif getattr(args, "disp", None) is not None:
            res = scan_disp(bin_path, args.disp, section=section, func=getattr(args, "func", None), limit=limit, conn=conn)
        elif getattr(args, "vtable", None):
            res = scan_vtable(bin_path, args.vtable, limit=limit, conn=conn)
        else:
            print(theme.badge("FAIL", "Specify one of --bytes, --disp, or --vtable.", stream=sys.stderr), file=sys.stderr)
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

    print(theme.banner(f"Agyis RE Scan ({res['mode']}) — {res['count']} match(es)"))
    if res["mode"] == "vtable":
        for vt in res["vtables"]:
            print(f"Vtable {vt['vtable_va']}" + (f" ({vt['class']})" if vt.get("class") else ""))
            for sl in vt["slots"]:
                fn = f" [{sl['function']}]" if sl.get("function") else ""
                print(f"  [{sl['index']:02d}] {sl['slot_va']} -> {sl['target_va']}{fn}")
    else:
        for m in res["matches"]:
            fn = f" in {m['function']}" if m.get("function") else ""
            extra = f" | {m['disasm']}" if m.get("disasm") else ""
            print(f"  {m['va']} ({m['section']} @ {m['file_offset']}){fn}{extra}")
        if res.get("truncated"):
            print(f"  ... truncated at limit={_clamp_limit(getattr(args, 'limit', _DEFAULT_LIMIT))}")
    return 0
