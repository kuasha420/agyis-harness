# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Headless Ghidra post-script exporting functions, RTTI vtables, bounded xrefs,
and defined strings to JSON for ingestion by `agyis re sync-db`.

Dual-runtime constraint: MUST parse cleanly under Python 3.12+ AST and run
under Ghidra's Jython 2.7 interpreter (no f-strings, annotations, or :=).
"""

from __future__ import print_function

import json
import os
import sys

DEFAULT_MAX_XREFS = 250000
MAX_STRINGS = 50000
RTTI_MARKERS = ("vftable", "??_7", "_ZTV", "vtable")


def _safe_text(val):
    if val is None:
        return ""
    try:
        if isinstance(val, bytes):
            return val.decode("utf-8", "replace")
        return u"%s" % (val,)
    except Exception:
        try:
            return str(val)
        except Exception:
            return ""


def _parse_args(raw_args):
    if not raw_args or len(raw_args) < 1:
        raise ValueError("Usage: export_symbols.py <out_json_path> [max_xrefs]")
    out_path = str(raw_args[0])
    max_xrefs = DEFAULT_MAX_XREFS
    if len(raw_args) >= 2:
        try:
            parsed = int(raw_args[1])
            if parsed >= 0:
                max_xrefs = parsed
        except (ValueError, TypeError):
            max_xrefs = DEFAULT_MAX_XREFS
    return out_path, max_xrefs


def _extract_functions(program):
    results = []
    fm = program.getFunctionManager()
    symtab = program.getSymbolTable()
    it = fm.getFunctions(True)
    while it.hasNext():
        fn = it.next()
        if fn.isExternal():
            continue
        entry = fn.getEntryPoint()
        addr = int(entry.getOffset())
        body = fn.getBody()
        size = int(body.getNumAddresses()) if body is not None else 0
        try:
            sig = _safe_text(fn.getPrototypeString(False, False))
        except Exception:
            sig = ""
        is_exp = 1 if symtab.isExternalEntryPoint(entry) else 0
        results.append({
            "name": _safe_text(fn.getName()),
            "address": addr,
            "size": size,
            "signature": sig,
            "is_exported": is_exp,
        })
    return results


def _normalize_rtti_name(sym):
    raw_name = _safe_text(sym.getName())
    ns = sym.getParentNamespace()
    if ns is not None and not ns.isGlobal():
        ns_name = _safe_text(ns.getName(True))
        if ns_name:
            if raw_name in ("vftable", "vtable"):
                return ns_name
            if not raw_name.startswith(ns_name + "::"):
                return "%s::%s" % (ns_name, raw_name)
    return raw_name


def _extract_rtti_classes(program):
    results = []
    seen = set()
    symtab = program.getSymbolTable()
    it = symtab.getAllSymbols(True)
    while it.hasNext():
        sym = it.next()
        raw_name = _safe_text(sym.getName())
        matched = False
        for marker in RTTI_MARKERS:
            if marker in raw_name:
                matched = True
                break
        if not matched:
            continue
        addr = int(sym.getAddress().getOffset())
        cls_name = _normalize_rtti_name(sym)
        key = (cls_name, addr)
        if key in seen:
            continue
        seen.add(key)
        results.append({
            "name": cls_name,
            "vtable_address": addr,
            "base_classes": "[]",
        })
    return results


def _extract_xrefs(program, max_xrefs):
    results = []
    if max_xrefs <= 0:
        return results
    min_addr = program.getMinAddress()
    if min_addr is None:
        return results
    ref_mgr = program.getReferenceManager()
    it = ref_mgr.getReferenceIterator(min_addr)
    while it.hasNext() and len(results) < max_xrefs:
        ref = it.next()
        from_a = ref.getFromAddress()
        to_a = ref.getToAddress()
        if from_a is None or to_a is None:
            continue
        if not to_a.isMemoryAddress():
            continue
        ref_type = ref.getReferenceType()
        type_name = _safe_text(ref_type.getName()) if ref_type is not None else "unknown"
        results.append({
            "from_addr": int(from_a.getOffset()),
            "to_addr": int(to_a.getOffset()),
            "xref_type": type_name,
        })
    return results


def _extract_strings(program, max_strings):
    results = []
    listing = program.getListing()
    it = listing.getDefinedData(True)
    while it.hasNext() and len(results) < max_strings:
        data = it.next()
        if not data.hasStringValue():
            continue
        val = _safe_text(data.getValue())
        if not val:
            continue
        addr = int(data.getAddress().getOffset())
        results.append({
            "value": val,
            "address": addr,
            "length": len(val),
            "encoding": "utf-8",
        })
    return results


def export_program(program, out_path, max_xrefs):
    image_base_obj = program.getImageBase()
    image_base = int(image_base_obj.getOffset()) if image_base_obj is not None else 0
    payload = {
        "schema_version": 1,
        "binary_name": _safe_text(program.getName()),
        "image_base": image_base,
        "functions": _extract_functions(program),
        "rtti_classes": _extract_rtti_classes(program),
        "xrefs": _extract_xrefs(program, max_xrefs),
        "strings": _extract_strings(program, MAX_STRINGS),
    }
    parent_dir = os.path.dirname(os.path.abspath(out_path))
    if parent_dir and not os.path.isdir(parent_dir):
        os.makedirs(parent_dir)
    tmp_path = out_path + ".tmp"
    fh = open(tmp_path, "w")
    try:
        json.dump(payload, fh)
    finally:
        fh.close()
    if os.path.exists(out_path):
        os.remove(out_path)
    os.rename(tmp_path, out_path)
    return payload


def main():
    raw_args = getScriptArgs()  # noqa: F821 (provided by Ghidra Jython runtime)
    out_path, max_xrefs = _parse_args(raw_args)
    payload = export_program(currentProgram, out_path, max_xrefs)  # noqa: F821
    print(
        "[export_symbols] Exported %d functions, %d rtti_classes, %d xrefs, %d strings -> %s"
        % (
            len(payload["functions"]),
            len(payload["rtti_classes"]),
            len(payload["xrefs"]),
            len(payload["strings"]),
            out_path,
        )
    )


if __name__ == "__main__":
    main()
