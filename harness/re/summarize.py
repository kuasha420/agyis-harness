# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Local-LLM Reverse-Engineering Function Summarizer (`agyis re summarize`).

Gathers bounded <=8 KB evidence from `.dirtyroom/cache/decompile/` and SQLite
strings/xrefs, checks/writes Wave 3 overlay `annotations` via
`harness.re.knowledge.{ensure_schema_v2, upsert_annotation}`, and degrades
gracefully when no local LLM server is reachable.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sqlite3
import sys
from typing import Any, Dict, List, Optional, Tuple, Union

from harness.llm.client import LocalLlmClient, resolve_llm_config
from harness.llm.litert import GEMINI_API_PRIVACY_NOTICE, LiteRTRunner, run_local_gemma_json
from harness.re.cli_helpers import resolve_binary_id_by_name
from harness.re.knowledge import ensure_schema_v2, upsert_annotation
from harness.re.scaffold import discover_dirtyroom_dbs, get_dirtyroom_root, init_dirtyroom_db
from harness.utils.sqlite import get_db_connection

MAX_EVIDENCE_BYTES = 8192
LARGE_DECOMPILE_BYTES = 10 * 1024
_CACHE_KEY_RE = re.compile(r"^(.+)_[0-9a-f]{8}_(.+)\.c$", re.IGNORECASE)
_SUMMARIZE_SYSTEM_PROMPT = (
    "You are a concise binary analysis assistant summarizing decompiled pseudocode "
    "with neutral technical terminology. Respond strictly with JSON: "
    '{"suggested_name": str, "summary": str, "inputs": [str], '
    '"side_effects": [str], "confidence": float}.'
)


def _parse_va(raw: str) -> Optional[int]:
    s = str(raw or "").strip()
    try:
        return int(s, 16) if s.lower().startswith("0x") else (int(s, 10) if s.isdigit() else None)
    except ValueError:
        return None


def _open_rw_db(root: Optional[Path]) -> Optional[Tuple[sqlite3.Connection, Path]]:
    dr = Path(root) if root is not None else get_dirtyroom_root()
    if not dr:
        return None
    cands = discover_dirtyroom_dbs(dr)
    db_path = cands[0] if cands else (dr / "symbols" / "dirtyroom.db")
    if not cands:
        init_dirtyroom_db(db_path)
    conn = get_db_connection(db_path, timeout=10.0, row_factory=False)
    ensure_schema_v2(conn)
    return conn, dr


def _resolve_target_func(
    conn: sqlite3.Connection, target: str, binary_name: Optional[str],
) -> Tuple[Optional[int], str, str, Optional[int]]:
    bid = resolve_binary_id_by_name(conn, binary_name) if binary_name else None
    resolved_bname = Path(binary_name).name if binary_name else ""
    if bid is not None:
        brow = conn.execute("SELECT name FROM binaries WHERE id = ?", (bid,)).fetchone()
        resolved_bname = str(brow[0]) if brow and brow[0] else resolved_bname
    va = _parse_va(target)
    sql = "SELECT address, name, binary_id FROM functions WHERE " + ("address = ?" if va is not None else "name = ?")
    params: List[Any] = [va if va is not None else target]
    if bid is not None:
        sql += " AND binary_id = ?"
        params.append(bid)
    row = conn.execute(sql + " LIMIT 1", tuple(params)).fetchone()
    if row:
        fn_bid = int(row[2])
        if not resolved_bname:
            br = conn.execute("SELECT name FROM binaries WHERE id = ?", (fn_bid,)).fetchone()
            resolved_bname = str(br[0]) if br and br[0] else ""
        return int(row[0]), str(row[1] or ""), resolved_bname or "unknown", fn_bid
    return (va, "", resolved_bname or "unknown", bid) if va is not None else (None, target, resolved_bname or "unknown", bid)


def _read_cached_annotation(conn: sqlite3.Connection, binary_name: str, va_int: int) -> Optional[Dict[str, Any]]:
    row = conn.execute(
        "SELECT id, binary_name, va, symbol_name, signature, summary, confidence, evidence_ref, updated_at "
        "FROM annotations WHERE binary_name = ? AND va = ? LIMIT 1",
        (binary_name, va_int),
    ).fetchone()
    if not row or not str(row[5] or "").strip():
        return None
    va_hex = f"0x{int(row[2]):x}"
    return {
        "id": row[0], "binary_name": str(row[1]), "va": va_hex, "address": va_hex,
        "symbol_name": row[3], "signature": row[4], "summary": str(row[5]),
        "confidence": str(row[6] or "inferred"), "evidence_ref": row[7], "updated_at": row[8],
    }


def _find_decompile_cache_file(
    dr: Optional[Path], va_int: Optional[int], sym_name: str, binary_name: str,
) -> Optional[Path]:
    dec_dir = (dr / "cache" / "decompile") if dr else None
    if not dec_dir or not dec_dir.is_dir():
        return None
    needles = [n.lower() for n in (sym_name, f"0x{va_int:x}" if va_int is not None else "", f"{va_int:x}" if va_int is not None else "") if n]
    if not needles:
        return None
    bprefix = Path(binary_name).name.lower() if binary_name and binary_name != "unknown" else ""
    for cand in sorted(dec_dir.glob("*.c")):
        if cand.is_symlink() or not cand.is_file():
            continue
        low = cand.name.lower()
        if bprefix and not low.startswith(bprefix):
            continue
        if any(nd in low for nd in needles):
            return cand
    return None


def _gather_evidence(
    dr: Optional[Path], conn: sqlite3.Connection, va_int: Optional[int],
    sym_name: str, binary_name: str, binary_id: Optional[int], max_bytes: int = MAX_EVIDENCE_BYTES,
) -> Tuple[str, Optional[Path]]:
    parts: List[str] = [f"binary: {binary_name}"]
    if va_int is not None:
        parts.append(f"va: 0x{va_int:x}")
    if sym_name:
        parts.append(f"symbol: {sym_name}")
    cache_file = _find_decompile_cache_file(dr, va_int, sym_name, binary_name)
    if cache_file is not None:
        try:
            parts.append(f"\n--- decompiled ({cache_file.name}) ---\n" + cache_file.read_text(encoding="utf-8", errors="replace")[: max_bytes - 1024])
        except OSError:
            pass
    tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if va_int is not None and "xrefs" in tables:
        xsql = "SELECT from_addr, to_addr, xref_type FROM xrefs WHERE from_addr = ? OR to_addr = ?"
        xparams: List[Any] = [va_int, va_int]
        if binary_id is not None:
            xsql += " AND binary_id = ?"
            xparams.append(binary_id)
        xrows = conn.execute(xsql + " LIMIT 20", tuple(xparams)).fetchall()
        if xrows:
            parts.append("\n--- xrefs ---\n" + "\n".join(f"0x{int(f):x} -> 0x{int(t):x} ({xt})" for f, t, xt in xrows))
    if "strings" in tables:
        ssql = "SELECT address, value FROM strings" + (" WHERE binary_id = ?" if binary_id is not None else "") + " LIMIT 20"
        srows = conn.execute(ssql, (binary_id,) if binary_id is not None else ()).fetchall()
        if srows:
            parts.append("\n--- strings ---\n" + "\n".join(f"0x{int(a or 0):x}: {str(v)[:100]}" for a, v in srows))
    return "\n".join(parts).encode("utf-8", errors="replace")[:max_bytes].decode("utf-8", errors="ignore"), cache_file


def discover_large_decompile_targets(
    dirtyroom_root: Optional[Path] = None, *, binary_name: Optional[str] = None, min_bytes: int = LARGE_DECOMPILE_BYTES,
) -> List[str]:
    """Return target identifiers for cached `.c` files exceeding min_bytes."""
    dr = Path(dirtyroom_root) if dirtyroom_root is not None else get_dirtyroom_root()
    dec_dir = (dr / "cache" / "decompile") if dr else None
    if not dec_dir or not dec_dir.is_dir():
        return []
    bprefix = Path(binary_name).name.lower() if binary_name else ""
    hits: List[Tuple[int, str]] = []
    for p in dec_dir.glob("*.c"):
        if p.is_symlink() or not p.is_file() or (bprefix and not p.name.lower().startswith(bprefix)):
            continue
        try:
            sz = p.stat().st_size
        except OSError:
            continue
        if sz > min_bytes:
            m = _CACHE_KEY_RE.match(p.name)
            hits.append((sz, m.group(2) if m else p.stem))
    hits.sort(key=lambda item: item[0], reverse=True)
    return [t for _, t in hits]


def summarize_re_function(
    target: str, *, binary: Optional[str] = None, client: Optional[LocalLlmClient] = None,
    write_db: bool = True, force: bool = False, dirtyroom_root: Optional[Path] = None,
    prefer_backend: str = "auto", model: Optional[str] = None,
    litert_runner: Optional[LiteRTRunner] = None,
    workspace_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Summarize a binary function via local LLM / LiteRT / opt-in gemini_api and persist to Wave 3 overlay."""
    opened = _open_rw_db(dirtyroom_root)
    if opened is None:
        return {"ok": False, "offline": False, "cached": False, "target": target, "error": "No active .dirtyroom found"}
    conn, dr = opened
    try:
        va_int, sym_name, bname, bid = _resolve_target_func(conn, str(target), binary)
        if va_int is None:
            return {"ok": False, "offline": False, "cached": False, "target": target, "error": f"Function or VA not found: {target}"}
        if not force:
            cached = _read_cached_annotation(conn, bname, va_int)
            if cached is not None:
                return {"ok": True, "cached": True, "offline": False, "wrote_db": False, **cached}
        evidence, cache_file = _gather_evidence(dr, conn, va_int, sym_name, bname, bid)
        va_hex = f"0x{va_int:x}"
        res = run_local_gemma_json(
            [{"role": "system", "content": _SUMMARIZE_SYSTEM_PROMPT}, {"role": "user", "content": evidence}],
            digest={"binary_name": bname, "va": va_hex, "symbol_name": sym_name, "evidence": evidence},
            workspace_root=workspace_root,
            prefer_backend=prefer_backend,
            model=model,
            llm_client=client,
            litert_runner=litert_runner,
            validator=lambda d: bool(str(d.get("summary") or "").strip()),
        )
        raw_text_ok = (not res.ok) and res.backend == "local_openai" and bool(res.content.strip()) and not res.offline
        if not res.ok and not raw_text_ok:
            return {
                "ok": False, "offline": res.offline, "cached": False, "binary_name": bname,
                "va": va_hex, "address": va_hex, "error": res.error,
            }
        parsed = res.parsed or {}
        summary = str(parsed.get("summary") or res.content).strip()
        suggested = str(parsed.get("suggested_name") or "").strip() or sym_name or None
        model_used = res.model or (client.config.model if client is not None else "gemma4-26b")
        ref_prefix = "litert" if res.backend == "litert" else ("gemini-api" if res.backend == "gemini_api" else "local-llm")
        evidence_ref = f"{ref_prefix}:{model_used}"
        saved = upsert_annotation(
            conn, bname, va_int, symbol_name=suggested, summary=summary, confidence="inferred", evidence_ref=evidence_ref,
        ) if write_db else None
        out: Dict[str, Any] = {
            "ok": True, "cached": False, "offline": False, "wrote_db": bool(write_db),
            "backend": res.backend, "binary_name": bname, "va": va_hex, "address": va_hex,
            "symbol_name": saved["symbol_name"] if saved else suggested, "summary": summary,
            "inputs": parsed.get("inputs") if isinstance(parsed.get("inputs"), list) else [],
            "side_effects": parsed.get("side_effects") if isinstance(parsed.get("side_effects"), list) else [],
            "confidence": saved["confidence"] if saved else "inferred", "evidence_ref": evidence_ref,
            "cache_file": str(cache_file) if cache_file else None, "model": model_used, "latency_ms": res.latency_ms,
        }
        if res.backend == "gemini_api":
            out["privacy_notice"] = GEMINI_API_PRIVACY_NOTICE
        return out
    finally:
        conn.close()


def execute_cmd_re_summarize(args: argparse.Namespace) -> int:
    """CLI handler for `agyis re summarize`."""
    binary = getattr(args, "binary", None)
    write_db = not bool(getattr(args, "no_write_db", False)) and getattr(args, "write_db", True) is not False
    force = bool(getattr(args, "force", False))
    all_large = bool(getattr(args, "all_large", False))
    raw_targets = getattr(args, "targets", None) or getattr(args, "target", None) or []
    targets: List[str] = [raw_targets] if isinstance(raw_targets, str) else list(raw_targets)
    if all_large:
        targets.extend(lt for lt in discover_large_decompile_targets(binary_name=binary) if lt not in targets)
    if not targets:
        print("Error: specify function/VA target(s) or --all-large", file=sys.stderr)
        return 1
    prefer_backend = str(getattr(args, "backend", None) or "auto").strip().lower()
    raw_url = getattr(args, "url", None)
    raw_model = getattr(args, "model", None)
    use_client = bool(raw_url or (raw_model and prefer_backend != "gemini_api"))
    client = LocalLlmClient(resolve_llm_config(base_url=raw_url, model=raw_model)) if use_client else None
    if prefer_backend == "gemini_api":
        print(f"[PRIVACY] {GEMINI_API_PRIVACY_NOTICE}", file=sys.stderr)
    results = [
        summarize_re_function(
            t,
            binary=binary,
            client=client,
            write_db=write_db,
            force=force,
            prefer_backend=prefer_backend,
            model=str(raw_model).strip() if raw_model else None,
        )
        for t in targets
    ]
    payload: Dict[str, Any] = {"batch": True, "count": len(results), "results": results} if (len(results) > 1 or all_large) else results[0]
    exit_code = 0 if all(r.get("ok") for r in results) else 1
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2))
    else:
        for r in results:
            if r.get("ok"):
                tag = "cached" if r.get("cached") else r.get("model", "llm")
                print(f"{r['va']} {r.get('symbol_name') or '-'} [{tag}]: {r.get('summary', '')}")
            else:
                print(f"{r.get('va') or r.get('target')}: failed ({r.get('error')})", file=sys.stderr)
    return exit_code


__all__ = [
    "LARGE_DECOMPILE_BYTES", "MAX_EVIDENCE_BYTES",
    "discover_large_decompile_targets", "execute_cmd_re_summarize", "summarize_re_function",
]
