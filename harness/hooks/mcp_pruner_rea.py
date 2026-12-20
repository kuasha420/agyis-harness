# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Lossless-Default & Opt-In Compact REA Structural Pruner (Wave 2.1).

Strips session-static Ghidra/REA envelope boilerplate and the 20 empirically
verified static `limitations[]` prefixes while preserving 100% of dynamic
caveats, code semantics, addresses, and cross-reference counts. Includes
neutralization of Ghidra intrinsic-injection comments and local host/PDB paths.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
import tomllib
from typing import Any, Dict, List, Optional, Tuple

from harness.utils.state import atomic_write_json, get_state_dir, sanitize_conv_id, utc_now_iso

STATIC_LIMITATION_PREFIXES: Tuple[str, ...] = (
    "Default-space addresses use lowercase 0x-prefixed hexadecimal",
    "This session opens a caller-selected existing Ghidra project",
    "The original project is never opened by Ghidra or modified",
    "The analysis profile records the selected project content fingerprint",
    "The Ghidra Program references PDB ",
    "This session uses Ghidra ",
    "Pseudocode is Ghidra decompiler output",
    "External functions and functions without an analyzable body return null",
    "The direct address list projects exact Ghidra references to one address",
    "Synthetic Ghidra entry-point references without actionable memory sources are omitted",
    "The session serves operations only after Ghidra reports default auto-analysis complete",
    "The imported Program and temporary project are ephemeral and deleted on close",
    "Cancelling an active Ghidra request terminates its ephemeral database",
    "Bytes reflect Ghidra's initialized memory, including loader fixups",
    "An exact external entry resolves to its observed function identity",
    "Regex mode uses Java Pattern semantics",
    "Only Ghidra-defined string Data is observed",
    "For this case-insensitive literal search, raw_result contains Ghidra's candidate rows",
    "Ghidra's ReferenceManager returned no actionable references to this address",
    "Source caveats require native-context",
)

_GHIDRA_INJECTION_COMMENT_RE = re.compile(
    r"/\*\s*WARNING:\s*Function:\s*([A-Za-z0-9_@$:~]+)\s+replaced\s+with\s+injection:\s*([^*]+?)\s*\*/",
    re.IGNORECASE,
)
_BARE_INJECTION_COMMENT_RE = re.compile(
    r"(/\*\s*[^*]*?)\breplaced\s+with\s+injection\b([^*/]*\*/)",
    re.IGNORECASE,
)
_PDB_PATH_RE = re.compile(
    r"(?:[A-Za-z]:\\|/(?:home|Users|mnt|tmp)/)[^\s\"',;)]+\.(?:pdb|exe|dll|so|dylib)",
    re.IGNORECASE,
)
_LEADING_SPACES_RE = re.compile(r"^( +)", re.MULTILINE)
_COMPACT_LOCAL_DECL_RE = re.compile(
    r"^\s*(?:undefined[1248]?|ulonglong|longlong|uint|int|byte|char|ushort|short|float|double|bool|void)"
    r"\s*\*?\s*(?:[a-z]?Var\d+|local_[0-9a-f]+|auStack_[0-9a-f]+|in_[A-Z0-9]+|extraout_[A-Z0-9]+)"
    r"\s*(?:\[\d+\])?;\s*$"
)
_COMPACT_SCALAR_CAST_RE = re.compile(r"\((?:undefined[1248]?\s*\*?|ulonglong|longlong|uint)\)(?=[A-Za-z0-9_(])")
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")

_VALID_PROFILES = frozenset({"lossless", "compact", "off"})
_XREFS_PAGE_LIMIT = 100
_PROC_REFS_PAGE_LIMIT = 100
_IN_REFS_PAGE_LIMIT = 50
_SEEN_DIGEST_LIMIT = 16


def resolve_prune_profile(workspace_dir: Optional[Path] = None) -> str:
    """Resolves pruning profile: env override, then .agyis/policy.toml, default 'lossless'."""
    env_val = (os.environ.get("AGYIS_MCP_PRUNE_PROFILE") or "").strip().lower()
    if env_val in _VALID_PROFILES:
        return env_val
    if workspace_dir is not None:
        policy_path = Path(workspace_dir) / ".agyis" / "policy.toml"
        if policy_path.is_file():
            try:
                data = tomllib.loads(policy_path.read_text(encoding="utf-8"))
                section = data.get("mcp_pruner")
                raw_prof = (
                    section.get("profile")
                    if isinstance(section, dict) and isinstance(section.get("profile"), str)
                    else data.get("mcp_prune_profile")
                )
                if isinstance(raw_prof, str) and raw_prof.strip().lower() in _VALID_PROFILES:
                    return raw_prof.strip().lower()
            except (OSError, tomllib.TOMLDecodeError, ValueError) as exc:
                sys.stderr.write(f"[AGYIS MCP PRUNER] Warning: Failed reading policy.toml: {exc}\n")
    return "lossless"


def neutralize_safety_triggers(text: str) -> Tuple[str, int]:
    """Rewrites Ghidra intrinsic-injection comments & scrubs local binary/PDB paths."""
    if not text:
        return text, 0
    count = 0

    def _repl_fn(m: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return f"/* ghidra-note: intrinsic_substituted ({m.group(1).strip()} -> {m.group(2).strip()}) */"

    out = _GHIDRA_INJECTION_COMMENT_RE.sub(_repl_fn, text)

    def _repl_bare(m: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return f"{m.group(1)}intrinsic_substituted{m.group(2)}"

    out = _BARE_INJECTION_COMMENT_RE.sub(_repl_bare, out)
    out = _PDB_PATH_RE.sub(lambda m: f"<binary>/{Path(m.group(0).replace(chr(92), '/')).name}", out)
    return out, count


def _filter_limitations(limitations: Any) -> Tuple[List[str], int]:
    """Drops verified static boilerplate prefixes and preserves 100% of dynamic caveats."""
    if not isinstance(limitations, list):
        return [], 0
    caveats: List[str] = []
    neutralized = 0
    for item in limitations:
        if not isinstance(item, str):
            continue
        if any(item.startswith(prefix) for prefix in STATIC_LIMITATION_PREFIXES):
            continue
        cleaned, cnt = neutralize_safety_triggers(item)
        neutralized += cnt
        caveats.append(cleaned)
    return caveats, neutralized


def _pack_ref_flags(ref: Dict[str, Any]) -> str:
    """Packs instruction reference attributes into compact bitflags (C/J/I/D/R/W/P)."""
    ref_type = str(ref.get("type") or ref.get("ref_type") or ref.get("kind") or "").upper()
    flags: List[str] = []
    if ref.get("is_call") is True or "CALL" in ref_type:
        flags.append("C")
    if ref.get("is_jump") is True or "JUMP" in ref_type or "JMP" in ref_type:
        flags.append("J")
    if ref.get("is_indirect") is True or "INDIRECT" in ref_type or "COMPUTED" in ref_type:
        flags.append("I")
    if ref.get("is_data") is True or "DATA" in ref_type or "PARAM" in ref_type:
        flags.append("D")
    if ref.get("is_read") is True or "READ" in ref_type:
        flags.append("R")
    if ref.get("is_write") is True or "WRITE" in ref_type:
        flags.append("W")
    if ref.get("is_primary") is True or ref.get("primary") is True:
        flags.append("P")
    return "".join(flags)


def _write_cache_file(
    subdir: str,
    filename: str,
    data: Any,
    *,
    dirtyroom_root: Optional[Path] = None,
    state_dir: Optional[Path] = None,
) -> Optional[str]:
    """Atomically writes paginated full payload to dirtyroom cache or state dir fallback."""
    safe_name = _SAFE_NAME_RE.sub("_", filename).strip("_") or "payload.json"
    if not safe_name.endswith(".json"):
        safe_name += ".json"
    if dirtyroom_root is not None:
        target = dirtyroom_root / "cache" / subdir / safe_name
        display = f"{dirtyroom_root.name}/cache/{subdir}/{safe_name}"
    else:
        base = Path(state_dir) if state_dir is not None else get_state_dir()
        target = base / "mcp_cache" / subdir / safe_name
        display = str(target)
    try:
        atomic_write_json(target, data)
        return display
    except OSError as exc:
        sys.stderr.write(f"[AGYIS MCP PRUNER] Warning: Failed writing cache '{target}': {exc}\n")
        return None


def _check_and_mark_seen_subject(conv_id: str, sha256: str, state_dir: Optional[Path]) -> bool:
    """Tracks per-CID seen binary digests (bounded to 16) to omit repeated subject metadata."""
    if not sha256:
        return False
    base = Path(state_dir) if state_dir is not None else get_state_dir()
    path = base / f"rea_pruner_seen_{sanitize_conv_id(conv_id)}.json"
    seen: List[str] = []
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                seen = [str(x) for x in loaded if isinstance(x, str)]
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            sys.stderr.write(f"[AGYIS MCP PRUNER] Warning: Failed reading seen digests: {exc}\n")
    digest_key = sha256[:12]
    if digest_key in seen:
        return True
    seen.append(digest_key)
    if len(seen) > _SEEN_DIGEST_LIMIT:
        seen = seen[-_SEEN_DIGEST_LIMIT:]
    try:
        atomic_write_json(path, seen)
    except OSError as exc:
        sys.stderr.write(f"[AGYIS MCP PRUNER] Warning: Failed writing seen digests: {exc}\n")
    return False


def _update_session_open_binary(
    conv_id: str,
    subtool: str,
    norm_result: Any,
    *,
    dirtyroom_root: Optional[Path],
    state_dir: Optional[Path],
) -> None:
    """Fail-open update of rea_session_<cid>.json last_open_binary on open/session responses."""
    if subtool not in ("open_binary", "binary_session") or not isinstance(norm_result, dict):
        return
    if subtool == "binary_session" and not norm_result.get("open", norm_result.get("is_open", False)):
        return
    raw_path = norm_result.get("path") or norm_result.get("binary_path")
    if not raw_path and isinstance(norm_result.get("subject"), dict):
        raw_path = norm_result["subject"].get("local_path")
    if not raw_path and isinstance(norm_result.get("target"), dict):
        raw_path = norm_result["target"].get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return
    target_path = raw_path.strip()
    base = Path(state_dir) if state_dir is not None else get_state_dir()
    sess_file = base / f"rea_session_{sanitize_conv_id(conv_id)}.json"
    record = {
        "conversation_id": conv_id or "default",
        "last_open_binary": target_path,
        "binary_name": Path(target_path.replace("\\", "/")).name,
        "dirtyroom_root": str(dirtyroom_root) if dirtyroom_root is not None else "",
        "updated_at": utc_now_iso(strip_microseconds=True),
    }
    try:
        atomic_write_json(sess_file, record)
    except OSError as exc:
        sys.stderr.write(f"[AGYIS MCP PRUNER] Warning: Failed updating session binary state: {exc}\n")


def _compact_pseudocode(code: str, profile: str) -> Tuple[str, int]:
    """Lossless 2:1 indent halving + safety neutralization; compact trims Ghidra boilerplate."""
    cleaned, neutralized = neutralize_safety_triggers(code)
    out_lines: List[str] = []
    for raw_line in cleaned.splitlines():
        if not raw_line.strip():
            continue
        if profile == "compact" and _COMPACT_LOCAL_DECL_RE.match(raw_line):
            continue
        m = _LEADING_SPACES_RE.match(raw_line)
        if m:
            spaces = len(m.group(1))
            halved = " " * (spaces // 2 + (spaces % 2))
            line = halved + raw_line[spaces:]
        else:
            line = raw_line
        if profile == "compact":
            line = _COMPACT_SCALAR_CAST_RE.sub("", line)
        out_lines.append(line.rstrip())
    return "\n".join(out_lines), neutralized


def _pack_procedure_summary(proc: Any) -> Optional[Dict[str, Any]]:
    """Flattens a nested REA procedure dict into compact identity and body fields."""
    if not isinstance(proc, dict):
        return None
    sym = proc.get("symbol") if isinstance(proc.get("symbol"), dict) else {}
    cls = proc.get("classification") if isinstance(proc.get("classification"), dict) else {}
    body = proc.get("body") if isinstance(proc.get("body"), dict) else {}
    summary: Dict[str, Any] = {}
    addr = proc.get("address") or proc.get("entry") or proc.get("addr")
    name = proc.get("name") or sym.get("name") or proc.get("value")
    if addr is not None:
        summary["addr"] = addr
    if name is not None:
        summary["name"] = name
    if (sym_src := sym.get("source") or proc.get("sym_src")) is not None:
        summary["sym_src"] = sym_src
    if "external" in cls or "external" in proc:
        summary["external"] = bool(cls.get("external", proc.get("external", False)))
    if "thunk" in cls or "thunk" in proc:
        summary["thunk"] = bool(cls.get("thunk", proc.get("thunk", False)))
    if isinstance(body.get("ranges"), list):
        summary["ranges"] = body["ranges"]
    size = body.get("byte_length") if body.get("byte_length") is not None else body.get("size", proc.get("bytes"))
    if size is not None:
        summary["bytes"] = size
    return summary


def _pack_search_or_xrefs(
    subtool: str, norm_result: Any, params: Dict[str, Any], *, dirtyroom_root: Optional[Path], state_dir: Optional[Path]
) -> Tuple[Any, Dict[str, str], bool]:
    """Packs binary_session, xrefs, read_bytes, search_strings, search_procedures, search_bytes."""
    if subtool == "binary_session" and isinstance(norm_result, dict):
        prov = norm_result.get("provider")
        prov_str = f"{prov.get('name') or prov.get('id')}:{prov.get('version') or ''}".rstrip(":") if isinstance(prov, dict) else prov
        subj = norm_result.get("subject") if isinstance(norm_result.get("subject"), dict) else {}
        tgt = norm_result.get("target") if isinstance(norm_result.get("target"), dict) else {}
        raw_path = norm_result.get("path") or norm_result.get("binary_path") or subj.get("local_path") or tgt.get("path")
        packed = {
            "open": bool(norm_result.get("open", norm_result.get("is_open", False))),
            "path": Path(str(raw_path).replace("\\", "/")).name if raw_path else None,
            "format": norm_result.get("format") or subj.get("format") or tgt.get("format"),
            "arch": norm_result.get("arch") or norm_result.get("architecture") or subj.get("architecture") or tgt.get("architecture"),
            "provider": prov_str,
            "providers": len(caps) if isinstance(caps := norm_result.get("capabilities"), (list, dict)) else None,
            "investigation": norm_result.get("investigation"),
            "activity": norm_result.get("activity"),
            "cleanup_pending": norm_result.get("cleanup_pending"),
        }
        return {k: v for k, v in packed.items() if v is not None}, {}, False

    if subtool == "xrefs" and isinstance(norm_result, list):
        if len(norm_result) <= _XREFS_PAGE_LIMIT:
            return norm_result, {}, False
        cache_path = _write_cache_file(
            "xrefs", f"xrefs_{params.get('address') or 'unknown'}.json", norm_result,
            dirtyroom_root=dirtyroom_root, state_dir=state_dir,
        )
        out_xr: Dict[str, Any] = {"total": len(norm_result), "shown": _XREFS_PAGE_LIMIT, "items": norm_result[:_XREFS_PAGE_LIMIT]}
        if cache_path:
            out_xr["full_cache"] = cache_path
        return out_xr, {"total": str(len(norm_result)), "shown": str(_XREFS_PAGE_LIMIT)}, cache_path is not None

    if subtool == "search_strings" and isinstance(norm_result, list):
        rows = [
            [e.get("address"), e.get("value"), sm.get("encoding", e.get("encoding")), sm.get("byte_length", e.get("byte_length"))]
            for e in norm_result if isinstance(e, dict)
            for sm in (e.get("string") if isinstance(e.get("string"), dict) else {},)
        ]
        return {"cols": ["addr", "val", "enc", "len"], "rows": rows}, {}, False

    if subtool == "search_procedures" and isinstance(norm_result, list):
        rows = [
            [e.get("address"), e.get("value") if e.get("value") is not None else e.get("name"), sym.get("source", e.get("src"))]
            for e in norm_result if isinstance(e, dict)
            for sym in (e.get("symbol") if isinstance(e.get("symbol"), dict) else {},)
        ]
        return {"cols": ["addr", "name", "src"], "rows": rows}, {}, False

    if subtool == "search_bytes" and isinstance(norm_result, dict):
        searched = norm_result.get("searched") if isinstance(norm_result.get("searched"), dict) else {}
        out_sb: Dict[str, Any] = {
            "matches": norm_result.get("matches", []),
            "searched_bytes": norm_result.get("searched_bytes", searched.get("bytes", searched.get("total_bytes"))),
            "complete": norm_result.get("complete", searched.get("complete")),
            "next_cursor": norm_result.get("next_cursor"),
        }
        return {k: v for k, v in out_sb.items() if v is not None}, {}, False

    return norm_result, {}, False


def _pack_ref_rows(items: List[Any]) -> List[List[Any]]:
    """Packs instruction reference dicts into columnar [src, tgt, type, op_idx, flags] rows."""
    return [
        [
            r.get("source_address", r.get("from", r.get("src"))),
            r.get("target_address", r.get("to", r.get("tgt"))),
            r.get("type") or r.get("ref_type") or r.get("kind"),
            r.get("operand_index", r.get("op_idx")),
            _pack_ref_flags(r),
        ]
        for r in items if isinstance(r, dict)
    ]


def _pack_proc_refs_or_instr(
    subtool: str, norm_result: Any, params: Dict[str, Any], *, dirtyroom_root: Optional[Path], state_dir: Optional[Path]
) -> Tuple[Any, Dict[str, str], bool]:
    """Packs resolve_containing_procedure, procedure_references, and inspect_native_instruction."""
    if subtool == "resolve_containing_procedure" and isinstance(norm_result, dict):
        query = norm_result.get("query") or params.get("address")
        proc = norm_result.get("procedure")
        if proc is None or norm_result.get("found") is False:
            return {"query": query, "found": False}, {}, False
        return {"query": query, "found": True, **(_pack_procedure_summary(proc) or {})}, {}, False

    if subtool == "procedure_references" and isinstance(norm_result, dict):
        procs: Dict[str, Dict[str, Any]] = {}

        def _reg(p_obj: Any) -> Optional[str]:
            if isinstance(p_obj, str):
                return p_obj
            ps = _pack_procedure_summary(p_obj)
            if not ps or not ps.get("addr"):
                return None
            p_addr = str(ps["addr"])
            procs.setdefault(p_addr, {k: ps[k] for k in ("name", "bytes", "external", "thunk") if ps.get(k) not in (None, False)})
            return p_addr

        top_proc = _pack_procedure_summary(norm_result.get("procedure"))
        raw_refs = norm_result.get("references") if isinstance(norm_result.get("references"), list) else []
        rows = [
            [
                r.get("source_address", r.get("from", r.get("src"))),
                r.get("target_address", r.get("to", r.get("tgt"))),
                _reg(r.get("source_procedure")),
                _reg(r.get("target_procedure")),
                r.get("kind") or r.get("type") or r.get("ref_type"),
            ]
            for r in raw_refs if isinstance(r, dict)
        ]
        out_pr: Dict[str, Any] = {
            **({"procedure": top_proc} if top_proc else {}),
            **({"direction": norm_result["direction"]} if norm_result.get("direction") is not None else {}),
            "procs": procs,
            "ref_cols": ["src", "tgt", "src_proc", "tgt_proc", "kind"],
            "refs": rows[:_PROC_REFS_PAGE_LIMIT] if len(rows) > _PROC_REFS_PAGE_LIMIT else rows,
            **({"unresolved_calls": norm_result["unresolved_calls"]} if norm_result.get("unresolved_calls") else {}),
        }
        if len(rows) > _PROC_REFS_PAGE_LIMIT:
            tag = str(params.get("procedure") or (top_proc or {}).get("addr") or "unknown")
            cp = _write_cache_file("mcp_spill", f"procedure_references_{tag}.json", norm_result, dirtyroom_root=dirtyroom_root, state_dir=state_dir)
            out_pr["total_refs"] = len(rows)
            if cp:
                out_pr["full_cache"] = cp
            return out_pr, {"total_refs": str(len(rows)), "shown": str(_PROC_REFS_PAGE_LIMIT)}, cp is not None
        return out_pr, {}, False

    if subtool == "inspect_native_instruction" and isinstance(norm_result, dict):
        keep = ("address", "status", "procedure", "architecture", "bytes", "length", "mnemonic", "raw_disassembly", "flow")
        out_ins: Dict[str, Any] = {k: norm_result[k] for k in keep if k in norm_result}
        cols = ["src", "tgt", "type", "op_idx", "flags"]
        out_refs = norm_result.get("references") if isinstance(norm_result.get("references"), list) else []
        in_refs = norm_result.get("incoming_references") if isinstance(norm_result.get("incoming_references"), list) else []
        out_ins["refs"] = {"cols": cols, "rows": _pack_ref_rows(out_refs)} if out_refs else []
        if len(in_refs) > _IN_REFS_PAGE_LIMIT:
            tag = str(norm_result.get("address") or params.get("address") or "unknown")
            cp = _write_cache_file("mcp_spill", f"inspect_native_instruction_{tag}.json", norm_result, dirtyroom_root=dirtyroom_root, state_dir=state_dir)
            in_pack: Dict[str, Any] = {"total": len(in_refs), "shown": _IN_REFS_PAGE_LIMIT, "cols": cols, "rows": _pack_ref_rows(in_refs[:_IN_REFS_PAGE_LIMIT])}
            if cp:
                in_pack["full_cache"] = cp
            out_ins["in_refs"] = in_pack
            return out_ins, {}, cp is not None
        out_ins["in_refs"] = {"cols": cols, "rows": _pack_ref_rows(in_refs)} if in_refs else []
        return out_ins, {}, False

    return norm_result, {}, False


def _pack_tool_body(
    subtool: str, norm_result: Any, params: Dict[str, Any], *, profile: str, dirtyroom_root: Optional[Path], state_dir: Optional[Path]
) -> Tuple[str, Dict[str, str], int, bool]:
    """Routes REA tool result to lossless/compact packer and returns (body, hdr_kv, neutralized, cached)."""
    if subtool in ("procedure_pseudo_code", "procedure_assembly"):
        code_text = norm_result if isinstance(norm_result, str) else next(
            (norm_result[k] for k in ("pseudo_code", "pseudocode", "assembly", "code", "text") if isinstance(norm_result, dict) and isinstance(norm_result.get(k), str)),
            None,
        )
        if code_text is not None:
            packed_code, cnt = _compact_pseudocode(code_text, profile) if subtool == "procedure_pseudo_code" else neutralize_safety_triggers(code_text)
            return packed_code, {}, cnt, False
    if subtool in ("binary_session", "xrefs", "read_bytes", "search_strings", "search_procedures", "search_bytes"):
        packed_obj, extra_hdr, cached = _pack_search_or_xrefs(subtool, norm_result, params, dirtyroom_root=dirtyroom_root, state_dir=state_dir)
    elif subtool in ("resolve_containing_procedure", "procedure_references", "inspect_native_instruction"):
        packed_obj, extra_hdr, cached = _pack_proc_refs_or_instr(subtool, norm_result, params, dirtyroom_root=dirtyroom_root, state_dir=state_dir)
    else:
        packed_obj, extra_hdr, cached = norm_result, {}, False
    cleaned_body, cnt = neutralize_safety_triggers(json.dumps(packed_obj, separators=(",", ":"), ensure_ascii=False))
    return cleaned_body, extra_hdr, cnt, cached


def _resolve_dirtyroom_root(workspace_dir: Optional[Path]) -> Optional[Path]:
    """Finds an existing .dirtyroom directory without creating one."""
    if workspace_dir is None:
        return None
    cand = Path(workspace_dir) / ".dirtyroom"
    return cand if cand.is_dir() else None


def _tee_cache_and_working_set(
    op: str,
    envelope: Dict[str, Any],
    params: Dict[str, Any],
    payload_target: Any,
    body: str,
    *,
    conv_id: str,
    dirtyroom_root: Optional[Path],
) -> bool:
    """Fail-open tee of non-error REA results to Tier-1 cache and dirtyroom working_set."""
    if dirtyroom_root is None or op not in ("procedure_pseudo_code", "xrefs", "read_bytes"):
        return False
    subj = envelope.get("subject") if isinstance(envelope.get("subject"), dict) else {}
    raw_bname = subj.get("name") or subj.get("local_path") or params.get("document") or "target"
    binary_name = Path(str(raw_bname).replace("\\", "/")).name or "target"
    raw_va = params.get("procedure") if op == "procedure_pseudo_code" else params.get("address")
    if raw_va is None:
        return False
    try:
        from harness.re.cache import compute_cache_key, write_cache_entry

        bin_cand = dirtyroom_root / "binaries" / binary_name
        bin_p = bin_cand if bin_cand.is_file() else None
        cache_key = compute_cache_key(bin_p, binary_name, str(raw_va))
        if op == "procedure_pseudo_code":
            cat, ext = "decompile", ".c"
            content = body if body.endswith("\n") else body + "\n"
        else:
            cat, ext = op, ".json"
            content = json.dumps(payload_target, separators=(",", ":"), ensure_ascii=False)
        cache_path = write_cache_entry(dirtyroom_root, cat, cache_key, content, ext=ext)
    except (OSError, ValueError, ImportError) as exc:
        sys.stderr.write(f"[AGYIS MCP PRUNER] Warning: Cache tee skipped for {op}: {exc}\n")
        return False

    try:
        import sqlite3
        from harness.re.address import parse_int_address
        from harness.re.knowledge import ensure_schema_v2, record_working_set
        from harness.re.scaffold import discover_dirtyroom_dbs

        va_int = parse_int_address(raw_va)
        dbs = discover_dirtyroom_dbs(dirtyroom_root)
        if va_int is not None and dbs:
            conn = sqlite3.connect(str(dbs[0]), timeout=0.5)
            try:
                ensure_schema_v2(conn)
                record_working_set(
                    conn,
                    conv_id or "default",
                    binary_name,
                    va_int,
                    op,
                    cache_path=str(cache_path),
                )
            finally:
                conn.close()
    except (OSError, ValueError, ImportError, Exception) as exc:
        sys.stderr.write(f"[AGYIS MCP PRUNER] Warning: working_set update skipped for {op}: {exc}\n")
    return True


def _decorate_pruned_output(
    text: str,
    *,
    dirtyroom_root: Optional[Path],
    binary_name: Optional[str],
) -> str:
    """Fail-open decoration of pruned REA responses with Regent overlay tags."""
    if dirtyroom_root is None or not text:
        return text
    try:
        from harness.re.knowledge import decorate_text_with_overlay

        return decorate_text_with_overlay(text, dirtyroom_root=dirtyroom_root, binary_name=binary_name)
    except (OSError, ValueError, ImportError, Exception) as exc:
        sys.stderr.write(f"[AGYIS MCP PRUNER] Warning: Overlay decoration skipped: {exc}\n")
        return text


_REA_WRAPPED_RESULT_KEYS = ("open", "capabilities", "investigation", "normalized_result", "providers", "documents", "procedures")
_REA_ENVELOPE_KEYS = ("normalized_result", "evidence_id", "analysis_profile", "limitations", "predicate_type")


def _unwrap_rea_envelope(envelope: Dict[str, Any], subtool: str) -> Optional[Tuple[str, Dict[str, Any], Any]]:
    """Extracts (op, meta_envelope, payload_target) for standard and {"result": {...}} REA envelopes."""
    op = str(envelope.get("operation") or subtool or "unknown")
    if any(k in envelope for k in _REA_ENVELOPE_KEYS):
        nr = envelope.get("normalized_result")
        return op, envelope, (nr if nr is not None else envelope.get("raw_result"))
    wrapped = envelope.get("result")
    if not isinstance(wrapped, dict):
        return None
    if op != "binary_session" and not any(k in wrapped for k in _REA_WRAPPED_RESULT_KEYS):
        return None
    if (
        wrapped.get("error") or wrapped.get("isError") is True
        or wrapped.get("ok") is False or str(wrapped.get("status") or "").upper() == "ERROR"
    ):
        return None
    if any(k in wrapped for k in _REA_ENVELOPE_KEYS):
        nr = wrapped.get("normalized_result")
        return str(wrapped.get("operation") or op), wrapped, (nr if nr is not None else wrapped.get("raw_result", wrapped))
    return op, envelope, wrapped


def prune_rea_envelope(
    envelope: Dict[str, Any], *, subtool: str, conv_id: str = "default", profile: str = "lossless",
    workspace_dir: Optional[Path] = None, state_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Prunes a parsed REA JSON envelope dict, preserving errors, caveats, and semantics."""
    noop = {"output": "", "was_pruned": False, "profile": profile, "cache_written": False, "safety_neutralized": 0}
    if (
        profile == "off" or envelope.get("error") or envelope.get("isError") is True
        or envelope.get("ok") is False or str(envelope.get("status") or "").upper() == "ERROR"
    ):
        return noop
    unwrapped = _unwrap_rea_envelope(envelope, subtool)
    if unwrapped is None:
        return noop
    op, meta_env, payload_target = unwrapped
    params = meta_env.get("parameters") if isinstance(meta_env.get("parameters"), dict) else {}
    dirtyroom_root = _resolve_dirtyroom_root(workspace_dir)
    _update_session_open_binary(conv_id, op, payload_target, dirtyroom_root=dirtyroom_root, state_dir=state_dir)
    if op == "binary_session" and isinstance(payload_target, dict) and "provider" not in payload_target and isinstance(meta_env.get("provider"), dict):
        payload_target = {**payload_target, "provider": meta_env["provider"]}

    body, extra_hdr, neutralized, cached = _pack_tool_body(op, payload_target, params, profile=profile, dirtyroom_root=dirtyroom_root, state_dir=state_dir)
    if _tee_cache_and_working_set(op, meta_env, params, payload_target, body, conv_id=conv_id, dirtyroom_root=dirtyroom_root):
        cached = True
    caveats, lim_neutralized = _filter_limitations(meta_env.get("limitations"))
    neutralized += lim_neutralized

    hdr_parts: List[str] = [f"rea:{op}"]
    for pk in ("procedure", "address", "direction", "pattern", "mode", "case_sensitive", "length"):
        if params.get(pk) is not None:
            pv = params[pk]
            hdr_parts.append(f"{pk}={str(pv).lower() if isinstance(pv, bool) else pv}")
    if isinstance(ev_id := meta_env.get("evidence_id"), str) and ev_id:
        hdr_parts.append(f"ev={ev_id if os.environ.get('AGYIS_RE_FULL_EVIDENCE_ID') == '1' else ev_id[:15]}")
    subj = meta_env.get("subject")
    subj_name: Optional[str] = None
    if isinstance(subj, dict):
        subj_name = Path(str(subj.get("name") or subj.get("local_path") or "bin").replace("\\", "/")).name
        sha = ((subj.get("digest") or {}).get("sha256") or "") if isinstance(subj.get("digest"), dict) else ""
        if sha and not _check_and_mark_seen_subject(conv_id, str(sha), state_dir):
            hdr_parts.append(f"subj={subj_name}:{str(sha)[:12]}:{subj.get('format') or ''}:{subj.get('architecture') or subj.get('arch') or ''}")
    if profile == "compact":
        hdr_parts.append("mode=compact")
    hdr_parts.extend(f"{hk}={hv}" for hk, hv in extra_hdr.items())

    lines: List[str] = ["[" + " ".join(hdr_parts) + "]", body]
    if isinstance(rc := meta_env.get("relationship_coverage"), dict):
        rc_out: Dict[str, Any] = {"status": rc.get("status"), "reason": rc.get("reason")}
        if rc.get("limited_directions"):
            rc_out["limited_directions"] = rc["limited_directions"]
        lines.append(f"rel_cov: {json.dumps(rc_out, separators=(',', ':'), ensure_ascii=False)}")
    if caveats:
        lines.append("caveats: " + " | ".join(caveats))
    for list_key in ("locations", "evidence_links"):
        if isinstance(lv := meta_env.get(list_key), list) and lv:
            scrubbed, l_cnt = neutralize_safety_triggers(json.dumps(lv, separators=(",", ":"), ensure_ascii=False))
            neutralized += l_cnt
            lines.append(f"{list_key}: {scrubbed}")
    output_text = _decorate_pruned_output("\n".join(lines), dirtyroom_root=dirtyroom_root, binary_name=subj_name)
    return {"output": output_text, "was_pruned": True, "profile": profile, "cache_written": cached, "safety_neutralized": neutralized}


def prune_rea_text(
    raw_text: str, *, subtool: str, conv_id: str = "default", profile: Optional[str] = None,
    workspace_dir: Optional[Path] = None, state_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Parses raw REA JSON text and delegates to prune_rea_envelope() fail-open."""
    eff_profile = profile if profile in _VALID_PROFILES else resolve_prune_profile(workspace_dir)
    noop = {"output": raw_text, "was_pruned": False, "profile": eff_profile, "cache_written": False, "safety_neutralized": 0}
    if eff_profile == "off" or not raw_text:
        return noop
    trimmed = raw_text.strip()
    if not trimmed.startswith("{"):
        return noop
    try:
        parsed = json.loads(trimmed)
    except (json.JSONDecodeError, ValueError):
        return noop
    if not isinstance(parsed, dict):
        return noop
    res = prune_rea_envelope(parsed, subtool=subtool, conv_id=conv_id, profile=eff_profile, workspace_dir=workspace_dir, state_dir=state_dir)
    if not res["was_pruned"]:
        res["output"] = raw_text
    return res


__all__ = [
    "STATIC_LIMITATION_PREFIXES",
    "neutralize_safety_triggers",
    "prune_rea_envelope",
    "prune_rea_text",
    "resolve_prune_profile",
]
