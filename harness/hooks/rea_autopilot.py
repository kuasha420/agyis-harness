#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Active PreToolUse REA Autopilot & Strict Read-Only Auto-Approve Classifier (Wave 2.3).

1. Schema-driven alias remapping and `additionalProperties: false` unknown-key stripping
   across the 15 inspected REA tool schemas (plus `read_bytes` length clamping).
2. PE/ELF FileOffset / RVA / Interior-VA -> containing function entry VA translation
   with ambiguity protection via `dirtyroom.db`.
3. Per-conversation `last_open_binary` session tracking and safe Ghidra lock recovery.
4. Strict read-only `auto_approve` command classifier rejecting shell metacharacters,
   chaining, redirects, substitutions, mutating flags, and pause-gated execution.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import sys
from typing import Any, Dict, List, Optional, Tuple

from harness.hooks.gate_state import read_pause_gate_status
from harness.utils.sqlite import open_readonly_sqlite
from harness.utils.state import atomic_write_json, get_state_dir, sanitize_conv_id, utc_now_iso

_HEX_ADDR_STR_RE = re.compile(r"^0x[0-9a-fA-F]+$")
_SHELL_METACHAR_DISQUALIFY_RE = re.compile(r"(?:[;&|`<>()\n\r]|\$\(|\$\{)")
_SAFE_EXPORT_PATH_PREFIX_RE = re.compile(r'^export PATH="[A-Za-z0-9_./:\-\$\\ ]+";\s*')
_SAFE_PAGER_PREFIX_RE = re.compile(r"^(?:SYSTEMD_)?PAGER=cat\s+")

MAX_AUTO_APPROVE_CMD_LEN: int = 512
MAX_READ_BYTES_LENGTH: int = 4096

_REA_FALLBACK_ALLOWED_PROPS: Dict[str, frozenset[str]] = {
    "inspect_address_context": frozenset({"address", "document"}),
    "xrefs": frozenset({"address", "document"}),
    "read_bytes": frozenset({"address", "document", "length"}),
    "search_strings": frozenset({"case_sensitive", "detail", "document", "mode", "pattern"}),
    "open_binary": frozenset({"architecture", "entry_point", "flash_offset", "format", "partition_table_offset", "path", "provider_id", "snapshot_path"}),
    "find_xrefs_to_name": frozenset({"name"}),
    "read_function_instructions": frozenset({"document", "procedure"}),
    "procedure_pseudo_code": frozenset({"analysis", "detail", "document", "procedure"}),
    "procedure_assembly": frozenset({"document", "procedure"}),
    "procedure_references": frozenset({"detail", "direction", "document", "procedure"}),
    "resolve_containing_procedure": frozenset({"address", "detail", "document"}),
    "search_procedures": frozenset({"case_sensitive", "detail", "document", "mode", "pattern"}),
    "binary_session": frozenset({"detail", "expected_catalog_digest", "expected_package_version", "expected_server_path", "refresh_candidates"}),
    "inspect_native_instruction": frozenset({"address", "document"}),
    "search_bytes": frozenset({"cursor", "document", "end", "limit", "mask", "pattern", "start"}),
}

_REA_REQUIRED_KEYS: Dict[str, frozenset[str]] = {
    "inspect_address_context": frozenset({"address"}),
    "xrefs": frozenset(),
    "read_bytes": frozenset({"address"}),
    "search_strings": frozenset({"pattern"}),
    "open_binary": frozenset({"path"}),
    "find_xrefs_to_name": frozenset({"name"}),
    "read_function_instructions": frozenset({"procedure"}),
    "procedure_pseudo_code": frozenset({"procedure"}),
    "procedure_assembly": frozenset({"procedure"}),
    "procedure_references": frozenset({"procedure"}),
    "resolve_containing_procedure": frozenset({"address"}),
    "search_procedures": frozenset({"pattern"}),
    "binary_session": frozenset(),
    "inspect_native_instruction": frozenset({"address"}),
    "search_bytes": frozenset({"pattern"}),
}

_PROC_ALIASES: Dict[str, str] = {
    k: "procedure" for k in ("Address", "address", "addr", "va", "procedure_name", "function", "name", "target", "proc")
}
_ADDR_ALIASES: Dict[str, str] = {"Address": "address", "addr": "address", "va": "address"}
_SEARCH_ALIASES: Dict[str, str] = {
    "query": "pattern", "Query": "pattern", "search": "pattern",
    "text": "pattern", "pattern_str": "pattern", "substring": "pattern",
    "caseSensitive": "case_sensitive",
}
_REA_ALIAS_TABLE: Dict[str, Dict[str, str]] = {
    "inspect_address_context": _ADDR_ALIASES,
    "xrefs": {**_ADDR_ALIASES, "target": "address"},
    "read_bytes": {**_ADDR_ALIASES, **{k: "length" for k in ("Size", "size", "Length", "count", "bytes", "len", "num_bytes")}},
    "search_strings": _SEARCH_ALIASES,
    "search_procedures": {**_SEARCH_ALIASES, "name": "pattern"},
    "open_binary": {
        **{k: "path" for k in ("Target", "target", "file_path", "filePath", "binary_path", "binary", "file")},
        "arch": "architecture",
        "provider": "provider_id",
    },
    "find_xrefs_to_name": {k: "name" for k in ("pattern", "symbol", "symbol_name", "query", "target")},
    "read_function_instructions": _PROC_ALIASES,
    "procedure_pseudo_code": _PROC_ALIASES,
    "procedure_assembly": _PROC_ALIASES,
    "procedure_references": _PROC_ALIASES,
    "resolve_containing_procedure": {**_ADDR_ALIASES, "procedure": "address"},
    "inspect_native_instruction": _ADDR_ALIASES,
}

_VA_RESOLVE_TOOLS: frozenset[str] = frozenset({"procedure_pseudo_code", "procedure_assembly", "read_function_instructions"})
_RE_READONLY_SUBCMDS: frozenset[str] = frozenset({"find", "addr", "read", "xrefs", "disasm", "scan", "vtable", "status", "context"})
_VERIFY_ALLOWED_FLAGS: frozenset[str] = frozenset({"--spec", "--anti-synthetic", "--json", "--workspace", "-w", "--test-path"})
_MUTATING_FLAGS: frozenset[str] = frozenset({
    "--apply", "--revert", "--write", "--overwrite", "--sync", "--scaffold",
    "--force", "--clear", "--clean", "--delete", "--remove", "--reset",
})


def _is_env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes")


def _session_state_path(conv_id: Optional[str] = None, state_dir: Optional[Path] = None) -> Path:
    base = Path(state_dir) if state_dir is not None else get_state_dir()
    safe_cid = sanitize_conv_id(conv_id or "default")
    return base / f"rea_session_{safe_cid}.json"


def load_rea_session_state(
    conv_id: Optional[str] = None,
    state_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Loads persisted per-conversation REA session state, returning {} if absent or invalid."""
    path = _session_state_path(conv_id=conv_id, state_dir=state_dir)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        sys.stderr.write(f"[AGYIS REA AUTOPILOT] Warning: Failed to load session state '{path}': {exc}\n")
        return {}


def record_rea_open_binary(
    binary_path: str,
    conv_id: Optional[str] = None,
    workspace_dir: Optional[Path] = None,
    state_dir: Optional[Path] = None,
) -> Optional[Path]:
    """Persists `last_open_binary` for `conv_id` when the target file exists."""
    if not isinstance(binary_path, str) or not binary_path.strip():
        return None
    target = Path(binary_path.strip())
    if not target.is_file():
        return None
    resolved_target = target.resolve()
    dr_str: Optional[str] = None
    if workspace_dir is not None:
        try:
            from harness.re.scaffold import get_dirtyroom_root

            dr = get_dirtyroom_root(workspace_dir)
            if dr is not None:
                dr_str = str(dr)
        except Exception as exc:
            sys.stderr.write(f"[AGYIS REA AUTOPILOT] Warning: Could not resolve dirtyroom root: {exc}\n")
    state_path = _session_state_path(conv_id=conv_id, state_dir=state_dir)
    state_data = {
        "conversation_id": str(conv_id or "default"),
        "last_open_binary": str(resolved_target),
        "binary_name": resolved_target.name,
        "dirtyroom_root": dr_str,
        "updated_at": utc_now_iso(strip_microseconds=True),
    }
    try:
        atomic_write_json(state_path, state_data)
        return state_path
    except OSError as exc:
        sys.stderr.write(f"[AGYIS REA AUTOPILOT] Warning: Failed to save session state '{state_path}': {exc}\n")
        return None


def clear_rea_open_binary(
    conv_id: Optional[str] = None,
    state_dir: Optional[Path] = None,
) -> None:
    """Clears `last_open_binary` on `close_binary` while preserving session metadata."""
    state_path = _session_state_path(conv_id=conv_id, state_dir=state_dir)
    existing = load_rea_session_state(conv_id=conv_id, state_dir=state_dir)
    if not existing and not state_path.exists():
        return
    existing["conversation_id"] = str(conv_id or existing.get("conversation_id") or "default")
    existing["last_open_binary"] = None
    existing["binary_name"] = None
    existing["updated_at"] = utc_now_iso(strip_microseconds=True)
    try:
        atomic_write_json(state_path, existing)
    except OSError as exc:
        sys.stderr.write(f"[AGYIS REA AUTOPILOT] Warning: Failed to clear session state '{state_path}': {exc}\n")


def attempt_lock_recovery(workspace_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Safely cleans stale Ghidra lock files (never deletes if Ghidra is running)."""
    try:
        from harness.re.hygiene import clean_locks
        from harness.re.scaffold import get_dirtyroom_root

        dr = get_dirtyroom_root(workspace_dir) if workspace_dir is not None else None
        if dr is None:
            for env_k in ("AGYIS_DIRTYROOM", "REA_DIRTYROOM"):
                env_v = os.environ.get(env_k, "").strip()
                if env_v and Path(env_v).is_dir():
                    dr = Path(env_v).resolve()
                    break
        if dr is None:
            return {"count": 0, "bytes": 0, "files": [], "ghidra_running": False, "skipped_reason": "No dirtyroom root found."}
        return clean_locks(dr, dry_run=False, force=False)
    except Exception as exc:
        sys.stderr.write(f"[AGYIS REA AUTOPILOT] Warning: Lock recovery failed: {exc}\n")
        return {"count": 0, "bytes": 0, "files": [], "ghidra_running": False, "error": str(exc)}


def _query_function_match(
    db_paths: List[Path],
    va: int,
    binary_name: Optional[str],
) -> Tuple[Optional[int], Optional[str], bool]:
    """Queries dirtyroom.db `functions` for exact or containing entry. Returns (entry_va, name, is_exact)."""
    for db_path in db_paths:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = open_readonly_sqlite(db_path, timeout=0.3, row_factory=False)
            cur = conn.cursor()
            cols = {row[1] for row in cur.execute("PRAGMA table_info(functions)").fetchall()}
            if "address" not in cols or "name" not in cols:
                continue
            bin_id: Optional[int] = None
            if "binary_id" in cols and binary_name:
                try:
                    b_row = cur.execute("SELECT id FROM binaries WHERE name = ? LIMIT 1", (binary_name,)).fetchone()
                    if b_row is not None:
                        bin_id = int(b_row[0])
                except sqlite3.Error:
                    bin_id = None

            where_prefix = "binary_id = ? AND " if bin_id is not None else ""
            params_exact: Tuple[Any, ...] = (bin_id, va) if bin_id is not None else (va,)
            exact = cur.execute(
                f"SELECT address, name FROM functions WHERE {where_prefix}address = ? LIMIT 1",
                params_exact,
            ).fetchone()
            if exact is not None:
                return int(exact[0]), str(exact[1]), True

            if "size" in cols:
                params_range: Tuple[Any, ...] = (bin_id, va, va) if bin_id is not None else (va, va)
                hit = cur.execute(
                    f"SELECT address, name FROM functions WHERE {where_prefix}"
                    "COALESCE(size, 0) > 0 AND address < ? AND address + size > ? "
                    "ORDER BY address DESC LIMIT 1",
                    params_range,
                ).fetchone()
                if hit is not None:
                    return int(hit[0]), str(hit[1]), False
        except (sqlite3.Error, OSError):
            continue
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
    return None, None, False


def _resolve_candidate_va(
    addr_int: int,
    raw: str,
    image_base: int,
    sections: List[Dict[str, Any]],
    db_paths: List[Path],
    binary_name: Optional[str],
) -> Tuple[Optional[int], Optional[str], Optional[str]]:
    """Classifies addr_int as VA/RVA/FileOffset with strict ambiguity protection."""
    if image_base == 0 or addr_int >= image_base:
        return addr_int, "VA", None

    rva_sec = next(
        (s for s in sections if s["rva"] <= addr_int < s["rva"] + max(s["virtual_size"], s["raw_size"])),
        None,
    )
    fo_sec = next(
        (s for s in sections if s["raw_size"] > 0 and s["raw_offset"] <= addr_int < s["raw_offset"] + s["raw_size"]),
        None,
    )
    if rva_sec and not fo_sec:
        return image_base + addr_int, "RVA", None
    if fo_sec and not rva_sec:
        return image_base + fo_sec["rva"] + (addr_int - fo_sec["raw_offset"]), "FileOffset", None
    if not rva_sec and not fo_sec:
        return None, None, None

    assert rva_sec is not None and fo_sec is not None
    va_rva = image_base + addr_int
    va_fo = image_base + fo_sec["rva"] + (addr_int - fo_sec["raw_offset"])
    if va_rva == va_fo:
        return va_rva, "RVA", None

    rva_hit = _query_function_match(db_paths, va_rva, binary_name)[0] is not None
    fo_hit = _query_function_match(db_paths, va_fo, binary_name)[0] is not None
    if rva_hit and not fo_hit:
        return va_rva, "RVA", None
    if fo_hit and not rva_hit:
        return va_fo, "FileOffset", None
    note = (
        f"[AGYIS REA AUTOPILOT] Ambiguous address {raw} matches both RVA (-> 0x{va_rva:x}) "
        f"and FileOffset (-> 0x{va_fo:x}); left unchanged."
    )
    sys.stderr.write(note + "\n")
    return None, None, note


def resolve_procedure_va(
    proc_arg: Any,
    workspace_dir: Optional[Path] = None,
    session_state: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Translates hex FileOffset / RVA / interior-VA into a containing function entry VA."""
    if not isinstance(proc_arg, str):
        return None, None
    raw = proc_arg.strip()
    if not _HEX_ADDR_STR_RE.match(raw):
        return None, None
    addr_int = int(raw, 16)

    from harness.re.address import parse_binary_sections
    from harness.re.scaffold import discover_dirtyroom_dbs, get_dirtyroom_root, resolve_binary_path

    dr: Optional[Path] = None
    if workspace_dir is not None:
        dr = get_dirtyroom_root(workspace_dir)
    if dr is None and session_state:
        st_dr = session_state.get("dirtyroom_root")
        if isinstance(st_dr, str) and Path(st_dr).is_dir():
            dr = Path(st_dr).resolve()
    if dr is None:
        for env_k in ("AGYIS_DIRTYROOM", "REA_DIRTYROOM"):
            env_v = os.environ.get(env_k, "").strip()
            if env_v and Path(env_v).is_dir():
                dr = Path(env_v).resolve()
                break

    bin_path: Optional[Path] = None
    last_open = (session_state or {}).get("last_open_binary")
    if isinstance(last_open, str) and last_open.strip() and Path(last_open.strip()).is_file():
        bin_path = Path(last_open.strip())
    elif dr is not None:
        bin_path = resolve_binary_path(None, dirtyroom_root=dr)

    db_paths = discover_dirtyroom_dbs(dr) if dr is not None else []
    if bin_path is None and not db_paths:
        return None, None

    image_base, sections = 0, []
    if bin_path is not None:
        try:
            pe_info = parse_binary_sections(bin_path)
            image_base, sections = int(pe_info[0]), list(pe_info[1])
        except (OSError, ValueError):
            image_base, sections = 0, []

    binary_name = bin_path.name if bin_path is not None else None
    candidate_va, input_kind, ambig_note = _resolve_candidate_va(
        addr_int, raw, image_base, sections, db_paths, binary_name
    )
    if candidate_va is None or input_kind is None:
        return None, ambig_note

    entry_va, fn_name, is_exact = _query_function_match(db_paths, candidate_va, binary_name)
    if entry_va is not None:
        if is_exact:
            if input_kind != "VA":
                return f"0x{candidate_va:x}", f"translated {input_kind} {raw} -> VA 0x{candidate_va:x} ({fn_name})"
            return None, None
        delta = candidate_va - entry_va
        return (
            f"0x{entry_va:x}",
            f"resolved interior {input_kind} {raw} (+0x{delta:x}) -> containing entry 0x{entry_va:x} ({fn_name})",
        )

    if input_kind in ("FileOffset", "RVA") and any(
        s.get("is_code") and (image_base + s["rva"]) <= candidate_va < (image_base + s["rva"] + max(s["virtual_size"], s["raw_size"]))
        for s in sections
    ):
        return f"0x{candidate_va:x}", f"translated {input_kind} {raw} -> VA 0x{candidate_va:x}"
    return None, None


def _apply_rea_aliases(subtool: str, modified_args: Dict[str, Any], effective_props: set[str]) -> List[str]:
    reasons: List[str] = []
    if "ignore_case" in modified_args and "case_sensitive" in effective_props:
        raw_ic = modified_args.pop("ignore_case")
        if "case_sensitive" in modified_args:
            reasons.append("removed redundant alias 'ignore_case' in favor of 'case_sensitive'")
        elif isinstance(raw_ic, bool):
            modified_args["case_sensitive"] = not raw_ic
            reasons.append(f"inverted 'ignore_case' ({raw_ic}) -> 'case_sensitive' ({not raw_ic})")
        else:
            reasons.append("stripped unsupported REA key 'ignore_case'")

    aliases = _REA_ALIAS_TABLE.get(subtool)
    if not aliases:
        return reasons
    for old_k in list(modified_args.keys()):
        if old_k in effective_props:
            continue
        target_k = aliases.get(old_k)
        if not target_k or target_k == old_k:
            continue
        if target_k in modified_args:
            modified_args.pop(old_k, None)
            reasons.append(f"removed redundant alias '{old_k}' in favor of '{target_k}'")
        else:
            modified_args[target_k] = modified_args.pop(old_k)
            reasons.append(f"normalized REA argument '{old_k}' -> '{target_k}'")
    return reasons


def _check_same_session_cache_hit(
    subtool: str,
    modified_args: Dict[str, Any],
    *,
    workspace_dir: Optional[Path] = None,
    session_id: Optional[str] = None,
    session_state: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """Return a non-blocking Tier-1 cache-hit advisory if this session already cached the VA."""
    if subtool != "procedure_pseudo_code" or not session_id:
        return None
    raw_proc = modified_args.get("procedure")
    if raw_proc is None:
        return None
    try:
        from harness.re.address import parse_int_address
        from harness.re.scaffold import discover_dirtyroom_dbs, get_dirtyroom_root

        va_int = parse_int_address(raw_proc)
        if va_int is None:
            return None
        dr: Optional[Path] = get_dirtyroom_root(workspace_dir) if workspace_dir is not None else None
        if dr is None and session_state:
            st_dr = session_state.get("dirtyroom_root")
            if isinstance(st_dr, str) and Path(st_dr).is_dir():
                dr = Path(st_dr).resolve()
        if dr is None:
            return None
        dbs = discover_dirtyroom_dbs(dr)
        if not dbs:
            return None
        conn = open_readonly_sqlite(dbs[0], timeout=0.3, row_factory=False)
        try:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='working_set' LIMIT 1").fetchone():
                return None
            row = conn.execute(
                "SELECT cache_path FROM working_set "
                "WHERE session_id = ? AND va = ? AND tool = 'procedure_pseudo_code' "
                "ORDER BY updated_at DESC LIMIT 1",
                (str(session_id), int(va_int)),
            ).fetchone()
            if row and row[0] and Path(str(row[0])).is_file():
                return f"[AGYIS RE CACHE HIT] 0x{va_int:x} already cached in this session at {row[0]}"
        finally:
            conn.close()
    except (sqlite3.Error, OSError, ImportError, ValueError):
        return None
    return None


def apply_rea_autopilot(
    subtool: str,
    modified_args: Dict[str, Any],
    canonical_props: Optional[set[str]] = None,
    workspace_dir: Optional[Path] = None,
    session_id: Optional[str] = None,
    state_dir: Optional[Path] = None,
) -> List[str]:
    """Mutates `modified_args` in-place with REA aliases, unknown-key stripping, clamping, and VA resolution."""
    effective_props = (
        set(canonical_props) if canonical_props else set(_REA_FALLBACK_ALLOWED_PROPS.get(subtool, ()))
    )
    reasons = _apply_rea_aliases(subtool, modified_args, effective_props)

    if effective_props and (subtool in _REA_FALLBACK_ALLOWED_PROPS or bool(canonical_props)):
        required = _REA_REQUIRED_KEYS.get(subtool, frozenset())
        unknown_keys = [k for k in list(modified_args.keys()) if k not in effective_props]
        if unknown_keys:
            remaining = set(modified_args.keys()) - set(unknown_keys)
            # Fail-open guard: never strip keys if doing so drops the sole required key / leaves required args absent.
            if not (required and not (required & remaining)):
                for k in unknown_keys:
                    if k in required:
                        continue
                    modified_args.pop(k, None)
                    reasons.append(f"stripped unsupported REA key '{k}' for '{subtool}'")

    if subtool == "read_bytes" and "length" in modified_args:
        raw_len = modified_args["length"]
        if isinstance(raw_len, int) and not isinstance(raw_len, bool) and raw_len > MAX_READ_BYTES_LENGTH:
            modified_args["length"] = MAX_READ_BYTES_LENGTH
            reasons.append(
                f"clamped read_bytes length {raw_len} -> {MAX_READ_BYTES_LENGTH} (use agyis re read for bulk reads)"
            )

    if subtool in _VA_RESOLVE_TOOLS and "procedure" in modified_args:
        session_state = load_rea_session_state(conv_id=session_id, state_dir=state_dir)
        new_va, va_note = resolve_procedure_va(
            modified_args["procedure"],
            workspace_dir=workspace_dir,
            session_state=session_state,
        )
        if new_va is not None and new_va != modified_args["procedure"]:
            modified_args["procedure"] = new_va
            if va_note:
                reasons.append(va_note)
        cache_hint = _check_same_session_cache_hit(
            subtool,
            modified_args,
            workspace_dir=workspace_dir,
            session_id=session_id,
            session_state=session_state,
        )
        if cache_hint:
            sys.stderr.write(cache_hint + "\n")
            reasons.append(cache_hint)

    return reasons


def should_auto_approve_command(
    raw_cmd: str,
    workspace_dir: Optional[Path] = None,
    *,
    effective_cmd: Optional[str] = None,
) -> bool:
    """Returns True ONLY for strictly read-only, injection-free Agyis RE/verify commands."""
    if _is_env_truthy("AGYIS_DISABLE_AUTO_APPROVE") or _is_env_truthy("AGYIS_STRICT_PERMISSION_PASSTHROUGH"):
        return False
    if not isinstance(raw_cmd, str):
        return False
    stripped = raw_cmd.strip()
    if not stripped or len(stripped) > MAX_AUTO_APPROVE_CMD_LEN:
        return False
    if _SHELL_METACHAR_DISQUALIFY_RE.search(stripped):
        return False

    if effective_cmd is not None and effective_cmd.strip() != stripped:
        eff_tail = _SAFE_EXPORT_PATH_PREFIX_RE.sub("", effective_cmd.strip(), count=1)
        eff_tail = _SAFE_PAGER_PREFIX_RE.sub("", eff_tail, count=1)
        if eff_tail != stripped:
            return False

    if workspace_dir is not None:
        gate = read_pause_gate_status(
            workspace_dir,
            fail_closed=False,
            check_sentinel=True,
            check_parked_md=True,
            extra_dirs=(".agents/artifacts",),
        )
        if gate.active:
            return False

    try:
        tokens = shlex.split(stripped)
    except ValueError:
        return False
    if not tokens:
        return False

    for tok in tokens:
        flag_head = tok.split("=", 1)[0]
        if flag_head in _MUTATING_FLAGS or tok.startswith("$("):
            return False

    if tokens[0] in ("agyis", "./agyis", "psl", "./psl"):
        rest = tokens[1:]
    elif tokens[0] in ("python3", "python") and len(tokens) >= 3 and tokens[1] == "-m" and tokens[2] == "harness.cli":
        rest = tokens[3:]
    else:
        return False

    if not rest:
        return False
    if rest[0] == "re":
        if len(rest) < 2:
            return False
        sub = rest[1]
        if sub in _RE_READONLY_SUBCMDS:
            return True
        if sub == "cache" and len(rest) >= 3 and rest[2] == "status":
            return True
        if sub == "daemon" and len(rest) >= 3 and rest[2] == "status":
            return True
        if sub == "unknown" and len(rest) >= 3 and rest[2] == "list":
            return True
        return False

    if rest[0] == "verify":
        return all(
            tok.split("=", 1)[0] in _VERIFY_ALLOWED_FLAGS
            for tok in rest[1:]
            if tok.startswith("-")
        )

    return False


__all__ = [
    "MAX_AUTO_APPROVE_CMD_LEN",
    "MAX_READ_BYTES_LENGTH",
    "apply_rea_autopilot",
    "attempt_lock_recovery",
    "clear_rea_open_binary",
    "load_rea_session_state",
    "record_rea_open_binary",
    "resolve_procedure_va",
    "should_auto_approve_command",
]
