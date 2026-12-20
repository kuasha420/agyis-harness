# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
CLI subcommands for the quarantined RE knowledge overlay (ADR-028, PSL-RE-001).
Implements `agyis re {name, note, struct, unknown, context}`.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any, Dict, Optional, Tuple

from harness.re.address import parse_int_address
from harness.re.knowledge import (
    VALID_CONFIDENCES,
    VALID_UNKNOWN_STATUSES,
    add_unknown,
    ensure_schema_v2,
    format_regent_tag,
    get_struct,
    get_working_set_manifest,
    list_structs,
    list_unknowns,
    resolve_unknown,
    upsert_annotation,
    upsert_struct,
    upsert_struct_field,
)
from harness.re.scaffold import (
    get_dirtyroom_db,
    get_dirtyroom_root,
    init_dirtyroom_db,
    resolve_binary_path,
)

_MAX_COMPACT_CONTEXT_BYTES = 1536
_KNOWLEDGE_CMDS = frozenset({"name", "note", "struct", "unknown", "context"})


def _open_overlay_db(dirtyroom_root: Optional[Path] = None) -> Tuple[Optional[Path], Optional[sqlite3.Connection]]:
    root = Path(dirtyroom_root) if dirtyroom_root is not None else get_dirtyroom_root()
    if not root or not root.is_dir():
        return None, None
    conn = get_dirtyroom_db(root)
    if conn is None:
        db_file = root / "symbols" / "dirtyroom.db"
        db_file.parent.mkdir(parents=True, exist_ok=True)
        init_dirtyroom_db(db_file)
        conn = get_dirtyroom_db(root)
    if conn is not None:
        ensure_schema_v2(conn)
    return root, conn


def _resolve_default_binary(
    conn: sqlite3.Connection,
    explicit: Optional[str],
    dirtyroom_root: Optional[Path],
) -> str:
    if explicit and explicit.strip():
        raw = explicit.strip()
        return Path(raw).name if ("/" in raw or "\\" in raw) else raw
    try:
        row = conn.execute("SELECT name FROM binaries ORDER BY id ASC LIMIT 1").fetchone()
        if row and row[0]:
            return str(row[0])
    except sqlite3.Error:
        pass
    bin_path = resolve_binary_path(None, dirtyroom_root=dirtyroom_root)
    if bin_path is not None:
        return bin_path.name
    return "unknown"


def _cmd_name(args: argparse.Namespace) -> int:
    va = parse_int_address(args.va)
    if va is None:
        sys.stderr.write(f"Error: Invalid virtual address '{args.va}'.\n")
        return 1
    root, conn = _open_overlay_db()
    if not conn:
        sys.stderr.write("Error: No active .dirtyroom found. Run 'agyis re init' first.\n")
        return 1
    try:
        bname = _resolve_default_binary(conn, getattr(args, "binary", None), root)
        res = upsert_annotation(
            conn,
            bname,
            va,
            symbol_name=args.symbol_name,
            signature=getattr(args, "sig", None),
            summary=getattr(args, "note", None),
            confidence=getattr(args, "confidence", "inferred"),
            evidence_ref=getattr(args, "evidence", None),
        )
    finally:
        conn.close()
    if getattr(args, "json", False):
        print(json.dumps(res, indent=2))
    else:
        tag = format_regent_tag(res)
        print(f"{res['va_hex']} ({res['binary_name']}) {tag} [{res['confidence']}]")
    return 0


def _cmd_note(args: argparse.Namespace) -> int:
    va = parse_int_address(args.va)
    if va is None:
        sys.stderr.write(f"Error: Invalid virtual address '{args.va}'.\n")
        return 1
    root, conn = _open_overlay_db()
    if not conn:
        sys.stderr.write("Error: No active .dirtyroom found. Run 'agyis re init' first.\n")
        return 1
    try:
        bname = _resolve_default_binary(conn, getattr(args, "binary", None), root)
        res = upsert_annotation(
            conn,
            bname,
            va,
            summary=args.text,
            confidence=getattr(args, "confidence", "inferred"),
            evidence_ref=getattr(args, "evidence", None),
        )
    finally:
        conn.close()
    if getattr(args, "json", False):
        print(json.dumps(res, indent=2))
    else:
        tag = format_regent_tag(res)
        print(f"{res['va_hex']} ({res['binary_name']}) {tag} [{res['confidence']}]")
    return 0


def _cmd_struct(args: argparse.Namespace) -> int:
    _, conn = _open_overlay_db()
    if not conn:
        sys.stderr.write("Error: No active .dirtyroom found. Run 'agyis re init' first.\n")
        return 1
    try:
        is_json = bool(getattr(args, "json", False))
        if getattr(args, "list", False) or not args.name:
            rows = list_structs(conn)
            if is_json:
                print(json.dumps({"structs": rows}, indent=2))
            elif not rows:
                print("No structs recorded in dirtyroom overlay.")
            else:
                for s in rows:
                    print(f"{s['name']}  size={s['size_bytes']}  fields={s['field_count']}")
            return 0

        has_field = (
            args.offset is not None
            and args.field_name is not None
            and args.field_type is not None
        )
        size_arg = getattr(args, "size", None)
        notes_arg = getattr(args, "notes", None)
        if has_field:
            offset_val = parse_int_address(args.offset)
            if offset_val is None or offset_val < 0:
                sys.stderr.write(f"Error: Invalid struct offset '{args.offset}'.\n")
                return 1
            if size_arg is not None or notes_arg is not None:
                upsert_struct(conn, args.name, size_bytes=size_arg, notes=notes_arg)
            field_res = upsert_struct_field(
                conn,
                args.name,
                offset_val,
                args.field_name,
                args.field_type,
                verified_by=getattr(args, "verified_by", None),
            )
            if is_json:
                print(json.dumps(field_res, indent=2))
            else:
                ver = f"  [{field_res['verified_by']}]" if field_res.get("verified_by") else ""
                print(
                    f"{field_res['struct_name']} {field_res['offset_hex']}  "
                    f"{field_res['field_type']}  {field_res['field_name']}{ver}"
                )
            return 0

        if (size_arg is not None or notes_arg is not None) and not getattr(args, "show", False):
            hdr = upsert_struct(conn, args.name, size_bytes=size_arg, notes=notes_arg)
            if is_json:
                print(json.dumps(hdr, indent=2))
            else:
                print(f"{hdr['name']}  size={hdr['size_bytes']}")
            return 0

        st = get_struct(conn, args.name)
        if not st:
            sys.stderr.write(f"Error: Struct '{args.name}' not found.\n")
            return 1
        if is_json:
            print(json.dumps(st, indent=2))
        else:
            print(f"struct {st['name']} (size={st['size_bytes']} bytes)")
            if st.get("notes"):
                print(f"  // {st['notes']}")
            for f in st["fields"]:
                ver = f"  [{f['verified_by']}]" if f.get("verified_by") else ""
                print(f"  {f['offset_hex']}  {f['field_type']}  {f['field_name']}{ver}")
        return 0
    finally:
        conn.close()


def _cmd_unknown(args: argparse.Namespace) -> int:
    action = getattr(args, "unknown_action", "list") or "list"
    root, conn = _open_overlay_db()
    if not conn:
        sys.stderr.write("Error: No active .dirtyroom found. Run 'agyis re init' first.\n")
        return 1
    try:
        is_json = bool(getattr(args, "json", False))
        if action == "add":
            va_val: Optional[int] = None
            if getattr(args, "va", None):
                va_val = parse_int_address(args.va)
                if va_val is None:
                    sys.stderr.write(f"Error: Invalid virtual address '{args.va}'.\n")
                    return 1
            bname = _resolve_default_binary(conn, getattr(args, "binary", None), root)
            res = add_unknown(
                conn,
                bname,
                args.question,
                va=va_val,
                evidence_ref=getattr(args, "evidence", None),
            )
            if is_json:
                print(json.dumps(res, indent=2))
            else:
                va_sfx = f" @ {res['va_hex']}" if res["va_hex"] else ""
                print(f"{res['id']} [{res['status']}]{va_sfx}: {res['question']}")
            return 0

        if action == "resolve":
            res = resolve_unknown(
                conn,
                args.id,
                args.resolution,
                status=getattr(args, "status", "resolved"),
                evidence_ref=getattr(args, "evidence", None),
            )
            if not res:
                sys.stderr.write(f"Error: Unknown '{args.id}' not found.\n")
                return 1
            if is_json:
                print(json.dumps(res, indent=2))
            else:
                print(f"{res['id']} [{res['status']}]: {res['resolution']}")
            return 0

        rows = list_unknowns(
            conn,
            status=getattr(args, "status", "all"),
            binary_name=getattr(args, "binary", None),
        )
        if is_json:
            print(json.dumps({"unknowns": rows}, indent=2))
        elif not rows:
            print("No matching unknowns in dirtyroom overlay.")
        else:
            for u in rows:
                va_sfx = f" @ {u['va_hex']}" if u["va_hex"] else ""
                res_sfx = f" -> {u['resolution']}" if u["resolution"] else ""
                print(f"{u['id']} [{u['status']}]{va_sfx}: {u['question']}{res_sfx}")
        return 0
    finally:
        conn.close()


def _format_compact_context(manifest: Dict[str, Any]) -> str:
    header = [
        "[REGENT RE WORKING SET]",
        (
            f"Binary: {manifest.get('binary') or 'none'} | "
            f"Analyzed: {manifest.get('analyzed_total', 0)} | "
            f"Structs: {manifest.get('structs_count', 0)} | "
            f"Open Unknowns: {manifest.get('open_unknowns_count', 0)}"
        ),
    ]
    items = manifest.get("items") or []
    if items:
        header.append("Top Analyzed VAs (use `agyis re context` / `.dirtyroom/cache/` before re-decompiling):")
    lines = list(header)
    shown = 0
    for item in items:
        va_hex, sym, short_sum, has_cache = item
        cache_tag = " [cached]" if has_cache else ""
        label = sym or va_hex
        detail = f" — {short_sum}" if short_sum else ""
        cand = f"  - {va_hex}{cache_tag} {label}{detail}"
        projected = "\n".join(lines + [cand])
        if len(projected.encode("utf-8")) > _MAX_COMPACT_CONTEXT_BYTES - 64:
            break
        lines.append(cand)
        shown += 1
    remaining = max(0, len(items) - shown)
    if remaining:
        lines.append(f"  ... (+{remaining} more; run agyis re context)")
    return "\n".join(lines)


def _cmd_context(args: argparse.Namespace) -> int:
    manifest = get_working_set_manifest(
        None,
        session_id=getattr(args, "session", None),
        binary_name=getattr(args, "binary", None),
        limit=getattr(args, "limit", 30),
    )
    if getattr(args, "json", False):
        print(json.dumps(manifest, indent=2))
        return 0
    if getattr(args, "compact", False):
        print(_format_compact_context(manifest))
        return 0
    print(f"Binary: {manifest.get('binary') or 'none'}")
    print(f"Dirtyroom: {manifest.get('dirtyroom_root') or 'none'}")
    print(
        f"Analyzed: {manifest.get('analyzed_total', 0)} | "
        f"Structs: {manifest.get('structs_count', 0)} | "
        f"Open Unknowns: {manifest.get('open_unknowns_count', 0)}"
    )
    for va_hex, sym, short_sum, has_cache in manifest.get("items") or []:
        cache_tag = " [cached]" if has_cache else ""
        sym_part = f" {sym}" if sym else ""
        sum_part = f" — {short_sum}" if short_sum else ""
        print(f"  {va_hex}{cache_tag}{sym_part}{sum_part}")
    return 0


def register_knowledge_subparsers(sub: argparse._SubParsersAction) -> None:
    """Registers `name`, `note`, `struct`, `unknown`, and `context` subparsers on `agyis re`."""
    p_name = sub.add_parser("name", help="Annotate a virtual address with a symbol name")
    p_name.add_argument("va", help="Virtual address (hex 0x... or decimal)")
    p_name.add_argument("symbol_name", help="Symbol name to assign")
    p_name.add_argument("--sig", help="Optional function signature")
    p_name.add_argument("--note", help="Optional summary note")
    p_name.add_argument("--confidence", choices=list(VALID_CONFIDENCES), default="inferred")
    p_name.add_argument("--evidence", help="Evidence reference (e.g. ev_...)")
    p_name.add_argument("--binary", help="Target binary name")
    p_name.add_argument("--json", action="store_true", help="Output JSON")

    p_note = sub.add_parser("note", help="Attach a summary note to a virtual address without wiping its name")
    p_note.add_argument("va", help="Virtual address (hex 0x... or decimal)")
    p_note.add_argument("text", help="Summary note text")
    p_note.add_argument("--confidence", choices=list(VALID_CONFIDENCES), default="inferred")
    p_note.add_argument("--evidence", help="Evidence reference")
    p_note.add_argument("--binary", help="Target binary name")
    p_note.add_argument("--json", action="store_true", help="Output JSON")

    p_struct = sub.add_parser("struct", help="Define or inspect recovered struct layouts")
    p_struct.add_argument("name", nargs="?", help="Struct name")
    p_struct.add_argument("offset", nargs="?", help="Field byte offset (hex 0x... or decimal)")
    p_struct.add_argument("field_name", nargs="?", help="Field name")
    p_struct.add_argument("field_type", nargs="?", help="Field type")
    p_struct.add_argument("--size", type=int, default=None, help="Struct size in bytes")
    p_struct.add_argument("--notes", help="Struct notes")
    p_struct.add_argument("--verified-by", dest="verified_by", help="Verification reference for the field")
    p_struct.add_argument("--show", action="store_true", help="Show struct layout")
    p_struct.add_argument("--list", action="store_true", help="List all structs")
    p_struct.add_argument("--json", action="store_true", help="Output JSON")

    p_unk = sub.add_parser("unknown", help="Track open and resolved RE/cleanroom unknowns")
    unk_sub = p_unk.add_subparsers(dest="unknown_action")

    p_u_add = unk_sub.add_parser("add", help="Record a new unknown")
    p_u_add.add_argument("question", help="Question or ambiguity to track")
    p_u_add.add_argument("--va", help="Optional associated virtual address")
    p_u_add.add_argument("--binary", help="Target binary name")
    p_u_add.add_argument("--evidence", help="Evidence reference")
    p_u_add.add_argument("--json", action="store_true", help="Output JSON")

    p_u_res = unk_sub.add_parser("resolve", help="Resolve or update an unknown by ID")
    p_u_res.add_argument("id", help="Unknown ID (e.g. unk_1234abcd)")
    p_u_res.add_argument("resolution", help="Resolution summary")
    p_u_res.add_argument("--status", choices=["resolved", "blocked", "contradicted"], default="resolved")
    p_u_res.add_argument("--evidence", help="Evidence reference")
    p_u_res.add_argument("--json", action="store_true", help="Output JSON")

    p_u_list = unk_sub.add_parser("list", help="List tracked unknowns")
    p_u_list.add_argument("--status", choices=["all", *VALID_UNKNOWN_STATUSES], default="all")
    p_u_list.add_argument("--binary", help="Target binary name")
    p_u_list.add_argument("--json", action="store_true", help="Output JSON")

    p_ctx = sub.add_parser("context", help="Display current RE working-set manifest")
    p_ctx.add_argument("--session", help="Filter by session ID")
    p_ctx.add_argument("--binary", help="Filter by binary name")
    p_ctx.add_argument("--limit", type=int, default=30, help="Maximum items to show (default: 30)")
    p_ctx.add_argument("--compact", action="store_true", help="Render compact <1.5 KB wakeup block")
    p_ctx.add_argument("--json", action="store_true", help="Output JSON")


def dispatch_knowledge_cmd(args: argparse.Namespace) -> Optional[int]:
    """Dispatches knowledge overlay subcommands; returns None if not handled here."""
    cmd = getattr(args, "re_cmd", None)
    if cmd not in _KNOWLEDGE_CMDS:
        return None
    if cmd == "name":
        return _cmd_name(args)
    if cmd == "note":
        return _cmd_note(args)
    if cmd == "struct":
        return _cmd_struct(args)
    if cmd == "unknown":
        return _cmd_unknown(args)
    return _cmd_context(args)


__all__ = [
    "dispatch_knowledge_cmd",
    "register_knowledge_subparsers",
]
