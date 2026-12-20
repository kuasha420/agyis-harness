# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Sub-millisecond pure-stdlib binary memory reader for `agyis re read` (PSL-RE-001)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import struct
import sys
from typing import Any, BinaryIO, Dict, List, Optional, Sequence, Tuple

from harness.re.address import PESectionInfo, _classify_address, parse_binary_sections
from harness.re.address_symbols import correlate_address_symbol
from harness.re.cli_helpers import parse_va_or_range
from harness.re.scaffold import resolve_binary_path

MAX_READ_BYTES = 4096
MAX_BATCH_VAS = 64
MAX_DEREF_DEPTH = 4
VALID_READ_MODES = frozenset({
    "hex", "u8", "u16", "u32", "u64", "i32", "f32", "ptr", "cstr", "utf16", "vtable",
})

_SCALAR_SPECS: Dict[str, Tuple[str, int]] = {
    "u8": ("B", 1),
    "u16": ("H", 2),
    "u32": ("I", 4),
    "u64": ("Q", 8),
    "i32": ("i", 4),
    "f32": ("f", 4),
}


def va_to_file_offset(
    sec_info: PESectionInfo,
    va: int,
) -> Tuple[Optional[int], Optional[Dict[str, Any]], int]:
    """Translate VA (or RVA/FileOffset) to (file_offset, section_dict, max_bytes).

    Returns (None, sec, 0) for unmapped addresses or SHT_NOBITS (.bss) sections.
    """
    _, _resolved_va, rva, sec, file_offset = _classify_address(
        va, sec_info.image_base, sec_info.sections
    )
    if sec is None or file_offset is None or sec.get("raw_size", 0) <= 0:
        return None, sec, 0
    sec_delta = rva - sec["rva"]
    max_bytes = max(0, int(sec["raw_size"]) - sec_delta)
    if max_bytes <= 0:
        return None, sec, 0
    return file_offset, sec, max_bytes


_DEFAULT_LENS = {"hex": 64, "cstr": 256, "utf16": 256}


def _default_read_length(as_type: str, ptr_size: int) -> int:
    if as_type in _DEFAULT_LENS:
        return _DEFAULT_LENS[as_type]
    if as_type == "vtable":
        return 32 * ptr_size
    return ptr_size if as_type == "ptr" else _SCALAR_SPECS[as_type][1]


def _find_section_for_va(sec_info: PESectionInfo, va: int) -> Optional[Dict[str, Any]]:
    _, _, _, sec, _ = _classify_address(va, sec_info.image_base, sec_info.sections)
    return sec


def _deref_chain_resolve(
    fh: BinaryIO,
    sec_info: PESectionInfo,
    start_va: int,
    deref: int,
    ptr_fmt: str,
    ptr_size: int,
) -> Tuple[int, List[str], Optional[Dict[str, Any]]]:
    """Follow up to `deref` pointer indirections, returning (final_va, chain, error_or_None)."""
    cur_va = start_va
    chain: List[str] = []
    for _ in range(deref):
        chain.append(f"0x{cur_va:x}")
        if cur_va == 0:
            return cur_va, chain, {"error": "deref target 0x0 is null or unmapped", "section": None}
        fo, sec, avail = va_to_file_offset(sec_info, cur_va)
        if fo is None or avail < ptr_size:
            return cur_va, chain, {"error": f"deref target 0x{cur_va:x} is null or unmapped", "section": sec["name"] if sec else None}
        fh.seek(fo)
        raw_ptr = fh.read(ptr_size)
        if len(raw_ptr) < ptr_size:
            return cur_va, chain, {"error": f"deref target 0x{cur_va:x} is truncated or unmapped", "section": sec["name"] if sec else None}
        cur_va = int(struct.unpack(ptr_fmt, raw_ptr)[0])
        if cur_va == 0:
            return cur_va, chain, {"error": "deref target 0x0 is null or unmapped", "section": None}
    chain.append(f"0x{cur_va:x}")
    return cur_va, chain, None


def _decode_cstr(raw: bytes) -> Dict[str, Any]:
    nul = raw.find(b"\x00")
    terminated = nul != -1
    chunk = raw[:nul] if terminated else raw
    text = chunk.decode("utf-8", errors="replace")
    return {"value": text, "terminated": terminated, "byte_len": len(chunk)}


def _decode_utf16(raw: bytes, endian: str) -> Dict[str, Any]:
    even_len = len(raw) - (len(raw) % 2)
    end_idx = even_len
    terminated = False
    for idx in range(0, even_len, 2):
        if raw[idx : idx + 2] == b"\x00\x00":
            end_idx = idx
            terminated = True
            break
    chunk = raw[:end_idx]
    codec = "utf-16-le" if endian == "little" else "utf-16-be"
    text = chunk.decode(codec, errors="replace")
    return {"value": text, "terminated": terminated, "byte_len": len(chunk)}


def _decode_vtable(
    raw: bytes,
    base_va: int,
    ptr_fmt: str,
    ptr_size: int,
    sec_info: PESectionInfo,
    bin_name: str,
    conn: Optional[sqlite3.Connection],
) -> Dict[str, Any]:
    slots: List[Dict[str, Any]] = []
    count = len(raw) // ptr_size
    for idx in range(count):
        target_va = int(struct.unpack_from(ptr_fmt, raw, idx * ptr_size)[0])
        target_sec = _find_section_for_va(sec_info, target_va) if target_va else None
        if not target_sec or not target_sec.get("is_code"):
            break
        slot_va = base_va + idx * ptr_size
        sym = correlate_address_symbol(bin_name, target_va, target_sec, db_conn=conn) if conn else None
        fn_name = sym["name"] if sym and sym.get("type") in ("function", "nearest_function") else None
        slots.append({"index": idx, "offset": f"+0x{idx * ptr_size:x}", "slot_va": f"0x{slot_va:x}", "target_va": f"0x{target_va:x}", "section": target_sec.get("name"), "function": fn_name})
    return {"slots": slots, "slot_count": len(slots)}


def _decode_payload(
    raw: bytes,
    as_type: str,
    resolved_va: int,
    endian: str,
    ptr_fmt: str,
    ptr_size: int,
    sec_info: PESectionInfo,
    bin_name: str,
    conn: Optional[sqlite3.Connection],
) -> Dict[str, Any]:
    endian_ch = "<" if endian == "little" else ">"
    if as_type == "hex":
        return {}
    if as_type == "cstr":
        return _decode_cstr(raw)
    if as_type == "utf16":
        return _decode_utf16(raw, endian)
    if as_type == "vtable":
        return _decode_vtable(raw, resolved_va, ptr_fmt, ptr_size, sec_info, bin_name, conn)
    if as_type == "ptr":
        count = len(raw) // ptr_size
        ptrs = [int(struct.unpack_from(ptr_fmt, raw, i * ptr_size)[0]) for i in range(count)]
        hex_ptrs = [f"0x{p:x}" for p in ptrs]
        out: Dict[str, Any] = {"values": hex_ptrs}
        if len(hex_ptrs) == 1:
            out["value"] = hex_ptrs[0]
        if ptrs:
            t_sec = _find_section_for_va(sec_info, ptrs[0])
            sym = correlate_address_symbol(bin_name, ptrs[0], t_sec, db_conn=conn) if conn else None
            if sym is not None:
                out["symbol"] = sym
        return out

    fmt_ch, elem_sz = _SCALAR_SPECS[as_type]
    count = len(raw) // elem_sz
    values = list(struct.unpack_from(f"{endian_ch}{count}{fmt_ch}", raw, 0)) if count else []
    out = {"values": values}
    if len(values) == 1:
        out["value"] = values[0]
    return out


def _unmapped_result(va: int, resolved_va: int, section: Optional[str], as_type: str, chain: List[str], error: str) -> Dict[str, Any]:
    return {"va": f"0x{va:x}", "resolved_va": f"0x{resolved_va:x}", "file_offset": None, "section": section, "mapped": False, "as_type": as_type, "deref_chain": chain, "error": error}


def read_binary_at(
    binary_path: Path,
    va: int,
    *,
    length: Optional[int] = None,
    as_type: str = "hex",
    deref: int = 0,
    endian: str = "little",
    sec_info: Optional[PESectionInfo] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> Dict[str, Any]:
    """Read and decode bytes from a PE/ELF binary at virtual address `va`."""
    if as_type not in VALID_READ_MODES:
        raise ValueError(f"Unsupported read mode '{as_type}'; expected one of {sorted(VALID_READ_MODES)}")
    if endian not in ("little", "big"):
        raise ValueError(f"Unsupported endian '{endian}'; expected 'little' or 'big'")

    bin_path = Path(binary_path)
    info = sec_info if sec_info is not None else parse_binary_sections(bin_path)
    ptr_size = 8 if info.is_64bit else 4
    ptr_fmt = f"{'<' if endian == 'little' else '>'}{'Q' if info.is_64bit else 'I'}"
    clamped_deref = max(0, min(int(deref), MAX_DEREF_DEPTH))

    with open(bin_path, "rb") as fh:
        resolved_va, chain, deref_err = _deref_chain_resolve(fh, info, int(va), clamped_deref, ptr_fmt, ptr_size)
        if deref_err is not None:
            return _unmapped_result(int(va), resolved_va, deref_err["section"], as_type, chain, deref_err["error"])
        fo, sec, avail = va_to_file_offset(info, resolved_va)
        if fo is None or sec is None:
            reason = (
                f"address 0x{resolved_va:x} is in virtual-only section '{sec['name']}' (.bss / raw_size=0)"
                if sec is not None and sec.get("raw_size", 0) == 0
                else f"address 0x{resolved_va:x} is unmapped"
            )
            return _unmapped_result(int(va), resolved_va, sec["name"] if sec else None, as_type, chain, reason)
        req_len = max(1, min(_default_read_length(as_type, ptr_size) if length is None else int(length), MAX_READ_BYTES))
        fh.seek(fo)
        raw = fh.read(min(req_len, avail))

    decoded = _decode_payload(raw, as_type, resolved_va, endian, ptr_fmt, ptr_size, info, bin_path.name, conn)
    result: Dict[str, Any] = {
        "va": f"0x{int(va):x}", "resolved_va": f"0x{resolved_va:x}", "file_offset": f"0x{fo:x}",
        "section": sec.get("name"), "mapped": True, "as_type": as_type, "deref_chain": chain,
        "bytes_read": len(raw), "raw_hex": raw.hex(),
    }
    result.update(decoded)
    return result


def read_binary_batch(
    binary_path: Path,
    targets: Sequence[Tuple[int, Optional[int]]],
    *,
    length: Optional[int] = None,
    as_type: str = "hex",
    deref: int = 0,
    endian: str = "little",
    conn: Optional[sqlite3.Connection] = None,
) -> List[Dict[str, Any]]:
    """Read one or more (va, optional_range_len) targets from a single parsed binary."""
    if not targets:
        raise ValueError("At least one target address is required")
    if len(targets) > MAX_BATCH_VAS:
        raise ValueError(f"Batch size {len(targets)} exceeds MAX_BATCH_VAS ({MAX_BATCH_VAS})")

    bin_path = Path(binary_path)
    info = parse_binary_sections(bin_path)
    return [
        read_binary_at(
            bin_path,
            va,
            length=range_len if range_len is not None else length,
            as_type=as_type,
            deref=deref,
            endian=endian,
            sec_info=info,
            conn=conn,
        )
        for va, range_len in targets
    ]


def _format_hexdump_lines(raw: bytes, base_va: int) -> List[str]:
    lines: List[str] = []
    for off in range(0, len(raw), 16):
        chunk = raw[off : off + 16]
        hex_cols = " ".join(f"{b:02x}" for b in chunk)
        ascii_col = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"  0x{base_va + off:08x}: {hex_cols:<47}  |{ascii_col}|")
    return lines


def _format_read_text(res: Dict[str, Any]) -> str:
    if not res.get("mapped"):
        return f"{res['va']}: unmapped ({res.get('error', 'unknown error')})"
    header = f"{res['resolved_va']} ({res['section']} @ fo={res['file_offset']}, {res['bytes_read']} bytes, {res['as_type']})"
    as_type = res["as_type"]
    if as_type == "hex":
        raw = bytes.fromhex(res.get("raw_hex", ""))
        base_va = int(res["resolved_va"], 16)
        return "\n".join([header + ":", *_format_hexdump_lines(raw, base_va)])
    if as_type in ("cstr", "utf16"):
        return f"{header}: \"{res.get('value', '')}\""
    if as_type == "vtable":
        lines = [f"{header} [{res.get('slot_count', 0)} slots]:"]
        for slot in res.get("slots", []):
            fn = f"  {slot['function']}" if slot.get("function") else ""
            lines.append(f"  [{slot['index']:02d}] {slot['offset']}  {slot['slot_va']} -> {slot['target_va']}{fn}")
        return "\n".join(lines)
    sym = res.get("symbol")
    sym_str = f" ({sym.get('name')}{sym.get('delta_str', '')})" if sym and sym.get("name") else ""
    if "value" in res:
        return f"{header}: {res['value']}{sym_str}"
    return f"{header}: {res.get('values', [])}{sym_str}"


def execute_cmd_read(args: argparse.Namespace, conn: Optional[sqlite3.Connection] = None) -> int:
    """CLI handler for `agyis re read`."""
    bin_path = resolve_binary_path(getattr(args, "binary", None))
    if bin_path is None or not bin_path.is_file():
        sys.stderr.write("error: target binary not found (specify --binary <name>)\n")
        return 1

    raw_targets = getattr(args, "targets", None) or getattr(args, "va", None) or []
    if isinstance(raw_targets, str):
        raw_targets = [raw_targets]
    if not raw_targets:
        sys.stderr.write("error: at least one virtual address or range is required\n")
        return 1

    try:
        parsed_targets = [parse_va_or_range(t, max_span=MAX_READ_BYTES) for t in raw_targets]
        results = read_binary_batch(
            bin_path,
            parsed_targets,
            length=getattr(args, "length", None),
            as_type=getattr(args, "as_type", "hex"),
            deref=getattr(args, "deref", 0),
            endian=getattr(args, "endian", "little"),
            conn=conn,
        )
    except (ValueError, OSError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1

    if getattr(args, "json", False):
        if len(results) == 1:
            sys.stdout.write(json.dumps(results[0], indent=2) + "\n")
            return 0 if results[0].get("mapped") else 1
        payload = {"batch": True, "binary": bin_path.name, "count": len(results), "results": results}
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
        return 0 if any(r.get("mapped") for r in results) else 1

    for idx, res in enumerate(results):
        if idx > 0:
            sys.stdout.write("\n")
        sys.stdout.write(_format_read_text(res) + "\n")
    return 0 if any(r.get("mapped") for r in results) else 1


__all__ = [
    "MAX_BATCH_VAS", "MAX_DEREF_DEPTH", "MAX_READ_BYTES", "VALID_READ_MODES",
    "execute_cmd_read", "read_binary_at", "read_binary_batch", "va_to_file_offset",
]
