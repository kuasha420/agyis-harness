# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Unified Reverse Engineering & Cleanroom CLI Command (ADR-028, PSL-INV-007, PSL-INV-009)."""

import argparse
import importlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from typing import Any, Dict, List, Optional

from harness.re.cli_helpers import dirtyroom_env_scope, parse_va_or_range, resolve_binary_id_by_name
from harness.re.cli_parsers import build_re_parser
from harness.re.patcher import apply_patch, check_patch, revert_patch
from harness.re.preanalyze import find_ghidra_headless, preanalyze_binary
from harness.re.registry import try_register_dirtyroom
from harness.re.scaffold import get_dirtyroom_db, get_dirtyroom_root, resolve_binary_path, scaffold_dirtyroom
from harness.utils import theme


def _close_conn(conn: Optional[sqlite3.Connection]) -> None:
    if conn is not None:
        try:
            conn.close()
        except (OSError, sqlite3.Error):
            pass


def _as_list(val: Any) -> List[str]:
    if val is None:
        return []
    return list(val) if isinstance(val, (list, tuple)) else [str(val)]


def cmd_status(args: argparse.Namespace) -> int:
    """Prints dirtyroom, Ghidra project, database, and REA patch health."""
    root = get_dirtyroom_root()
    reg_warn = try_register_dirtyroom(root)[1] if (root and root.is_dir()) else None
    patch_info = check_patch()
    gh_bin = find_ghidra_headless()
    status_data: Dict[str, Any] = {
        "dirtyroom_root": str(root) if root else None,
        "dirtyroom_exists": root is not None and root.is_dir(),
        "ghidra_projects": [
            {"name": gpr.stem, "path": str(gpr), "has_rep": (root / "ghidra" / f"{gpr.stem}.rep").is_dir()}
            for gpr in (root / "ghidra").glob("*.gpr")
        ] if (root and (root / "ghidra").is_dir()) else [],
        "binaries": [],
        "metrics": {"functions": 0, "strings": 0, "rtti_classes": 0},
        "rea_patch": patch_info,
        "headless_ghidra": str(gh_bin) if gh_bin else None,
    }
    if reg_warn:
        status_data["registry_warning"] = reg_warn
    conn = get_dirtyroom_db(root)
    if conn:
        try:
            cur = conn.cursor()
            status_data["binaries"] = [{"name": r[0], "sha256": r[1], "size_mb": round(r[2] / (1024 * 1024), 2)} for r in cur.execute("SELECT name, sha256, file_size FROM binaries").fetchall()]
            for tbl in ("functions", "strings", "rtti_classes"):
                status_data["metrics"][tbl] = cur.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0]
        except (sqlite3.Error, TypeError):
            pass
        finally:
            _close_conn(conn)
    if getattr(args, "json", False):
        print(json.dumps(status_data, indent=2))
        return 0
    print(theme.banner("Agyis Cleanroom Reverse Engineering & Dirty-Room Status"))
    print(f"Dirty-Room Root: {root}" if root else "Dirty-Room Root: [!] Not scaffolded (Run: agyis re init)")
    role = "pass" if patch_info["status"] == "applied" else "warn"
    print(f"\nREA MCP Acceleration Patch (PSL-INV-009):\n  Status:  {theme.style(patch_info['status'].upper(), role, bold=True)} - {patch_info['message']}\n  REA Root: {patch_info.get('rea_root') or 'Not found'}")
    print(f"\nGhidra Headless Analyzer:\n  Binary:  {status_data['headless_ghidra'] or 'Not found in PATH / GHIDRA_HOME'}")
    for p in status_data["ghidra_projects"]:
        print(f"    - {p['name']} ({'READY' if p['has_rep'] else 'GPR ONLY'}) -> {p['path']}")
    print(f"\nIndexed Database Metrics:\n  Binaries:     {len(status_data['binaries'])}")
    for b in status_data["binaries"]:
        print(f"    - {b['name']}: {b['size_mb']} MB (SHA: {b['sha256'][:10]}...)")
    m = status_data["metrics"]
    print(f"  Functions:    {m['functions']:,}\n  Strings:      {m['strings']:,}\n  RTTI Classes: {m['rtti_classes']:,}")
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    """Scaffolds a turnkey .dirtyroom workspace."""
    target = Path(args.path).resolve() if getattr(args, "path", None) else Path.cwd()
    res = scaffold_dirtyroom(target, project_name=getattr(args, "project", None) or "DirtyProject")
    if getattr(args, "json", False):
        print(json.dumps(res, indent=2))
        return 0
    print(f"[*] Initialized Dirty-Room at {res['dirtyroom_root']}\n    - Database: {res['db_path']} ({'created' if res['db_created'] else 'retained'})\n    - Environment: {res['env_file']}\n    - Quarantined: .dirtyroom/ghidra/*.rep/, logs/, cache/, pcaps/vault/")
    return 0


def cmd_patch_rea(args: argparse.Namespace) -> int:
    """Checks, applies, or reverts the REA acceleration patch."""
    if getattr(args, "apply", False) or getattr(args, "revert", False):
        is_apply = bool(getattr(args, "apply", False))
        res = apply_patch() if is_apply else revert_patch()
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
        elif res.get("success"):
            print(f"[+] {res['message']}")
            for f in res.get("applied_files" if is_apply else "reverted_files", []):
                print(f"    - {f}")
        else:
            print(f"[!] Error: {res.get('error')}", file=sys.stderr)
        return 0 if res.get("success") else 1
    status = check_patch()
    if getattr(args, "json", False):
        print(json.dumps(status, indent=2))
    else:
        print(f"REA MCP Acceleration Status: {status['status'].upper()}\n  Message:  {status['message']}\n  Package:  {status.get('rea_root')}\n  Launcher: {status.get('launcher_path')}\n  MCP:      {status.get('mcp_path')}")
    return 0


def cmd_preanalyze(args: argparse.Namespace) -> int:
    """Runs headless Ghidra pre-analysis on a target binary."""
    binary_path = Path(args.binary).resolve()
    print(f"[*] Pre-analyzing binary '{binary_path.name}' with headless Ghidra...")
    res = preanalyze_binary(binary_path, project_name=getattr(args, "project", None), overwrite=getattr(args, "overwrite", False))
    if getattr(args, "json", False):
        print(json.dumps(res, indent=2))
        return 0 if res.get("success") else 1
    if res.get("success"):
        sy = res.get("indexed_symbols", {})
        print(f"[+] Pre-analysis complete in project: {res.get('ghidra_project')}\n    - Size: {res.get('size_mb')} MB | SHA: {res.get('sha256', '')[:12]}...\n    - Symbols: {sy.get('functions', 0)} functions, {sy.get('strings', 0)} strings\n    - Log: {res.get('log_path')}")
        return 0
    print(f"[!] Pre-analysis failed: {res.get('error')}", file=sys.stderr)
    return 1


def _table_has_col(cursor: sqlite3.Cursor, table: str, col: str) -> bool:
    return any(r[1] == col for r in cursor.execute(f"PRAGMA table_info({table})").fetchall())


def cmd_find(args: argparse.Namespace) -> int:
    """Queries symbols/functions/strings from SQLite cache (<2ms), compact output (no banners)."""
    conn = get_dirtyroom_db()
    if not conn:
        print("[!] No active dirtyroom database found. Run 'agyis re init' or check AGYIS_DIRTYROOM.", file=sys.stderr)
        return 1
    query, filter_type, limit = f"%{args.pattern}%", getattr(args, "type", "all"), getattr(args, "limit", 50)
    bin_arg = getattr(args, "binary", None)
    bid = resolve_binary_id_by_name(conn, bin_arg) if bin_arg else None
    results: Dict[str, List[Any]] = {"functions": [], "strings": [], "rtti_classes": []}
    try:
        cur = conn.cursor()
        scope_id = -1 if (bin_arg and bid is None) else bid
        if filter_type in ("all", "func", "function"):
            if scope_id is not None and _table_has_col(cur, "functions", "binary_id"):
                rows = cur.execute("SELECT name, address, size FROM functions WHERE binary_id = ? AND name LIKE ? LIMIT ?", (scope_id, query, limit)).fetchall()
            else:
                rows = cur.execute("SELECT name, address, size FROM functions WHERE name LIKE ? LIMIT ?", (query, limit)).fetchall()
            results["functions"] = [{"name": r[0], "address": r[1], "size": r[2]} for r in rows]
        if filter_type in ("all", "str", "string"):
            if scope_id is not None and _table_has_col(cur, "strings", "binary_id"):
                rows = cur.execute("SELECT value, address, length FROM strings WHERE binary_id = ? AND value LIKE ? LIMIT ?", (scope_id, query, limit)).fetchall()
            else:
                rows = cur.execute("SELECT value, address, length FROM strings WHERE value LIKE ? LIMIT ?", (query, limit)).fetchall()
            results["strings"] = [{"value": r[0], "address": r[1], "length": r[2]} for r in rows]
        if filter_type in ("all", "rtti"):
            cols = [col[1] for col in cur.execute("PRAGMA table_info(rtti_classes)").fetchall()]
            use_bid = scope_id is not None and "binary_id" in cols
            if "class_name" in cols:
                vt_col = "vtable_addr" if "vtable_addr" in cols else "vtable_address"
                sql = f"SELECT demangled_name, class_name, {vt_col} FROM rtti_classes WHERE " + ("binary_id = ? AND " if use_bid else "") + "(demangled_name LIKE ? OR class_name LIKE ?) LIMIT ?"
                params = (scope_id, query, query, limit) if use_bid else (query, query, limit)
                results["rtti_classes"] = [{"name": r[0] or r[1], "vtable": r[2]} for r in cur.execute(sql, params).fetchall()]
            elif "name" in cols:
                vt_col = "vtable_address" if "vtable_address" in cols else "vtable_addr"
                sql = f"SELECT name, {vt_col} FROM rtti_classes WHERE " + ("binary_id = ? AND " if use_bid else "") + "name LIKE ? LIMIT ?"
                params = (scope_id, query, limit) if use_bid else (query, limit)
                results["rtti_classes"] = [{"name": r[0], "vtable": r[1]} for r in cur.execute(sql, params).fetchall()]
        # Attach Wave 3 Regent overlay annotations (fail-open).
        try:
            from harness.re.address import parse_int_address
            from harness.re.knowledge import format_regent_tag, lookup_annotations_batch
            vas = [va for bucket, key in (("functions", "address"), ("strings", "address"), ("rtti_classes", "vtable")) for item in results[bucket] if (va := parse_int_address(item.get(key))) is not None]
            ann_map = lookup_annotations_batch(conn, vas, binary_name=bin_arg) if vas else {}
            if ann_map:
                for bucket, key in (("functions", "address"), ("strings", "address"), ("rtti_classes", "vtable")):
                    for item in results[bucket]:
                        if (va := parse_int_address(item.get(key))) is not None and va in ann_map:
                            item["regent"] = format_regent_tag(ann_map[va])
        except (sqlite3.Error, ImportError, ValueError):
            pass
    finally:
        _close_conn(conn)
    if getattr(args, "json", False):
        print(json.dumps(results, indent=2))
        return 0
    total_hits = len(results["functions"]) + len(results["strings"]) + len(results["rtti_classes"])
    print(f"find '{args.pattern}': {total_hits} match(es)")
    fmt = lambda v: f"0x{v:016x}" if isinstance(v, int) else (str(v) if v is not None else "-")
    if results["functions"]:
        print("Functions:")
        for fn in results["functions"]:
            print(f"  {fmt(fn['address']):<18} {fn['name']}" + (f"  {fn['regent']}" if fn.get("regent") else ""))
    if results["strings"]:
        print("Strings:")
        for s in results["strings"]:
            print(f"  {fmt(s['address']):<18} {s['value']}" + (f"  {s['regent']}" if s.get("regent") else ""))
    if results["rtti_classes"]:
        print("RTTI Classes:")
        for r in results["rtti_classes"]:
            print(f"  {fmt(r['vtable']):<18} {r['name']}" + (f"  {r['regent']}" if r.get("regent") else ""))
    return 0


def cmd_decompile(args: argparse.Namespace) -> int:
    """Decompiles one or more procedures via active REA daemon or CLI."""
    from harness.re.decompile import execute_cmd_decompile
    procs = _as_list(getattr(args, "procedure", None))
    if not procs:
        print("[!] Error: at least one procedure name or address is required.", file=sys.stderr)
        return 1
    conn = get_dirtyroom_db()
    try:
        rc = 0
        for proc in procs:
            ns = argparse.Namespace(**{**vars(args), "procedure": proc})
            step_rc = execute_cmd_decompile(ns, conn=conn, root=get_dirtyroom_root(), get_root_fn=get_dirtyroom_root, resolve_binary_fn=resolve_binary_path, register_fn=try_register_dirtyroom)
            if step_rc != 0:
                rc = step_rc
        return rc
    finally:
        _close_conn(conn)


def cmd_pcap(args: argparse.Namespace) -> int:
    """Stream-inspect, carve fixture, or diff .pcap/.pcapng via pure-Python pcap_diff."""
    from harness.re.pcap_diff import execute_cmd_pcap_v2
    pcap_args = getattr(args, "pcap_args", None)
    if pcap_args:
        if pcap_args[0] == "diff":
            if len(pcap_args) != 3:
                print("[!] Usage: agyis re pcap diff <oracle> <server>", file=sys.stderr)
                return 1
            args.oracle, args.server, args.file = pcap_args[1], pcap_args[2], None
        else:
            args.file, args.oracle, args.server = pcap_args[0], None, None
    return execute_cmd_pcap_v2(args)


def _resolve_disasm_span(target: str, default_bytes: int, binary: Optional[str]) -> Optional[tuple[int, int]]:
    try:
        start, span = parse_va_or_range(target, max_span=65536)
        return start, start + (span if span is not None else default_bytes)
    except ValueError:
        pass
    conn = get_dirtyroom_db()
    if not conn:
        return None
    try:
        cur = conn.cursor()
        bid = resolve_binary_id_by_name(conn, binary) if binary else None
        if bid is not None and _table_has_col(cur, "functions", "binary_id"):
            row = cur.execute("SELECT address FROM functions WHERE binary_id = ? AND name = ? LIMIT 1", (bid, target)).fetchone()
        else:
            row = cur.execute("SELECT address FROM functions WHERE name = ? LIMIT 1", (target,)).fetchone()
        return (int(row[0]), int(row[0]) + default_bytes) if row else None
    finally:
        _close_conn(conn)


def cmd_disasm(args: argparse.Namespace) -> int:
    """Disassembles instruction target(s) or ranges via native objdump."""
    objdump = shutil.which("objdump")
    if not objdump:
        print("[!] 'objdump' not found in PATH.", file=sys.stderr)
        return 1
    binary = getattr(args, "binary", None)
    bin_path = resolve_binary_path(binary)
    if not bin_path:
        print(f"[!] Error: Binary '{binary or 'target binary'}' not found. Specify --binary or place in .dirtyroom/binaries/.", file=sys.stderr)
        return 1
    default_bytes, limit = getattr(args, "bytes", 128) or 128, getattr(args, "limit", 50) or 50
    targets = _as_list(getattr(args, "target", None))
    rc = 0
    for target in targets:
        span = _resolve_disasm_span(target, default_bytes, binary)
        if span is None:
            print(f"[!] Error: Could not resolve target symbol/address: {target}", file=sys.stderr)
            rc = 1
            continue
        start_addr, stop_addr = span
        cmd = [objdump, "-d", "-M", "intel", f"--start-address={hex(start_addr)}", f"--stop-address={hex(stop_addr)}", str(bin_path)]
        try:
            proc = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if proc.returncode != 0:
                print(f"[!] objdump exited with code {proc.returncode}" + (f": {(proc.stderr or proc.stdout or '').strip()}" if (proc.stderr or proc.stdout or "").strip() else ""), file=sys.stderr)
                rc = proc.returncode
                continue
            code_lines = [l for l in proc.stdout.splitlines() if l.strip() and not l.startswith("Disassembly of section") and not l.endswith(":")]
            display_bin = bin_path.name if bin_path else binary
            header = f"[*] Disassembly for {display_bin} at {hex(start_addr)}..{hex(stop_addr)}:"
            disasm_text = f"{header}\n" + "\n".join(code_lines[:limit]) if code_lines[:limit] else header
            try:
                from harness.re.knowledge import decorate_text_with_overlay
                disasm_text = decorate_text_with_overlay(disasm_text, dirtyroom_root=get_dirtyroom_root(), binary_name=display_bin)
            except (sqlite3.Error, ImportError, OSError):
                pass
            print(disasm_text)
        except (subprocess.SubprocessError, OSError) as e:
            print(f"[!] Error executing objdump: {e}", file=sys.stderr)
            rc = 1
    return rc


def cmd_addr(args: argparse.Namespace) -> int:
    """Inspects and translates VA/RVA/FileOffset for single or multiple addresses."""
    from harness.re.address import execute_cmd_addr
    conn = get_dirtyroom_db()
    try:
        return execute_cmd_addr(args, conn=conn)
    finally:
        _close_conn(conn)


def cmd_xrefs(args: argparse.Namespace) -> int:
    """Finds cross-references to single or multiple VAs (preserving Wave 3 overlay)."""
    from harness.re.address import parse_int_address
    from harness.re.xrefs import execute_cmd_xrefs, find_cross_references
    targets = _as_list(getattr(args, "target", None))
    if len(targets) <= 1:
        ns = argparse.Namespace(**{**vars(args), "target": targets[0] if targets else ""})
        return execute_cmd_xrefs(ns, conn=get_dirtyroom_db())
    bin_path = resolve_binary_path(getattr(args, "binary", None))
    if not bin_path:
        print(f"[!] Error: Binary '{getattr(args, 'binary', None) or 'target binary'}' not found.", file=sys.stderr)
        return 1
    conn, xref_filter = get_dirtyroom_db(), getattr(args, "type", "all")
    batch: List[Dict[str, Any]] = []
    try:
        for t in targets:
            t_va = parse_int_address(t)
            if t_va is None:
                batch.append({"target": t, "error": f"Invalid hex address: {t}", "xrefs": []})
                continue
            rows = find_cross_references(bin_path, t_va, xref_filter, conn=conn)
            if conn is not None and rows:
                try:
                    from harness.re.knowledge import format_regent_tag, lookup_annotations_batch
                    amap = lookup_annotations_batch(conn, [it["from_address"] for it in rows], binary_name=bin_path.name)
                    for item in rows:
                        if item["from_address"] in amap:
                            item["regent"] = format_regent_tag(amap[item["from_address"]])
                except (sqlite3.Error, ImportError, ValueError):
                    pass
            batch.append({"target": f"0x{t_va:x}", "count": len(rows), "xrefs": rows})
    finally:
        _close_conn(conn)
    if getattr(args, "json", False):
        print(json.dumps({"batch": True, "binary": bin_path.name, "count": len(batch), "results": batch}, indent=2))
        return 0
    for entry in batch:
        print(f"[*] {entry['target']}: {len(entry['xrefs'])} xref(s)" + (f" ({entry['error']})" if entry.get("error") else ""))
        for item in entry["xrefs"]:
            print(f"  {item['from_address_hex']}  [{item['xref_type']}]  ({item['symbol']})" + (f"  {item['regent']}" if item.get("regent") else ""))
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    """Bounded binary scan (v2: --bytes, --disp, --imm, --intersect, --vtable)."""
    from harness.re.scanner import execute_cmd_scan
    return execute_cmd_scan(args)


def main(argv: Optional[List[str]] = None) -> int:
    """CLI dispatcher for 'agyis re'."""
    with dirtyroom_env_scope():
        parser = build_re_parser()
        args = parser.parse_args(argv)
        handlers = {
            None: cmd_status, "status": cmd_status, "init": cmd_init,
            "patch-rea": cmd_patch_rea, "pre-analyze": cmd_preanalyze, "preanalyze": cmd_preanalyze,
            "find": cmd_find, "decompile": cmd_decompile, "pcap": cmd_pcap,
            "disasm": cmd_disasm, "xrefs": cmd_xrefs, "addr": cmd_addr, "scan": cmd_scan,
        }
        if args.re_cmd in handlers:
            return handlers[args.re_cmd](args)
        lazy = {
            "read": ("harness.re.reader", "execute_cmd_read"),
            "vtable": ("harness.re.scanner", "execute_cmd_vtable"),
            "sync-db": ("harness.re.sync_db", "execute_cmd_sync_db"),
            "capture": ("harness.re.vault", "execute_cmd_capture"),
            "cache": ("harness.re.cache", "cmd_cache"),
            "daemon": ("harness.re.daemon", "cmd_daemon"),
            "seed": ("harness.re.seeding", "cmd_seed"),
            "prime": ("harness.re.priming", "cmd_prime"),
            "clean": ("harness.re.hygiene", "cmd_clean"),
            "summarize": ("harness.re.summarize", "execute_cmd_re_summarize"),
        }
        if args.re_cmd in lazy:
            mod_name, fn_name = lazy[args.re_cmd]
            fn = getattr(importlib.import_module(mod_name), fn_name)
            if args.re_cmd in ("read", "vtable"):
                conn = get_dirtyroom_db()
                try:
                    return fn(args, conn=conn)
                finally:
                    _close_conn(conn)
            return fn(args)
        from harness.commands import re_knowledge
        k_rc = re_knowledge.dispatch_knowledge_cmd(args)
        if k_rc is not None:
            return k_rc
        parser.print_help()
        return 1


if __name__ == "__main__":
    sys.exit(main())
