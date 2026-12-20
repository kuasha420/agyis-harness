# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
RE decompilation pipeline helpers (ADR-028, PSL-INV-009).
Routes decompile queries through Tier 1 disk cache -> active rea_mcp.sock daemon -> direct rea CLI.
"""

from __future__ import annotations

import argparse
from collections import OrderedDict
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from typing import Any, Callable, Dict, Optional

from harness.re.cache import (
    compute_cache_key,
    read_cache_entry,
    record_cache_hit,
    record_cache_miss,
    write_cache_entry,
)
from harness.re.daemon import get_socket_file, query_daemon_tool
from harness.re.env import build_rea_subprocess_env
from harness.re.guards import check_large_binary_preanalysis, has_preanalyzed_gpr
from harness.re.registry import resolve_nondot_ghidra_dir, try_register_dirtyroom
from harness.re.scaffold import get_dirtyroom_root, resolve_binary_path
from harness.utils import theme

_MAX_DAEMON_OPEN_CACHE = 16
_DAEMON_OPENED_BINARIES: OrderedDict[str, tuple[str, int]] = OrderedDict()


def reset_daemon_open_cache() -> None:
    """Clear the bounded in-process cache of binaries opened on active REA daemons."""
    _DAEMON_OPENED_BINARIES.clear()


def _is_lost_handle_error(resp: Optional[Dict[str, Any]]) -> bool:
    """Return True if an MCP error response indicates the daemon lost its open binary handle."""
    if not isinstance(resp, dict) or not resp.get("isError"):
        return False
    parts: list[str] = []
    content = resp.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
    for key in ("error", "message", "text"):
        val = resp.get(key)
        if isinstance(val, str):
            parts.append(val)
    blob = " ".join(parts).lower()
    return "no app is open" in blob or "no binary is open" in blob


def _extract_mcp_text(result: Optional[Dict[str, Any]]) -> Optional[str]:
    """Extract non-empty pseudocode text from an MCP tools/call result object."""
    if not isinstance(result, dict) or result.get("isError"):
        return None
    content = result.get("content")
    if isinstance(content, list):
        texts = [
            item.get("text", "")
            for item in content
            if isinstance(item, dict) and isinstance(item.get("text"), str)
        ]
        joined = "\n".join(t for t in texts if t).strip()
        if joined:
            return joined
    for key in ("pseudo_code", "pseudocode", "code", "text"):
        val = result.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return None


def decompile_via_daemon(
    target_path: str,
    procedure: str,
    root: Optional[Path] = None,
    timeout: float = 10.0,
) -> Optional[str]:
    """Query an active rea_mcp.sock bridge daemon for procedure pseudocode, else return None."""
    sock_path = get_socket_file(root)
    if sock_path.is_symlink() or not sock_path.exists():
        return None
    req_timeout = min(max(float(timeout), 1.0), 60.0)
    raw_t = os.environ.get("AGYIS_REA_DAEMON_TIMEOUT")
    try:
        open_timeout = min(max(float(raw_t), 1.0), 60.0) if raw_t else 30.0
    except (TypeError, ValueError):
        open_timeout = 30.0

    sock_key = str(sock_path.resolve())
    resolved_target = str(Path(target_path).resolve())
    try:
        mtime_ns = Path(resolved_target).stat().st_mtime_ns
    except OSError:
        mtime_ns = -1

    def _open_and_cache() -> bool:
        open_res = query_daemon_tool(
            "open_binary",
            {"path": resolved_target},
            root=root,
            timeout=open_timeout,
        )
        if open_res is None:
            _DAEMON_OPENED_BINARIES.pop(sock_key, None)
            return False
        if open_res.get("isError"):
            _DAEMON_OPENED_BINARIES.pop(sock_key, None)
            sys.stderr.write(theme.badge("WARN", f"Warning: REA daemon open_binary reported error for {target_path}; falling back to CLI.", stream=sys.stderr) + "\n")
            return False
        _DAEMON_OPENED_BINARIES[sock_key] = (resolved_target, mtime_ns)
        _DAEMON_OPENED_BINARIES.move_to_end(sock_key)
        while len(_DAEMON_OPENED_BINARIES) > _MAX_DAEMON_OPEN_CACHE:
            _DAEMON_OPENED_BINARIES.popitem(last=False)
        return True

    used_cached_open = _DAEMON_OPENED_BINARIES.get(sock_key) == (resolved_target, mtime_ns)
    if used_cached_open:
        _DAEMON_OPENED_BINARIES.move_to_end(sock_key)
    elif not _open_and_cache():
        return None

    proc_res = query_daemon_tool(
        "procedure_pseudo_code",
        {"procedure": str(procedure), "detail": "complete"},
        root=root,
        timeout=req_timeout,
    )
    if proc_res is None:
        _DAEMON_OPENED_BINARIES.pop(sock_key, None)
        return None
    if used_cached_open and _is_lost_handle_error(proc_res):
        _DAEMON_OPENED_BINARIES.pop(sock_key, None)
        if not _open_and_cache():
            return None
        proc_res = query_daemon_tool(
            "procedure_pseudo_code",
            {"procedure": str(procedure), "detail": "complete"},
            root=root,
            timeout=req_timeout,
        )
        if proc_res is None:
            _DAEMON_OPENED_BINARIES.pop(sock_key, None)
            return None
    if proc_res.get("isError"):
        sys.stderr.write(theme.badge("WARN", f"Warning: REA daemon procedure_pseudo_code reported error for {procedure}; falling back to CLI.", stream=sys.stderr) + "\n")
        return None
    text_out = _extract_mcp_text(proc_res)
    if not text_out:
        sys.stderr.write(theme.badge("WARN", f"Warning: REA daemon returned empty pseudocode for {procedure}; falling back to CLI.", stream=sys.stderr) + "\n")
    return text_out


def _resolve_proc_and_binary(
    proc: Any,
    binary: Optional[str],
    conn: Optional[sqlite3.Connection],
) -> tuple[Any, Optional[str], bool]:
    """Resolve interior numeric address & default binary from a single dirtyroom SQLite connection."""
    binary_in_db = False
    try:
        proc_val = int(proc.strip(), 0) if isinstance(proc, str) else int(proc)
        is_numeric = True
    except (ValueError, TypeError):
        proc_val = None
        is_numeric = False

    if conn:
        try:
            c = conn.cursor()
            if is_numeric and proc_val is not None:
                c.execute(
                    "SELECT name, address, size FROM functions WHERE address <= ? AND address + size > ? ORDER BY address DESC LIMIT 1",
                    (proc_val, proc_val),
                )
                fn_row = c.fetchone()
                if not fn_row:
                    c.execute(
                        "SELECT name, address, size FROM functions WHERE address = ? LIMIT 1",
                        (proc_val,),
                    )
                    fn_row = c.fetchone()
                if fn_row:
                    resolved_name = fn_row[0]
                    base_addr = int(fn_row[1])
                    delta = proc_val - base_addr
                    print(theme.badge("INFO", f"Auto-resolved interior address 0x{proc_val:x} to procedure {resolved_name} (+0x{delta:x})."))
                    proc = resolved_name

            if not binary:
                c.execute(
                    "SELECT name FROM binaries ORDER BY (CASE WHEN name NOT LIKE '%.dll' AND name NOT LIKE '%.so' AND name NOT LIKE '%.dylib' THEN 0 ELSE 1 END), id LIMIT 1"
                )
                row = c.fetchone()
                if row:
                    binary = row[0]

            check_target = Path(binary).name if binary else None
            if check_target:
                c.execute("SELECT 1 FROM binaries WHERE name = ? LIMIT 1", (check_target,))
                if c.fetchone():
                    binary_in_db = True
        except sqlite3.Error as exc:
            sys.stderr.write(theme.badge("WARN", f"Warning: Dirtyroom SQLite lookup failed: {exc}", stream=sys.stderr) + "\n")

    return proc, binary, binary_in_db


def _has_preanalyzed_gpr(
    bin_path: Path,
    binary_in_db: bool,
    get_root_fn: Callable[..., Optional[Path]],
) -> bool:
    """Return True if a Ghidra .gpr project exists covering bin_path (PSL-INV-009 §1)."""
    root = get_root_fn(bin_path.parent) or get_root_fn(Path(os.getcwd()))
    return has_preanalyzed_gpr(
        bin_path,
        dirtyroom_root=root,
        workspace_dir=Path(os.getcwd()),
        check_db=False,
        binary_in_db=binary_in_db,
    )


def execute_cmd_decompile(
    args: argparse.Namespace,
    conn: Optional[sqlite3.Connection] = None,
    root: Optional[Path] = None,
    get_root_fn: Callable[..., Optional[Path]] = get_dirtyroom_root,
    resolve_binary_fn: Callable[[str], Optional[Path]] = resolve_binary_path,
    register_fn: Callable[[Path], Any] = try_register_dirtyroom,
) -> int:
    """Execute decompilation via cache -> rea_mcp.sock daemon -> direct rea CLI."""
    proc, binary, binary_in_db = _resolve_proc_and_binary(
        args.procedure,
        getattr(args, "binary", None),
        conn,
    )
    if not binary:
        print(theme.badge("FAIL", "No binary specified and no binary registered in dirtyroom. Use --binary <name>.", stream=sys.stderr), file=sys.stderr)
        return 1

    bin_path = resolve_binary_fn(binary)
    if not bin_path and Path(binary).is_file():
        bin_path = Path(binary)
    if root is None and bin_path is not None:
        root = get_root_fn(bin_path.parent)

    if bin_path and bin_path.is_file():
        guard_msg = check_large_binary_preanalysis(
            bin_path,
            dirtyroom_root=root or get_root_fn(Path(os.getcwd())),
            workspace_dir=Path(os.getcwd()),
            check_db=False,
            binary_in_db=binary_in_db,
        )
        if guard_msg:
            print(theme.badge("FAIL", guard_msg.replace(bin_path.name, str(binary)), stream=sys.stderr), file=sys.stderr)
            return 1

    if root and root.is_dir():
        register_fn(root)

    target_target = str(bin_path) if bin_path else str(binary)
    env = build_rea_subprocess_env(
        dirtyroom_root=root,
        program_name=Path(target_target).name,
    )
    if root:
        nondot_dir = resolve_nondot_ghidra_dir(root)
        if nondot_dir and nondot_dir.is_dir():
            env["REA_GHIDRA_PROJECT_DIR"] = str(nondot_dir)
            gprs = sorted(nondot_dir.glob("*.gpr"))
            if gprs:
                env["REA_GHIDRA_PROJECT_NAME"] = gprs[0].stem
                env["REA_GHIDRA_PROJECT_PATH"] = str(gprs[0])

    no_cache = getattr(args, "no_cache", False)
    cache_key = compute_cache_key(bin_path, Path(target_target).name, str(proc))

    if root:
        if not no_cache:
            cached_text = read_cache_entry(root, "decompile", cache_key, ext=".c")
            if cached_text is not None:
                sys.stdout.write(cached_text)
                sys.stdout.flush()
                record_cache_hit(root, "decompile", key=cache_key)
                return 0
        record_cache_miss(root, "decompile", key=cache_key)

    timeout_s = getattr(args, "timeout", None) or 180.0
    daemon_output = decompile_via_daemon(
        target_target,
        str(proc),
        root=root,
        timeout=min(float(timeout_s), 60.0),
    )
    if daemon_output:
        text_out = daemon_output if daemon_output.endswith("\n") else daemon_output + "\n"
        sys.stdout.write(text_out)
        sys.stdout.flush()
        if root:
            try:
                write_cache_entry(root, "decompile", cache_key, text_out, ext=".c")
            except (OSError, ValueError):
                pass
        return 0

    rea_bin = shutil.which("rea")
    if not rea_bin:
        print(theme.badge("FAIL", "'rea' CLI not found in PATH.", stream=sys.stderr), file=sys.stderr)
        return 1

    cmd = [rea_bin, "decompile", target_target, "--procedure", str(proc)]
    if "REA_GHIDRA_STARTUP_TIMEOUT_MS" not in env:
        env["REA_GHIDRA_STARTUP_TIMEOUT_MS"] = str(int(timeout_s * 1000))

    try:
        res = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False, timeout=timeout_s)
        if isinstance(res.stdout, str):
            sys.stdout.write(res.stdout)
            sys.stdout.flush()
            if res.returncode == 0 and root:
                try:
                    write_cache_entry(root, "decompile", cache_key, res.stdout, ext=".c")
                except (OSError, ValueError):
                    pass
        if isinstance(res.stderr, str):
            sys.stderr.write(res.stderr)
            sys.stderr.flush()
        return res.returncode
    except subprocess.TimeoutExpired as e:
        actual_sla = getattr(e, "timeout", None) or timeout_s
        print(theme.badge("FAIL", f"PSL-INV-009 §2 Benchmark Violation: Decompilation exceeded {actual_sla:.0f}s SLA (potential cache bypass).", stream=sys.stderr), file=sys.stderr)
        return 1
    except (subprocess.SubprocessError, OSError) as e:
        print(theme.badge("FAIL", f"Error executing rea decompile: {e}", stream=sys.stderr), file=sys.stderr)
        return 1
