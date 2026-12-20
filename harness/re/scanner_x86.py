# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Pure byte-level x86/x86-64 decoders & match intersection (PSL-RE-001, zero I/O)."""

from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Sequence, Tuple

_LEGACY_PREFIXES = frozenset({0x26, 0x2E, 0x36, 0x3E, 0x64, 0x65, 0x66, 0x67, 0xF0, 0xF2, 0xF3})
_STORE_OP1 = frozenset({0x88, 0x89, 0x00, 0x01, 0x08, 0x09, 0x10, 0x11, 0x18, 0x19, 0x20, 0x21, 0x28, 0x29, 0x30, 0x31})
_LOAD_OP1 = frozenset({
    0x8A, 0x8B, 0x8D, 0x63, 0x38, 0x39, 0x3A, 0x3B, 0x84, 0x85,
    0x02, 0x03, 0x0A, 0x0B, 0x12, 0x13, 0x1A, 0x1B, 0x22, 0x23, 0x2A, 0x2B, 0x32, 0x33,
})
_STORE_OP2 = frozenset({0x11, 0x29, 0x7F, 0xD6, 0xB0, 0xB1, 0xC0, 0xC1, *range(0x90, 0xA0)})
_LOAD_OP2 = frozenset({0x10, 0x28, 0x6F, 0xB6, 0xB7, 0xBE, 0xBF, *range(0x40, 0x50)})
_DIRECT_IMM32_OPS = frozenset({0x68, 0x05, 0x0D, 0x15, 0x1D, 0x25, 0x2D, 0x35, 0x3D, 0xA9})
_DIRECT_IMM8_OPS = frozenset({0x6A, *range(0xB0, 0xB8)})
_MODRM_IMM32_OPS = frozenset({0xC7, 0x81, 0x69, 0xF7})
_MODRM_IMM8_OPS = frozenset({0x83, 0x80, 0xC6})
RIP_MODRM_BYTES = (0x05, 0x0D, 0x15, 0x1D, 0x25, 0x2D, 0x35, 0x3D)
_RIP_LOAD_OP2 = frozenset({0x10, 0x28, 0xB6, 0xB7, 0xBE, 0xBF, *range(0x40, 0x50)})
_RIP_STORE_OP2 = frozenset({0x11, 0x29})


def _walk_prefixes(buf: bytes, op_idx: int) -> int:
    """Walk back over optional single REX (0x40..0x4F) and up to 2 legacy prefixes."""
    idx = op_idx - 1 if (op_idx >= 1 and 0x40 <= buf[op_idx - 1] <= 0x4F) else op_idx
    for _ in range(2):
        if idx >= 1 and buf[idx - 1] in _LEGACY_PREFIXES:
            idx -= 1
        else:
            break
    return idx


def _fmt_op_hex(buf: bytes, start: int, end_exclusive: int, reg_suffix: Optional[int] = None) -> str:
    base = " ".join(f"{b:02x}" for b in buf[start:end_exclusive])
    return f"{base} /{reg_suffix}" if reg_suffix is not None else base


def classify_modrm_access(buf: bytes, modrm_idx: int) -> Tuple[str, int, str]:
    """Classify ('read'|'write'|'unknown', instr_start_idx, opcode_hex) for a ModRM byte."""
    if modrm_idx < 1 or modrm_idx >= len(buf):
        return ("unknown", max(0, modrm_idx), "")
    reg = (buf[modrm_idx] >> 3) & 0x07
    op1 = buf[modrm_idx - 1]
    if modrm_idx >= 2 and buf[modrm_idx - 2] == 0x0F and op1 in (_STORE_OP2 | _LOAD_OP2):
        start = _walk_prefixes(buf, modrm_idx - 2)
        return ("write" if op1 in _STORE_OP2 else "read", start, _fmt_op_hex(buf, start, modrm_idx))

    start = _walk_prefixes(buf, modrm_idx - 1)
    if op1 in _STORE_OP1:
        return ("write", start, _fmt_op_hex(buf, start, modrm_idx))
    if op1 in _LOAD_OP1:
        return ("read", start, _fmt_op_hex(buf, start, modrm_idx))
    if op1 in (0xC6, 0xC7):
        return ("write" if reg == 0 else "unknown", start, _fmt_op_hex(buf, start, modrm_idx, reg))
    if op1 in (0x80, 0x81, 0x83):
        return ("read" if reg == 7 else "write", start, _fmt_op_hex(buf, start, modrm_idx, reg))
    if op1 in (0xF6, 0xF7):
        acc = "read" if reg in (0, 1) else ("write" if reg in (2, 3) else "unknown")
        return (acc, start, _fmt_op_hex(buf, start, modrm_idx, reg))
    if op1 in (0xFE, 0xFF):
        acc = "write" if reg in (0, 1) else ("read" if reg in (2, 4, 6) else "unknown")
        return (acc, start, _fmt_op_hex(buf, start, modrm_idx, reg))
    return ("unknown", start, _fmt_op_hex(buf, start, modrm_idx))


def _modrm_matches_distance(buf: bytes, modrm_idx: int, dist: int) -> bool:
    if modrm_idx < 1 or modrm_idx >= len(buf):
        return False
    mod, rm = (buf[modrm_idx] >> 6) & 0x03, buf[modrm_idx] & 0x07
    if dist == 1:
        return mod == 0b11 or (mod == 0b00 and rm not in (4, 5))
    if dist == 2:
        return (mod == 0b01 and rm != 4) or (mod == 0b00 and rm == 4 and modrm_idx + 1 < len(buf) and (buf[modrm_idx + 1] & 7) != 5)
    if dist == 3:
        return mod == 0b01 and rm == 4
    if dist == 5:
        return (mod == 0b10 and rm != 4) or (mod == 0b00 and rm == 5) or (mod == 0b00 and rm == 4 and modrm_idx + 1 < len(buf) and (buf[modrm_idx + 1] & 7) == 5)
    return dist == 6 and mod == 0b10 and rm == 4


def _match_modrm_imm(buf: bytes, imm_idx: int, op_set: frozenset[int], suffix: str) -> Optional[Tuple[str, int]]:
    for dist in (1, 2, 3, 5, 6):
        m_idx = imm_idx - dist
        if m_idx < 1 or not _modrm_matches_distance(buf, m_idx, dist):
            continue
        op = buf[m_idx - 1]
        if op not in op_set:
            continue
        reg = (buf[m_idx] >> 3) & 0x07
        if (op in (0xC6, 0xC7) and reg != 0) or (op == 0xF7 and reg not in (0, 1)):
            continue
        start = _walk_prefixes(buf, m_idx - 1)
        if op in (0xC6, 0xC7):
            tag = f"mov_rm_{suffix}"
        elif op == 0x69:
            tag = f"imul_rm_{suffix}"
        elif op == 0xF7:
            tag = f"test_rm_{suffix}"
        else:
            tag = f"cmp_rm_{suffix}" if (op in (0x80, 0x81, 0x83) and reg == 7) else f"alu_rm_{suffix}"
        return (tag, start)
    return None


def classify_imm_hit(buf: bytes, imm_idx: int, imm_size: int) -> Optional[Tuple[str, int]]:
    """Verify immediate opcode preceding imm_idx; returns (encoding_tag, instr_start) or None."""
    if imm_idx < 1 or imm_idx + imm_size > len(buf):
        return None
    op1 = buf[imm_idx - 1]
    if imm_size == 8:
        return ("mov_r64_imm64", _walk_prefixes(buf, imm_idx - 2)) if (imm_idx >= 2 and 0x48 <= buf[imm_idx - 2] <= 0x4F and 0xB8 <= op1 <= 0xBF) else None
    if imm_size == 4:
        if 0xB8 <= op1 <= 0xBF:
            return None if (imm_idx >= 2 and 0x48 <= buf[imm_idx - 2] <= 0x4F) else ("mov_r32_imm32", _walk_prefixes(buf, imm_idx - 1))
        if op1 in _DIRECT_IMM32_OPS:
            return ("push_imm32" if op1 == 0x68 else "alu_eax_imm32", _walk_prefixes(buf, imm_idx - 1))
        return _match_modrm_imm(buf, imm_idx, _MODRM_IMM32_OPS, "imm32")
    if imm_size == 2:
        if imm_idx >= 2 and buf[imm_idx - 2] == 0x66 and (0xB8 <= op1 <= 0xBF or op1 in _DIRECT_IMM32_OPS):
            tag = "mov_r16_imm16" if 0xB8 <= op1 <= 0xBF else ("push_imm16" if op1 == 0x68 else "alu_ax_imm16")
            return (tag, _walk_prefixes(buf, imm_idx - 1))
        return _match_modrm_imm(buf, imm_idx, _MODRM_IMM32_OPS, "imm16")
    if imm_size == 1:
        if op1 in _DIRECT_IMM8_OPS:
            return ("push_imm8" if op1 == 0x6A else "mov_r8_imm8", _walk_prefixes(buf, imm_idx - 1))
        return _match_modrm_imm(buf, imm_idx, _MODRM_IMM8_OPS, "imm8")
    return None


def decode_rip_rel_at(
    sec_data: bytes,
    modrm_pos: int,
    base_va: int,
    chunk_rel: int,
    target_va: int,
) -> Optional[Tuple[int, str, bool]]:
    """Decode x86-64 RIP-relative ModRM instruction targeting target_va."""
    if modrm_pos < 1 or modrm_pos + 5 > len(sec_data):
        return None
    modrm = sec_data[modrm_pos]
    if (modrm & 0xC7) != 0x05:
        return None
    disp32 = struct.unpack_from("<i", sec_data, modrm_pos + 1)[0]
    delta = target_va - (base_va + chunk_rel + modrm_pos + 5 + disp32)
    if delta not in (0, 1, 4):
        return None
    reg, op1 = (modrm >> 3) & 0x07, sec_data[modrm_pos - 1]
    if delta == 4:
        if modrm_pos + 9 > len(sec_data):
            return None
        xtype = "rip:MOV_STORE" if (op1 == 0xC7 and reg == 0) else (("rip:CMP" if reg == 7 else "rip:MOV_STORE") if op1 == 0x81 else "")
        return (base_va + chunk_rel + _walk_prefixes(sec_data, modrm_pos - 1), xtype, False) if xtype else None
    if delta == 1:
        if modrm_pos + 6 > len(sec_data):
            return None
        xtype = "rip:MOV_STORE" if (op1 == 0xC6 and reg == 0) else (("rip:CMP" if reg == 7 else "rip:MOV_STORE") if op1 in (0x80, 0x83) else "")
        return (base_va + chunk_rel + _walk_prefixes(sec_data, modrm_pos - 1), xtype, False) if xtype else None
    if modrm_pos >= 2 and sec_data[modrm_pos - 2] == 0x0F and op1 in (_RIP_LOAD_OP2 | _RIP_STORE_OP2):
        xtype = "rip:MOV_LOAD" if op1 in _RIP_LOAD_OP2 else "rip:MOV_STORE"
        return (base_va + chunk_rel + _walk_prefixes(sec_data, modrm_pos - 2), xtype, False)
    if op1 == 0x8D:
        xtype, is_br = "rip:LEA", False
    elif op1 in (0x8B, 0x8A, 0x63):
        xtype, is_br = "rip:MOV_LOAD", False
    elif op1 in (0x89, 0x88):
        xtype, is_br = "rip:MOV_STORE", False
    elif op1 in (0x3B, 0x39, 0x85, 0x3A, 0x38, 0x84):
        xtype, is_br = "rip:CMP", False
    elif op1 == 0xFF and reg in (2, 4, 6):
        xtype, is_br = {2: ("code:CALL_RIP", True), 4: ("code:JMP_RIP", True), 6: ("rip:PUSH", False)}[reg]
    else:
        return None
    return (base_va + chunk_rel + _walk_prefixes(sec_data, modrm_pos - 1), xtype, is_br)


def _va_int(match: Dict[str, Any]) -> int:
    raw = match["va"]
    return int(raw, 0) if isinstance(raw, str) else int(raw)


def _min_group_span(per_pred_groups: Sequence[Sequence[Dict[str, Any]]]) -> Tuple[int, int]:
    tagged = sorted((_va_int(m), k) for k, grp in enumerate(per_pred_groups) for m in grp)
    num_k, counts, covered, left = len(per_pred_groups), [0] * len(per_pred_groups), 0, 0
    best_span, best_first = -1, (tagged[0][0] if tagged else 0)
    for r_va, r_k in tagged:
        covered += 1 if counts[r_k] == 0 else 0
        counts[r_k] += 1
        while covered == num_k:
            l_va, l_k = tagged[left]
            if best_span == -1 or r_va - l_va < best_span:
                best_span, best_first = r_va - l_va, l_va
            counts[l_k] -= 1
            covered -= 1 if counts[l_k] == 0 else 0
            left += 1
    return (max(0, best_span), best_first)


def _sweep_section_proximity(
    sec: str,
    lists: List[List[Tuple[int, Dict[str, Any]]]],
    window: int,
    max_emit: int,
) -> List[Dict[str, Any]]:
    k, out = len(lists), []
    if k == 2:
        a_list, b_list, j_lo = lists[0], lists[1], 0
        for va_a, m_a in a_list:
            while j_lo < len(b_list) and va_a - b_list[j_lo][0] > window:
                j_lo += 1
            j = j_lo
            while j < len(b_list) and b_list[j][0] - va_a <= window:
                va_b, m_b = b_list[j]
                out.append({"match_basis": "window", "function": m_a.get("function") or m_b.get("function"), "section": sec, "min_distance": abs(va_a - va_b), "first_va": f"0x{min(va_a, va_b):x}", "hits": [[m_a], [m_b]]})
                if len(out) >= max_emit:
                    return out
                j += 1
        return out
    ptrs = [0] * k
    while all(ptrs[i] < len(lists[i]) for i in range(k)):
        vas = [lists[i][ptrs[i]][0] for i in range(k)]
        lo, hi = min(vas), max(vas)
        if hi - lo <= window:
            chosen = [lists[i][ptrs[i]][1] for i in range(k)]
            out.append({"match_basis": "window", "function": next((m.get("function") for m in chosen if m.get("function")), None), "section": sec, "min_distance": hi - lo, "first_va": f"0x{lo:x}", "hits": [[m] for m in chosen]})
            if len(out) >= max_emit:
                return out
        ptrs[vas.index(lo)] += 1
    return out


def intersect_match_sets(
    match_sets: Sequence[Sequence[Dict[str, Any]]],
    *,
    window: int = 64,
    limit: int = 50,
    window_only: bool = False,
) -> Dict[str, Any]:
    """Intersect 2+ predicate match sets by SQLite function grouping, then +/- window sweep."""
    num_preds = len(match_sets)
    if num_preds < 2:
        raise ValueError("intersect_match_sets requires at least 2 predicate match sets")
    eff_window, eff_limit = max(0, int(window)), max(1, int(limit))
    intersections: List[Dict[str, Any]] = []
    common_funcs: set[str] = set()
    if not window_only:
        fgroups: List[Dict[str, List[Dict[str, Any]]]] = []
        for mset in match_sets:
            grp: Dict[str, List[Dict[str, Any]]] = {}
            for m in mset:
                if m.get("function"):
                    grp.setdefault(str(m["function"]), []).append(m)
            fgroups.append(grp)
        common_funcs = set.intersection(*(set(g.keys()) for g in fgroups))
        for fn in common_funcs:
            per_pred = [fgroups[k][fn] for k in range(num_preds)]
            min_dist, first_va = _min_group_span(per_pred)
            intersections.append({"match_basis": "function", "function": fn, "section": per_pred[0][0].get("section"), "min_distance": min_dist, "first_va": f"0x{first_va:x}", "hits": per_pred})

    sgroups: List[Dict[str, List[Tuple[int, Dict[str, Any]]]]] = []
    for mset in match_sets:
        sg: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
        for m in mset:
            if window_only or m.get("function") not in common_funcs:
                sg.setdefault(str(m.get("section") or ""), []).append((_va_int(m), m))
        for rows in sg.values():
            rows.sort(key=lambda pair: pair[0])
        sgroups.append(sg)

    max_raw = max(eff_limit * 4, 200)
    for sec in sorted(set.intersection(*(set(g.keys()) for g in sgroups))):
        if len(intersections) >= max_raw:
            break
        intersections.extend(_sweep_section_proximity(sec, [sgroups[k][sec] for k in range(num_preds)], eff_window, max_raw - len(intersections)))

    intersections.sort(key=lambda it: (it["function"] is None, it["min_distance"], int(it["first_va"], 16)))
    clamped = intersections[:eff_limit]
    return {"mode": "intersect", "predicate_count": num_preds, "window": eff_window, "count": len(clamped), "truncated": len(intersections) > eff_limit, "intersections": clamped}
