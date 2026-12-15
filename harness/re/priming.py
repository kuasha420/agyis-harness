# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Decompiler Query Cache Pre-Warming & Priming Engine (ADR-028, PSL-RE-001, Issue #113).
Pre-populates decompiler query cache on priority functions to guarantee sub-millisecond retrieval.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

from harness.re.cache import compute_cache_key, enforce_cache_limits, get_cache_dir
from harness.re.registry import resolve_nondot_ghidra_dir
from harness.re.scaffold import get_dirtyroom_db, get_dirtyroom_root, resolve_binary_path

_LARGE_BINARY_THRESHOLD_BYTES = 10 * 1024 * 1024
_DEFAULT_FAILFAST_TIMEOUT_S = 10.0


def get_priority_functions(
    conn: sqlite3.Connection,
    binary_id: Optional[int] = None,
    limit: int = 20,
) -> List[str]:
    """Retrieves top priority functions sorted by export status and function size."""
    if limit <= 0:
        return []
    cursor = conn.cursor()
    functions: List[str] = []
    if binary_id is not None:
        cursor.execute(
            """
            SELECT name FROM functions
            WHERE binary_id = ?
            ORDER BY is_exported DESC, (CASE WHEN size IS NULL THEN 0 ELSE size END) DESC, id ASC
            LIMIT ?
            """,
            (binary_id, limit),
        )
    else:
        cursor.execute(
            """
            SELECT name FROM functions
            ORDER BY is_exported DESC, (CASE WHEN size IS NULL THEN 0 ELSE size END) DESC, id ASC
            LIMIT ?
            """,
            (limit,),
        )
    for row in cursor.fetchall():
        if row[0]:
            functions.append(row[0])
    return functions


def _resolve_prime_targets(
    root: Path,
    binary_name: Optional[str],
    bin_path: Optional[Path],
    resolved_bin_name: str,
    symbols_file: Optional[Path],
    top: int,
) -> Tuple[List[str], Optional[Path], str, Optional[Dict[str, Any]]]:
    """Resolves target function list from dirtyroom DB and/or explicit symbols file."""
    targets: List[str] = []
    conn = get_dirtyroom_db(root)
    binary_id: Optional[int] = None

    if conn:
        try:
            cursor = conn.cursor()
            if binary_name:
                cursor.execute(
                    "SELECT id, name FROM binaries WHERE name = ? OR name = ? LIMIT 1",
                    (resolved_bin_name, Path(binary_name).name),
                )
                r = cursor.fetchone()
                if not r:
                    return [], bin_path, resolved_bin_name, {
                        "success": False,
                        "error": f"Binary '{resolved_bin_name}' not found in dirtyroom database. Run 'agyis re pre-analyze' first.",
                        "binary": resolved_bin_name,
                        "candidates": 0,
                    }
                binary_id, resolved_bin_name = r[0], r[1]
            elif not bin_path:
                cursor.execute(
                    "SELECT id, name FROM binaries ORDER BY (CASE WHEN name NOT LIKE '%.dll' AND name NOT LIKE '%.so' AND name NOT LIKE '%.dylib' THEN 0 ELSE 1 END), id LIMIT 1"
                )
                r = cursor.fetchone()
                if r:
                    binary_id, resolved_bin_name = r[0], r[1]
                    bin_path = resolve_binary_path(resolved_bin_name, dirtyroom_root=root)
            else:
                cursor.execute("SELECT id FROM binaries WHERE name = ? LIMIT 1", (resolved_bin_name,))
                r = cursor.fetchone()
                if r:
                    binary_id = r[0]

            if not symbols_file:
                targets = get_priority_functions(conn, binary_id=binary_id, limit=top)
        except sqlite3.Error as e:
            return [], bin_path, resolved_bin_name, {
                "success": False,
                "error": f"Database error resolving binary/functions: {e}",
            }
        finally:
            conn.close()

    if symbols_file:
        sym_p = Path(symbols_file).resolve()
        if not sym_p.is_file():
            return [], bin_path, resolved_bin_name, {"success": False, "error": f"Symbols file not found: {sym_p}"}
        for line in sym_p.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                targets.append(s)

    if targets:
        targets = list(dict.fromkeys(targets))

    if not targets:
        return [], bin_path, resolved_bin_name, {
            "success": False,
            "error": f"No priority functions found for binary '{resolved_bin_name}'. Run 'agyis re pre-analyze' first or specify --file.",
            "binary": resolved_bin_name,
            "candidates": 0,
        }
    return targets, bin_path, resolved_bin_name, None


def _check_large_binary_guard(
    root: Path,
    bin_path: Optional[Path],
    resolved_bin_name: str,
    candidate_count: int,
    dry_run: bool,
    nondot_ghidra: Optional[Path],
) -> Optional[Dict[str, Any]]:
    """Enforces PSL-RE-001 §1 guard against priming >10MB binaries without a .gpr cache."""
    raw_ghidra = root / "ghidra"
    gprs = (
        sorted(nondot_ghidra.glob("*.gpr"))
        if (nondot_ghidra and nondot_ghidra.is_dir())
        else (sorted(raw_ghidra.glob("*.gpr")) if raw_ghidra.is_dir() else [])
    )
    if dry_run or not bin_path or not bin_path.is_file():
        return None
    try:
        bin_size = bin_path.stat().st_size
    except OSError:
        bin_size = 0
    if bin_size > _LARGE_BINARY_THRESHOLD_BYTES and not gprs:
        size_mb = bin_size / (1024 * 1024)
        return {
            "success": False,
            "error": (
                f"PSL-RE-001 §1 Violation: Binary '{resolved_bin_name}' ({size_mb:.1f} MB) exceeds 10MB "
                "and has no pre-analyzed Ghidra project (.gpr). Run 'agyis re pre-analyze' before priming."
            ),
            "binary": resolved_bin_name,
            "candidates": candidate_count,
        }
    return None


def _build_rea_env(
    root: Path,
    nondot_ghidra: Optional[Path],
    resolved_bin_name: str,
) -> Dict[str, str]:
    """Builds subprocess environment configured for direct-mount Ghidra cache."""
    env = os.environ.copy()
    if nondot_ghidra and nondot_ghidra.is_dir():
        env["REA_GHIDRA_PROJECT_DIR"] = str(nondot_ghidra)
        nondot_gprs = sorted(nondot_ghidra.glob("*.gpr"))
        if nondot_gprs:
            env["REA_GHIDRA_PROJECT_NAME"] = nondot_gprs[0].stem
            env["REA_GHIDRA_PROJECT_PATH"] = str(nondot_gprs[0])
    env["AGYIS_DIRTYROOM"] = str(root)
    env["REA_GHIDRA_DIRECT_MOUNT"] = "1"
    env["REA_GHIDRA_PROGRAM_NAME"] = resolved_bin_name
    return env


def _prime_single_procedure(
    proc: str,
    bin_path: Optional[Path],
    resolved_bin_name: str,
    cache_dir: Path,
    root: Path,
    rea_bin: Optional[str],
    env: Dict[str, str],
    per_call_timeout: float,
    dry_run: bool,
) -> Tuple[str, Dict[str, Any]]:
    """Primes one procedure via cache hit, warm daemon, or fail-fast REA CLI."""
    cache_key = compute_cache_key(bin_path, resolved_bin_name, proc)
    cache_file = cache_dir / f"{cache_key}.c"

    if cache_file.is_file() and cache_file.stat().st_size > 0:
        return "cached", {"procedure": proc, "status": "cached", "key": cache_key}

    if dry_run:
        return "dry_run", {"procedure": proc, "status": "would_prime", "key": cache_key}

    target_arg = str(bin_path) if bin_path else resolved_bin_name
    from harness.re.daemon import get_socket_file
    from harness.re.decompile import decompile_via_daemon

    sock_p = get_socket_file(root)
    if not sock_p.is_symlink() and sock_p.exists():
        daemon_out = decompile_via_daemon(target_arg, str(proc), root=root, timeout=per_call_timeout)
        if daemon_out and daemon_out.strip():
            from harness.utils.state import atomic_write_text

            atomic_write_text(cache_file, daemon_out if daemon_out.endswith("\n") else daemon_out + "\n")
            return "primed", {"procedure": proc, "status": "primed", "key": cache_key}

    if not rea_bin:
        return "failed", {"procedure": proc, "status": "failed", "error": "rea CLI not found in PATH"}

    cmd = [rea_bin, "decompile", target_arg, "--procedure", str(proc)]
    try:
        proc_res = subprocess.run(
            cmd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
            timeout=per_call_timeout,
        )
        if proc_res.returncode == 0 and proc_res.stdout.strip():
            from harness.utils.state import atomic_write_text

            atomic_write_text(cache_file, proc_res.stdout)
            return "primed", {"procedure": proc, "status": "primed", "key": cache_key}
        err = proc_res.stderr.strip() or f"exit code {proc_res.returncode}"
        return "failed", {"procedure": proc, "status": "failed", "error": err}
    except subprocess.TimeoutExpired:
        return "failed", {"procedure": proc, "status": "timeout", "error": f"Exceeded {per_call_timeout}s SLA"}
    except (subprocess.SubprocessError, OSError) as e:
        return "failed", {"procedure": proc, "status": "failed", "error": str(e)}


def prime_cache(
    top: int = 20,
    symbols_file: Optional[Path] = None,
    binary_name: Optional[str] = None,
    timeout: float = _DEFAULT_FAILFAST_TIMEOUT_S,
    dry_run: bool = False,
    dirtyroom_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Pre-warms the decompiler query cache on priority functions (PSL-RE-001 compliant)."""
    if not symbols_file and top <= 0:
        return {"success": False, "error": "Parameter 'top' must be a positive integer.", "candidates": 0}
    if timeout <= 0:
        return {"success": False, "error": "Parameter 'timeout' must be a positive number.", "candidates": 0}

    root = dirtyroom_root or get_dirtyroom_root()
    if not root:
        return {"success": False, "error": "No active dirtyroom found. Run 'agyis re init' first."}

    bin_path = resolve_binary_path(binary_name, dirtyroom_root=root)
    resolved_bin_name = bin_path.name if bin_path else (Path(binary_name).name if binary_name else "target")

    targets, bin_path, resolved_bin_name, err_payload = _resolve_prime_targets(
        root, binary_name, bin_path, resolved_bin_name, symbols_file, top
    )
    if err_payload is not None:
        return err_payload

    nondot_ghidra = resolve_nondot_ghidra_dir(root)
    guard_err = _check_large_binary_guard(
        root, bin_path, resolved_bin_name, len(targets), dry_run, nondot_ghidra
    )
    if guard_err is not None:
        return guard_err

    cache_dir = get_cache_dir(root, "decompile")
    cache_dir.mkdir(parents=True, exist_ok=True)
    rea_bin = shutil.which("rea")
    env = _build_rea_env(root, nondot_ghidra, resolved_bin_name)
    per_call_timeout = min(float(timeout), _DEFAULT_FAILFAST_TIMEOUT_S)

    counts = {"cached": 0, "primed": 0, "failed": 0, "dry_run": 0}
    results: List[Dict[str, Any]] = []
    start_time = time.monotonic()

    for proc in targets:
        bucket, entry = _prime_single_procedure(
            proc, bin_path, resolved_bin_name, cache_dir, root, rea_bin, env, per_call_timeout, dry_run
        )
        counts[bucket] += 1
        results.append(entry)

    if counts["primed"] > 0:
        enforce_cache_limits(root)

    success = True
    error_msg: Optional[str] = None
    if not dry_run and counts["failed"] > 0:
        if not rea_bin:
            success = False
            error_msg = "rea CLI not found in PATH"
        elif counts["primed"] == 0 and counts["cached"] == 0:
            success = False
            error_msg = f"All {counts['failed']} decompilation target(s) failed."

    payload: Dict[str, Any] = {
        "success": success,
        "binary": resolved_bin_name,
        "dry_run": dry_run,
        "candidates": len(targets),
        "already_cached": counts["cached"],
        "primed": counts["primed"],
        "failed": counts["failed"],
        "elapsed_seconds": round(time.monotonic() - start_time, 2),
        "results": results,
    }
    if error_msg:
        payload["error"] = error_msg
    return payload


def cmd_prime(args: argparse.Namespace) -> int:
    """CLI dispatcher for 'agyis re prime'."""
    raw_top = getattr(args, "top", None)
    top_arg = 20 if raw_top is None else raw_top
    file_arg = getattr(args, "file", None)
    binary_arg = getattr(args, "binary", None)
    raw_timeout = getattr(args, "timeout", None)
    timeout_arg = _DEFAULT_FAILFAST_TIMEOUT_S if raw_timeout is None else raw_timeout
    dry_run = getattr(args, "dry_run", False)

    res = prime_cache(
        top=top_arg,
        symbols_file=Path(file_arg) if file_arg else None,
        binary_name=binary_arg,
        timeout=timeout_arg,
        dry_run=dry_run,
    )

    if getattr(args, "json", False):
        print(json.dumps(res, indent=2))
        return 0 if res.get("success") else 1

    if not res.get("success"):
        print(f"[!] Error: {res.get('error')}", file=sys.stderr)
        return 1

    mode_label = "[DRY-RUN] Cache Priming Preview:" if dry_run else "[+] Decompiler Cache Priming Complete:"
    print(mode_label)
    print(f"    - Target Binary:     {res['binary']}")
    print(f"    - Candidates Scanned: {res['candidates']}")
    print(f"    - Already Cached:    {res['already_cached']}")
    if not dry_run:
        print(f"    - Newly Primed:      {res['primed']}")
        print(f"    - Failed / Timeout:  {res['failed']}")
        print(f"    - Elapsed Time:      {res['elapsed_seconds']}s")
    else:
        would_prime = len([r for r in res.get("results", []) if r.get("status") == "would_prime"])
        print(f"    - Would Prime:       {would_prime}")

    return 0
