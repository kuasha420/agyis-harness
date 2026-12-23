# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Argument parser builder for `agyis re` with forgiving aliases and multi-VA batching."""

from __future__ import annotations

import argparse

from harness.re.cli_helpers import add_binary_flag, add_limit_flag


def _parse_int_auto(val: str) -> int:
    """Parse decimal or prefixed hex/oct/bin integers (e.g. 64, 0x60) for argparse flags."""
    try:
        return int(val.strip(), 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid integer value: {val!r}") from exc


def build_re_parser() -> argparse.ArgumentParser:
    """Build the complete `agyis re` argparse parser including Wave 3 & 4 subcommands."""
    parser = argparse.ArgumentParser(
        prog="agyis re",
        description="Agyis Cleanroom Reverse Engineering & Dirty-Room Toolsuite (ADR-028, PSL-RE-001)",
    )
    sub = parser.add_subparsers(dest="re_cmd", help="RE subcommand")

    # status
    p_status = sub.add_parser("status", help="Inspect dirtyroom and REA patch health")
    p_status.add_argument("--json", action="store_true", help="Output JSON")

    # init
    p_init = sub.add_parser("init", help="Scaffold turnkey .dirtyroom workspace")
    p_init.add_argument("path", nargs="?", default=".", help="Target workspace path")
    p_init.add_argument("--project", default="DirtyProject", help="Ghidra project name")
    p_init.add_argument("--json", action="store_true", help="Output JSON")

    # patch-rea
    p_patch = sub.add_parser("patch-rea", help="Manage REA Ghidra acceleration patch")
    p_patch.add_argument("--apply", action="store_true", help="Apply acceleration patch")
    p_patch.add_argument("--revert", action="store_true", help="Revert acceleration patch")
    p_patch.add_argument("--check", action="store_true", help="Check patch status (default)")
    p_patch.add_argument("--json", action="store_true", help="Output JSON")

    # pre-analyze
    p_pre = sub.add_parser("pre-analyze", aliases=["preanalyze"], help="Pre-analyze binary with headless Ghidra")
    p_pre.add_argument("binary", help="Target binary path (PE/ELF/Mach-O)")
    p_pre.add_argument("--project", help="Ghidra project name")
    p_pre.add_argument("--overwrite", action="store_true", help="Overwrite existing project entry")
    p_pre.add_argument("--json", action="store_true", help="Output JSON")

    # find
    p_find = sub.add_parser("find", help="Query symbols/functions/strings from cache")
    p_find.add_argument("pattern", help="Search pattern or wildcard")
    p_find.add_argument("--type", choices=["all", "func", "str", "rtti"], default="all")
    add_binary_flag(p_find)
    add_limit_flag(p_find, default=50)
    p_find.add_argument("--json", action="store_true", help="Output JSON")

    # read (Wave 4.1)
    p_read = sub.add_parser("read", help="Read typed bytes, pointers, strings, or vtables at VA(s) or range")
    p_read.add_argument("targets", nargs="+", help="Virtual address(es) or range (e.g. 0x402000 0x402000..0x402020)")
    p_read.add_argument("--len", "--length", dest="length", type=_parse_int_auto, default=None, help="Byte length to read (decimal or 0x hex)")
    p_read.add_argument("--as", dest="as_type", default="hex", help="Decode type (hex|u8|u16|u32|u64|i32|f32|ptr|cstr|utf16|vtable)")
    p_read.add_argument("--deref", type=int, default=0, help="Pointer dereference depth (0..4)")
    p_read.add_argument("--endian", choices=["little", "big"], default="little", help="Byte order")
    add_binary_flag(p_read)
    add_limit_flag(p_read, default=None)
    p_read.add_argument("--json", action="store_true", help="Output JSON")

    # vtable (Wave 4.2)
    p_vtable = sub.add_parser("vtable", help="Inspect vtable slots by hex VA or RTTI class name")
    p_vtable.add_argument("query", help="Vtable hex VA or RTTI class name substring")
    add_binary_flag(p_vtable)
    add_limit_flag(p_vtable, default=50)
    p_vtable.add_argument("--json", action="store_true", help="Output JSON")

    # sync-db (Wave 4.3)
    p_sync = sub.add_parser("sync-db", help="Export headless Ghidra symbols/xrefs into dirtyroom SQLite DB")
    add_binary_flag(p_sync)
    p_sync.add_argument("--project", help="Ghidra project name")
    p_sync.add_argument("--from-json", dest="from_json", help="Import pre-exported Ghidra JSON directly")
    p_sync.add_argument("--timeout", type=int, default=180, help="Headless export timeout seconds")
    p_sync.add_argument("--json", action="store_true", help="Output JSON")

    # capture vault (Wave 4.4)
    p_cap = sub.add_parser("capture", help="Manage immutable chmod 0444 PCAP capture vault")
    p_cap.add_argument("capture_action", choices=["register", "list", "verify"], nargs="?", default="list")
    p_cap.add_argument("file", nargs="?", default=None, help="PCAP path (register) or filename (verify)")
    p_cap.add_argument("--label", default="", help="Optional capture label")
    p_cap.add_argument("--notes", default="", help="Optional capture notes")
    p_cap.add_argument("--json", action="store_true", help="Output JSON")

    # decompile
    p_dec = sub.add_parser("decompile", help="Decompile procedure(s) with project acceleration")
    p_dec.add_argument("procedure", nargs="+", help="Function name(s) or hex address(es)")
    add_binary_flag(p_dec)
    p_dec.add_argument("--timeout", type=float, default=180.0, help="Decompilation SLA timeout in seconds (default: 180.0)")
    p_dec.add_argument("--no-cache", action="store_true", help="Bypass and refresh decompiler query cache")
    p_dec.add_argument("--json", action="store_true", help="Output JSON")

    # pcap v2 (Wave 4.4)
    p_pcap = sub.add_parser("pcap", help="Stream-inspect, carve fixtures, or diff .pcap/.pcapng captures")
    p_pcap.add_argument("pcap_args", nargs="+", help="<file> OR diff <oracle> <server>")
    add_limit_flag(p_pcap, default=50)
    p_pcap.add_argument("--filter", help="Filter expression (proto==, port==, src==, dst==, len>=, len<=, hex:...)")
    p_pcap.add_argument("--time", help="Relative or epoch time window (start..end)")
    p_pcap.add_argument("--port", help="Comma-separated port filter (e.g. 7777,7778)")
    p_pcap.add_argument("--channel", help="Channel filter (tcp|udp|c2s|s2c|0xNN)")
    p_pcap.add_argument("--carve-fixture", dest="carve_fixture", help="Write matched L4 payload + .provenance.json")
    p_pcap.add_argument("--frame", type=int, default=None, help="Specific 1-based frame number to carve")
    p_pcap.add_argument("--align", choices=["index", "opcode"], default="index", help="PCAP diff alignment strategy")
    p_pcap.add_argument("--json", action="store_true", help="Output JSON")

    # disasm
    p_disasm = sub.add_parser("disasm", help="Disassemble instructions via native objdump")
    p_disasm.add_argument("target", nargs="+", help="Virtual address(es), range (0xA..0xB), or function name(s)")
    add_binary_flag(p_disasm)
    p_disasm.add_argument("--bytes", "--len", "--length", dest="bytes", type=_parse_int_auto, default=128, help="Bytes to disassemble (decimal or 0x hex)")
    add_limit_flag(p_disasm, default=50)
    p_disasm.add_argument("--json", action="store_true", help="Output JSON")

    # xrefs
    p_xrefs = sub.add_parser("xrefs", help="Find cross-references to virtual address(es)")
    p_xrefs.add_argument("target", nargs="+", help="Target virtual address(es) (hex 0x...)")
    p_xrefs.add_argument("--type", choices=["all", "code", "data"], default="all", help="Xref type filter (default: all)")
    add_binary_flag(p_xrefs)
    add_limit_flag(p_xrefs, default=50)
    p_xrefs.add_argument("--json", action="store_true", help="Output JSON")

    # addr
    p_addr = sub.add_parser("addr", help="Inspect and translate VA <-> RVA <-> File Offset with symbol resolution")
    p_addr.add_argument("address", nargs="+", help="Address(es) to translate (hex 0x... or decimal)")
    add_binary_flag(p_addr)
    p_addr.add_argument("--json", action="store_true", help="Output JSON")

    # cache (Issue #113)
    p_cache = sub.add_parser("cache", help="Inspect or clear decompiler query cache (Issue #113)")
    p_cache.add_argument("cache_action", choices=["status", "clear"], nargs="?", default="status", help="Cache action (default: status)")
    p_cache.add_argument("--type", choices=["all", "decompile", "xrefs", "read_bytes", "mcp_spill"], default="all", help="Cache category (default: all)")
    p_cache.add_argument("--dry-run", action="store_true", help="Preview files to be cleared without deleting")
    p_cache.add_argument("--json", action="store_true", help="Output JSON")

    # daemon (Issue #113)
    p_daemon = sub.add_parser("daemon", help="Manage background REA MCP bridge daemon (Issue #113)")
    p_daemon.add_argument("daemon_action", choices=["status", "start", "stop"], nargs="?", default="status", help="Daemon action (default: status)")
    p_daemon.add_argument("--foreground", action="store_true", help="Run daemon in foreground")
    p_daemon.add_argument("--json", action="store_true", help="Output JSON")

    # seed
    p_seed = sub.add_parser("seed", help="Ingest PCAP frames into database and link to binary runs")
    p_seed.add_argument("--pcap", help="Path to .pcap or .pcapng file")
    add_binary_flag(p_seed)
    add_limit_flag(p_seed, default=None)
    p_seed.add_argument("--json", action="store_true", help="Output JSON")

    # prime
    p_prime = sub.add_parser("prime", help="Pre-warm decompiler query cache on priority functions")
    p_prime.add_argument("--top", type=int, default=20, help="Number of top priority functions to prime (default: 20)")
    p_prime.add_argument("--file", help="Path to symbols file listing priority functions")
    add_binary_flag(p_prime)
    p_prime.add_argument("--timeout", type=float, default=60.0, help="Per-function SLA timeout in seconds (default: 60.0)")
    p_prime.add_argument("--dry-run", action="store_true", help="Preview functions to prime without calling decompiler")
    p_prime.add_argument("--json", action="store_true", help="Output JSON")

    # clean
    p_clean = sub.add_parser("clean", help="Hygiene and maintenance for locks, logs, and database")
    p_clean.add_argument("--locks", action="store_true", help="Remove stale Ghidra .lock files")
    p_clean.add_argument("--logs", action="store_true", help="Prune old log files")
    p_clean.add_argument("--vacuum", action="store_true", help="Vacuum and optimize SQLite symbol database")
    p_clean.add_argument("--force", action="store_true", help="Force lock removal even if Ghidra process detected")
    p_clean.add_argument("--dry-run", action="store_true", help="Preview cleanup actions without deleting files")
    p_clean.add_argument("--json", action="store_true", help="Output JSON")

    # scan (PSL-RE-001, v2)
    p_scan = sub.add_parser("scan", help="Bounded binary scan for byte patterns, displacements, immediates, or vtables")
    p_scan.add_argument("--bytes", "--pattern", dest="bytes", action="append", default=None, help="Hex byte pattern with ?? wildcards (repeatable w/ --intersect)")
    p_scan.add_argument("--disp", action="append", default=None, help="ModRM disp32/disp8 offset (repeatable w/ --intersect)")
    p_scan.add_argument("--imm", action="append", default=None, help="Immediate constant (repeatable w/ --intersect)")
    p_scan.add_argument("--vtable", help="Vtable hex VA or RTTI class name substring")
    p_scan.add_argument("--imm-size", dest="imm_size", choices=["auto", "1", "2", "4", "8"], default="auto")
    p_scan.add_argument("--access", choices=["all", "read", "write"], default="all", help="Filter --disp by memory access direction")
    p_scan.add_argument("--intersect", action="store_true", help="Intersect 2+ predicates by function or +/- window bytes")
    p_scan.add_argument("--window", type=_parse_int_auto, default=64, help="Proximity window in bytes for --intersect fallback (decimal or 0x hex)")
    add_binary_flag(p_scan)
    p_scan.add_argument("--section", help="Restrict scan to a specific section name (e.g. .text)")
    p_scan.add_argument("--func", help="Restrict --disp/--imm scan to a function name or VA")
    add_limit_flag(p_scan, default=50)
    p_scan.add_argument("--json", action="store_true", help="Output JSON")

    # summarize (Wave 5.5)
    p_sum = sub.add_parser("summarize", help="Summarize function(s) via local LLM into Wave 3 overlay annotations")
    p_sum.add_argument("targets", nargs="*", help="Function name(s) or hex VA(s)")
    p_sum.add_argument("--all-large", dest="all_large", action="store_true", help="Summarize cached .c files >10 KiB")
    add_binary_flag(p_sum)
    p_sum.add_argument("--backend", choices=["auto", "litert", "local_openai", "gemini_api", "heuristic"], default="auto", help="LLM backend (default: auto; gemini_api is opt-in Free Tier Gemma 4 — see privacy notice)")
    p_sum.add_argument("--model", default=None, help="Local/hosted Gemma model override")
    p_sum.add_argument("--url", default=None, help="Local LLM base URL override")
    p_sum.add_argument("--force", action="store_true", help="Bypass cached annotation row")
    p_sum.add_argument("--no-write", "--no-write-db", dest="no_write_db", action="store_true", help="Do not write to dirtyroom.db")
    p_sum.add_argument("--json", action="store_true", help="Output JSON")

    # Preserve Wave 3 knowledge overlay subparsers (name, note, struct, unknown, context)
    from harness.commands import re_knowledge

    re_knowledge.register_knowledge_subparsers(sub)
    return parser


__all__ = ["build_re_parser"]
