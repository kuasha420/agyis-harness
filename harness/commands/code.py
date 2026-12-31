# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
CLI Command & Parser Registration for `agyis code` (D9, Wave 3).

Subcommands:
  outline   - Compact hierarchical symbol outline with [Lstart-Lend] spans
  symbol    - Ranked FTS5 + exact/prefix symbol lookup
  slice     - Line-numbered slice with optional 4-char blake2b --hashes
  patch     - Hash-anchored atomic edit via temp-file + os.replace()
  refs      - Opportunistic rg --json references search with Python fallback
  impacted  - Affected source modules & test files from git diff or --files
  lsp-diag  - Opportunistic stdlib JSON-RPC stdio LSP diagnostic probe
  rebuild   - Full clean rebuild of lazy .agyis/code_index.db
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional


def _add_shared_code_flags(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "-w",
        "--workspace",
        type=Path,
        default=argparse.SUPPRESS,
        help="Target workspace root (default: current working directory)",
    )
    sub.add_argument(
        "--db",
        type=Path,
        default=argparse.SUPPRESS,
        help="Override path to SQLite code index DB (default: <workspace>/.agyis/code_index.db)",
    )
    sub.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Emit flat structured JSON {v: 1, items, truncated, total}",
    )


def register_code_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register the `agyis code` top-level subparser and all 8 actions."""
    p_code = subparsers.add_parser(
        "code",
        help="Lazy pure-stdlib SQLite+FTS5 code index, symbol search, hash slice/patch & impact graph",
        description="Agyis Code Intelligence (outline, symbol, slice, patch, refs, impacted, lsp-diag, rebuild)",
    )
    p_code.add_argument(
        "-w",
        "--workspace",
        type=Path,
        default=None,
        help="Target workspace root (default: current working directory)",
    )
    p_code.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Override path to SQLite code index DB (default: <workspace>/.agyis/code_index.db)",
    )
    p_code.add_argument(
        "--json",
        action="store_true",
        help="Emit flat structured JSON {v: 1, items, truncated, total}",
    )

    code_subs = p_code.add_subparsers(
        dest="code_action",
        title="actions",
        description="Code intelligence actions",
    )

    p_out = code_subs.add_parser("outline", help="Print hierarchical symbol outline with [Lstart-Lend] spans")
    p_out.add_argument("file", type=str, help="Target file path")
    _add_shared_code_flags(p_out)

    p_sym = code_subs.add_parser("symbol", help="Search symbols via ranked exact/prefix/FTS5 lookup")
    p_sym.add_argument("query", type=str, help="Symbol name or FTS5 query")
    p_sym.add_argument("--kind", type=str, default=None, help="Filter by symbol kind (class, function, method, struct, ...)")
    p_sym.add_argument("--limit", type=int, default=50, help="Maximum matching symbols to return (default: 50)")
    _add_shared_code_flags(p_sym)

    p_slc = code_subs.add_parser("slice", help="Read compact line-numbered slice with optional 4-char --hashes")
    p_slc.add_argument("file", type=str, help="Target file path")
    p_slc.add_argument("start", type=int, help="1-based inclusive start line")
    p_slc.add_argument("end", type=int, help="1-based inclusive end line")
    p_slc.add_argument("--hashes", action="store_true", help="Prefix each line with deterministic 4-char blake2b hash (L42:a9f2|)")
    _add_shared_code_flags(p_slc)

    p_pat = code_subs.add_parser("patch", help="Apply hash-anchored atomic edit via temp-file + os.replace()")
    p_pat.add_argument("file", type=str, help="Target file path")
    p_pat.add_argument(
        "--spec",
        type=str,
        default="-",
        help="JSON edit spec string, path to JSON file, or '-' to read from stdin (default: -)",
    )
    _add_shared_code_flags(p_pat)

    p_ref = code_subs.add_parser("refs", help="Search symbol references via rg --json with pure-Python fallback")
    p_ref.add_argument("symbol", type=str, help="Symbol identifier to search")
    p_ref.add_argument("--limit", type=int, default=100, help="Maximum reference matches to return (default: 100)")
    p_ref.add_argument("--no-rg", action="store_true", help="Force pure-Python reference scanner instead of ripgrep")
    _add_shared_code_flags(p_ref)

    p_imp = code_subs.add_parser("impacted", help="Map changed files through imports + test_map to affected modules & tests")
    p_imp.add_argument("git_ref", nargs="?", default=None, help="Optional git ref or range (e.g. main, HEAD~1, HEAD~2..HEAD)")
    p_imp.add_argument("--files", nargs="+", action="extend", default=None, help="Explicit changed file paths instead of git diff")
    p_imp.add_argument("--depth", type=int, default=3, help="Max reverse-import traversal depth (default: 3)")
    _add_shared_code_flags(p_imp)

    p_lsp = code_subs.add_parser("lsp-diag", help="Opportunistic stdlib JSON-RPC stdio LSP diagnostic probe")
    p_lsp.add_argument("file", type=str, help="Target source file")
    p_lsp.add_argument("--timeout", type=float, default=5.0, help="Bounded LSP probe timeout in seconds (default: 5.0)")
    p_lsp.add_argument("--limit", type=int, default=100, help="Maximum diagnostics to return (default: 100)")
    _add_shared_code_flags(p_lsp)

    p_reb = code_subs.add_parser("rebuild", help="Rebuild lazy .agyis/code_index.db from scratch")
    _add_shared_code_flags(p_reb)


def _emit_json(payload: Dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2))


def _load_patch_spec(raw_spec: str) -> Any:
    spec_str = (raw_spec or "-").strip()
    if spec_str == "-":
        raw_text = sys.stdin.read()
        if not raw_text.strip():
            raise ValueError("Empty patch spec on stdin.")
        return json.loads(raw_text)
    if spec_str.startswith("{") or spec_str.startswith("["):
        return json.loads(spec_str)
    spec_path = Path(spec_str)
    if spec_path.is_file():
        return json.loads(spec_path.read_text(encoding="utf-8"))
    raise ValueError(f"Patch spec is neither valid JSON nor an existing file: {spec_str}")


def _handle_outline(root: Path, db_path: Optional[Path], args: argparse.Namespace, as_json: bool) -> int:
    from harness.code.queries import query_outline

    res = query_outline(root, args.file, db_path=db_path)
    if as_json:
        _emit_json(res)
        return 0
    print(f"{res['file_path']} ({res['lang']}, {res['line_count']} lines, {res['total']} symbols)")
    for item in res["items"]:
        indent = "  " * int(item.get("depth", 0))
        sig = item["signature"] or f"{item['kind']} {item['name']}"
        doc = f"  # {item['doc_summary']}" if item.get("doc_summary") else ""
        print(f"{indent}[L{item['start_line']}-L{item['end_line']}] {sig}{doc}")
    return 0


def _handle_symbol(root: Path, db_path: Optional[Path], args: argparse.Namespace, as_json: bool) -> int:
    from harness.code.queries import query_symbol

    res = query_symbol(root, args.query, kind=args.kind, limit=args.limit, db_path=db_path)
    if as_json:
        _emit_json(res)
        return 0
    if not res["items"]:
        print(f"0 symbols matching '{res['query']}'")
        return 0
    for item in res["items"]:
        sig = f" | {item['signature']}" if item.get("signature") else ""
        print(f"{item['file_path']}:L{item['start_line']}-L{item['end_line']} [{item['kind']}] {item['qualified_name']}{sig}")
    if res["truncated"]:
        print(f"... truncated ({len(res['items'])}/{res['total']} shown)")
    return 0


def _handle_slice(root: Path, args: argparse.Namespace, as_json: bool) -> int:
    from harness.code.slice_patch import format_slice_text, slice_file

    res = slice_file(root, args.file, args.start, args.end, include_hashes=bool(args.hashes))
    if as_json:
        _emit_json(res)
        return 0
    rendered = format_slice_text(res)
    if rendered:
        print(rendered)
    return 0


def _handle_patch(root: Path, args: argparse.Namespace, as_json: bool) -> int:
    from harness.code.slice_patch import patch_file

    spec = _load_patch_spec(args.spec)
    res = patch_file(root, args.file, spec)
    if as_json:
        _emit_json(res)
        return 0 if res["ok"] else 1
    if res["ok"]:
        print(
            f"PATCHED {res['file_path']}: {res['edits_applied']} edit(s), "
            f"{res['old_line_count']} -> {res['new_line_count']} lines"
        )
        return 0
    sys.stderr.write(res["diff"] + "\n")
    return 1


def _handle_refs(root: Path, args: argparse.Namespace, as_json: bool) -> int:
    from harness.code.queries import query_refs

    res = query_refs(root, args.symbol, limit=args.limit, use_rg=not bool(args.no_rg))
    if as_json:
        _emit_json(res)
        return 0
    if not res["items"]:
        print(f"0 references for '{res['symbol']}' (engine={res['engine']})")
        return 0
    for item in res["items"]:
        print(f"{item['file_path']}:L{item['line']}:{item['col']}| {item['text']}")
    if res["truncated"]:
        print(f"... truncated ({len(res['items'])}/{res['total']} shown)")
    return 0


def _handle_impacted(root: Path, db_path: Optional[Path], args: argparse.Namespace, as_json: bool) -> int:
    from harness.code.queries import query_impacted

    raw_files = getattr(args, "files", None)
    explicit_files: Optional[List[str]] = None
    if raw_files:
        explicit_files = [
            tok.strip()
            for entry in raw_files
            for tok in str(entry).split(",")
            if tok.strip()
        ]
    res = query_impacted(
        root,
        git_ref=getattr(args, "git_ref", None),
        files=explicit_files,
        max_depth=int(getattr(args, "depth", 3)),
        db_path=db_path,
    )
    if as_json:
        _emit_json(res)
        return 0
    if not res["changed_files"]:
        print("0 changed files detected.")
        return 0
    print(f"Changed ({len(res['changed_files'])}): {', '.join(res['changed_files'])}")
    sources = [it for it in res["items"] if it["role"] == "source"]
    tests = [it for it in res["items"] if it["role"] == "test"]
    if sources:
        print(f"Affected sources ({len(sources)}):")
        for it in sources:
            print(f"  {it['path']} ({it['reason']}, depth={it['depth']})")
    if tests:
        print(f"Affected tests ({len(tests)}):")
        for it in tests:
            print(f"  {it['path']} ({it['reason']}, depth={it['depth']})")
    else:
        print("Affected tests (0)")
    return 0


def _handle_lsp_diag(root: Path, args: argparse.Namespace, as_json: bool) -> int:
    from harness.code.lsp_bridge import probe_lsp_diagnostics

    res = probe_lsp_diagnostics(
        root,
        args.file,
        timeout=float(getattr(args, "timeout", 5.0)),
        limit=int(getattr(args, "limit", 100)),
    )
    if as_json:
        _emit_json(res)
        return 0
    if not res["available"]:
        print(f"[unavailable] {res['message']}")
        return 0
    if not res["items"]:
        suffix = " (timed out)" if res.get("timed_out") else ""
        print(f"{res['file_path']}: 0 diagnostics ({res['server']}){suffix}")
        return 0
    for item in res["items"]:
        code_part = f" [{item['code']}]" if item.get("code") else ""
        print(f"{item['file_path']}:L{item['line']}:{item['col']} {item['severity']}{code_part}: {item['message']}")
    if res["truncated"]:
        print(f"... truncated ({len(res['items'])}/{res['total']} shown)")
    return 0


def _handle_rebuild(root: Path, db_path: Optional[Path], as_json: bool) -> int:
    from harness.code.index import rebuild_index

    stats = rebuild_index(root, db_path=db_path)
    payload = {
        "v": 1,
        "items": [stats],
        "truncated": False,
        "total": 1,
        **stats,
    }
    if as_json:
        _emit_json(payload)
        return 0
    print(
        f"Rebuilt {stats['db_path']}: {stats['indexed']} files indexed, "
        f"{stats.get('test_map_edges', 0)} test_map edges in {stats['elapsed_ms']}ms"
    )
    return 0


def cmd_code(args: argparse.Namespace) -> int:
    """Dispatch entrypoint for `agyis code <action>`."""
    action = getattr(args, "code_action", None)
    as_json = bool(getattr(args, "json", False))
    root = Path(args.workspace).resolve() if getattr(args, "workspace", None) else Path.cwd().resolve()
    raw_db = getattr(args, "db", None)
    db_path = Path(raw_db).resolve() if raw_db is not None else None

    if not action:
        if as_json:
            _emit_json({
                "v": 1,
                "error": "Missing code action (outline, symbol, slice, patch, refs, impacted, lsp-diag, rebuild).",
                "items": [],
                "truncated": False,
                "total": 0,
            })
        else:
            print("Usage: agyis code {outline,symbol,slice,patch,refs,impacted,lsp-diag,rebuild} [options]")
        return 2

    try:
        if action == "outline":
            return _handle_outline(root, db_path, args, as_json)
        if action == "symbol":
            return _handle_symbol(root, db_path, args, as_json)
        if action == "slice":
            return _handle_slice(root, args, as_json)
        if action == "patch":
            return _handle_patch(root, args, as_json)
        if action == "refs":
            return _handle_refs(root, args, as_json)
        if action == "impacted":
            return _handle_impacted(root, db_path, args, as_json)
        if action == "lsp-diag":
            return _handle_lsp_diag(root, args, as_json)
        if action == "rebuild":
            return _handle_rebuild(root, db_path, as_json)
        raise ValueError(f"Unknown code action: {action}")
    except (FileNotFoundError, ValueError, json.JSONDecodeError, OSError) as exc:
        if as_json:
            _emit_json({"v": 1, "ok": False, "error": str(exc), "items": [], "truncated": False, "total": 0})
        else:
            sys.stderr.write(f"Error: {exc}\n")
        return 1


__all__ = [
    "cmd_code",
    "register_code_parser",
]
