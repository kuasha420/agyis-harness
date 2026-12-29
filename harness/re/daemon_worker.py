# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Worker, Unix socket RPC forwarding, and lifecycle helpers for the persistent
REA MCP Bridge Daemon (`harness/re/daemon.py`).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import select
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from typing import Any, Dict, IO, Optional

from harness import __version__
from harness.utils import theme

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

from harness.re.env import build_rea_subprocess_env
from harness.re.scaffold import get_dirtyroom_root
from harness.runtime.tool_checks_rea import find_jdk21_path, find_rea_binary

_DAEMON_READ_TIMEOUT_S = 10.0


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    from harness.utils.state import utc_now_iso as _state_utc_now_iso

    return _state_utc_now_iso()


def reject_symlink(path: Path) -> None:
    """Raise OSError if the given state path is a symlink."""
    if path.is_symlink():
        raise OSError(f"Refusing symlinked daemon state path: {path}")


def atomic_write_text(target: Path, content: str) -> None:
    """Atomically write text to target, rejecting symlinked destinations."""
    from harness.utils.state import atomic_write_text as _state_atomic_write_text

    _state_atomic_write_text(target, content, reject_symlink=True)


def read_line_with_timeout(
    stream: IO[str],
    timeout_s: float = _DAEMON_READ_TIMEOUT_S,
) -> Optional[str]:
    """Reads a single line from stream with a fail-fast select timeout (PSL-RE-001 §2)."""
    try:
        fd = stream.fileno()
        ready, _, _ = select.select([fd], [], [], timeout_s)
        if not ready:
            return None
    except (OSError, ValueError):
        return None
    try:
        return stream.readline()
    except OSError:
        return None


def kill_process_group_safe(pgid: Any, sig: int) -> None:
    """Terminates a child process group safely without affecting the current process group."""
    if not isinstance(pgid, int) or pgid <= 0:
        return
    try:
        if hasattr(os, "getpgrp") and hasattr(os, "killpg"):
            if pgid == os.getpgrp():
                return
            os.killpg(pgid, sig)
        else:
            if pgid == os.getpid() or sig == 0:
                return
            os.kill(pgid, sig)
    except (OSError, ProcessLookupError, PermissionError):
        pass


def prepare_daemon_env(
    root: Optional[Path] = None,
    *,
    dirtyroom_root_fn: Any = None,
) -> Dict[str, str]:
    """Prepares the environment dictionary for REA daemon execution (PSL-RE-001)."""
    dr_fn = dirtyroom_root_fn or get_dirtyroom_root
    dr = root or dr_fn()
    env = build_rea_subprocess_env(
        dirtyroom_root=dr,
        clear_program_name=True,
        include_mcp_schema_profiles=True,
        detect_ghidra_install=True,
    )
    jdk_path = find_jdk21_path()
    if jdk_path:
        env["JAVA_HOME"] = str(jdk_path)
    return env


def setup_unix_socket(sock_path: Path) -> socket.socket:
    """Bind Unix domain socket with restrictive 0o600 permissions."""
    reject_symlink(sock_path)
    sock_path.unlink(missing_ok=True)
    srv_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old_umask = os.umask(0o177)
    try:
        srv_sock.bind(str(sock_path))
    finally:
        os.umask(old_umask)
    os.chmod(sock_path, 0o600)
    srv_sock.listen(16)
    srv_sock.settimeout(0.5)
    return srv_sock


def perform_mcp_handshake(child: subprocess.Popen[str], log_f: IO[str]) -> None:
    """Perform MCP initialize + notifications/initialized handshake with fail-fast timeout."""
    init_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "agyis-daemon-bridge", "version": __version__},
        },
    }
    if not child.stdin or not child.stdout:
        raise OSError("REA child pipes were not initialized")
    child.stdin.write(json.dumps(init_payload) + "\n")
    child.stdin.flush()

    init_resp = read_line_with_timeout(child.stdout, _DAEMON_READ_TIMEOUT_S)
    if not init_resp:
        raise TimeoutError(
            f"REA MCP initialize handshake did not respond within {_DAEMON_READ_TIMEOUT_S}s"
        )
    log_f.write(f"[init] {init_resp}")
    log_f.flush()

    notif_payload = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    child.stdin.write(json.dumps(notif_payload) + "\n")
    child.stdin.flush()


def _forward_rpc_request(
    child: subprocess.Popen[str],
    child_lock: threading.Lock,
    raw: str,
    req_id: Any,
    eff_timeout: float,
) -> Optional[str]:
    """Send one JSON-RPC line to child stdin and wait for matching response line."""
    if not child.stdin or not child.stdout:
        return None
    with child_lock:
        child.stdin.write(raw.rstrip("\r\n") + "\n")
        child.stdin.flush()
        deadline = time.monotonic() + eff_timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            cand_line = read_line_with_timeout(child.stdout, remaining)
            if cand_line is None:
                return None
            stripped = cand_line.strip()
            if not stripped:
                continue
            if req_id is None:
                return cand_line
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict) and parsed.get("id") == req_id:
                return cand_line


def _invalidate_session_state(session_state: Optional[Dict[str, Any]]) -> None:
    if session_state is not None:
        session_state["open_path"] = None
        session_state["open_mtime_ns"] = None
        session_state["open_resp_result"] = None


def _is_lost_handle_result(result: Any) -> bool:
    if not isinstance(result, dict) or not result.get("isError"):
        return False
    parts = []
    content = result.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
    for key in ("error", "message", "text"):
        val = result.get(key)
        if isinstance(val, str):
            parts.append(val)
    blob = " ".join(parts).lower()
    return "no app is open" in blob or "no binary is open" in blob


def _serve_single_client(
    conn: socket.socket,
    child: subprocess.Popen[str],
    child_lock: threading.Lock,
    session_state: Optional[Dict[str, Any]] = None,
) -> None:
    """Handle a single client JSON-RPC request over the Unix socket."""
    try:
        raw_t = os.environ.get("AGYIS_REA_DAEMON_TIMEOUT")
        try:
            eff_timeout = min(max(float(raw_t), 1.0), 60.0) if raw_t else _DAEMON_READ_TIMEOUT_S
        except (TypeError, ValueError):
            eff_timeout = _DAEMON_READ_TIMEOUT_S
        conn.settimeout(eff_timeout)
        with conn, conn.makefile("r", encoding="utf-8", errors="replace") as conn_reader:
            raw = conn_reader.readline()
            if not raw or not child.stdin or not child.stdout:
                return
            req_id: Any = None
            req_obj: Any = None
            try:
                req_obj = json.loads(raw)
                if isinstance(req_obj, dict) and "id" in req_obj:
                    req_id = req_obj.get("id")
            except json.JSONDecodeError:
                pass

            tool_name: Optional[str] = None
            resolved_open_path: Optional[str] = None
            open_mtime_ns: Optional[int] = None
            if isinstance(req_obj, dict) and req_obj.get("method") == "tools/call":
                params = req_obj.get("params")
                if isinstance(params, dict):
                    raw_tool = params.get("name")
                    tool_name = str(raw_tool) if raw_tool is not None else None
                    tool_args = params.get("arguments")
                    if tool_name == "open_binary" and isinstance(tool_args, dict):
                        raw_path = tool_args.get("path")
                        if isinstance(raw_path, str) and raw_path.strip():
                            try:
                                rp = Path(raw_path).resolve()
                                resolved_open_path = str(rp)
                                open_mtime_ns = rp.stat().st_mtime_ns
                            except OSError:
                                resolved_open_path = None
                                open_mtime_ns = None
                    if (
                        session_state is not None
                        and tool_name == "open_binary"
                        and resolved_open_path is not None
                        and open_mtime_ns is not None
                        and session_state.get("open_path") == resolved_open_path
                        and session_state.get("open_mtime_ns") == open_mtime_ns
                        and session_state.get("open_resp_result") is not None
                    ):
                        reply_obj: Dict[str, Any] = {
                            "jsonrpc": "2.0",
                            "result": session_state["open_resp_result"],
                        }
                        if req_id is not None:
                            reply_obj["id"] = req_id
                        conn.sendall((json.dumps(reply_obj) + "\n").encode("utf-8"))
                        return

            resp_line = _forward_rpc_request(child, child_lock, raw, req_id, eff_timeout)
            if resp_line:
                if session_state is not None:
                    if tool_name == "close_binary":
                        _invalidate_session_state(session_state)
                    else:
                        try:
                            resp_obj = json.loads(resp_line)
                        except json.JSONDecodeError:
                            resp_obj = None
                        result_obj = resp_obj.get("result") if isinstance(resp_obj, dict) else None
                        if _is_lost_handle_result(result_obj):
                            _invalidate_session_state(session_state)
                        elif (
                            tool_name == "open_binary"
                            and resolved_open_path is not None
                            and open_mtime_ns is not None
                            and isinstance(result_obj, dict)
                            and not result_obj.get("isError")
                        ):
                            session_state["open_path"] = resolved_open_path
                            session_state["open_mtime_ns"] = open_mtime_ns
                            session_state["open_resp_result"] = result_obj
                conn.sendall(resp_line.encode("utf-8"))
            else:
                _invalidate_session_state(session_state)
                err_obj: Dict[str, Any] = {
                    "jsonrpc": "2.0",
                    "error": {"code": -32000, "message": f"REA bridge timed out after {eff_timeout:.0f}s"},
                }
                if req_id is not None:
                    err_obj["id"] = req_id
                conn.sendall((json.dumps(err_obj) + "\n").encode("utf-8"))
    except OSError:
        pass


def serve_socket_clients(
    srv_sock: socket.socket,
    child: subprocess.Popen[str],
    child_lock: threading.Lock,
    stop_event: threading.Event,
) -> None:
    """Accept and dispatch Unix socket client connections while child is alive."""
    session_state: Dict[str, Any] = {
        "open_path": None,
        "open_mtime_ns": None,
        "open_resp_result": None,
    }
    while not stop_event.is_set() and child and child.poll() is None:
        try:
            conn, _ = srv_sock.accept()
        except socket.timeout:
            continue
        except OSError:
            break
        _serve_single_client(conn, child, child_lock, session_state=session_state)


def cleanup_worker_resources(
    child: Optional[subprocess.Popen[str]],
    srv_sock: Optional[socket.socket],
    sock_path: Path,
    pid_p: Path,
    stop_event: threading.Event,
) -> None:
    """Terminate child process group, close socket, and unlink socket/PID files."""
    stop_event.set()
    if child and child.poll() is None:
        kill_process_group_safe(child.pid, signal.SIGTERM)
    if srv_sock is not None:
        try:
            srv_sock.close()
        except OSError:
            pass
    for p in (sock_path, pid_p):
        try:
            if not p.is_symlink():
                p.unlink(missing_ok=True)
        except OSError:
            pass


def _acquire_daemon_lock(
    daemon_dir: Path,
    pid_p: Path,
    log_p: Path,
    sock_path: Path,
    status_p: Path,
) -> Optional[IO[str]]:
    """Validate non-symlinked state paths and acquire exclusive flock on rea_daemon.lock."""
    lock_path = daemon_dir / "rea_daemon.lock"
    try:
        for state_p in (pid_p, log_p, sock_path, status_p, lock_path):
            reject_symlink(state_p)
    except OSError as exc:
        sys.stderr.write(theme.badge("FAIL", str(exc), stream=sys.stderr) + "\n")
        return None

    lock_f = open(lock_path, "a+", encoding="utf-8")
    if fcntl is not None:
        try:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock_f.close()
            sys.stderr.write(
                theme.badge("FAIL", "Another REA bridge daemon instance holds rea_daemon.lock.", stream=sys.stderr) + "\n"
            )
            return None
    return lock_f


def _release_daemon_lock(lock_f: IO[str]) -> None:
    """Release and close the daemon lock file."""
    if fcntl is not None:
        try:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
    lock_f.close()


def run_worker(root: Optional[Path] = None, *, daemon_mod: Any = None) -> int:
    """Internal supervisor entrypoint holding open connection to rea mcp."""
    if daemon_mod is None:
        raise ValueError("daemon_mod must be provided to run_worker")

    daemon_dir = daemon_mod.get_daemon_dir(root)
    pid_p = daemon_mod.get_pid_file(root)
    log_p = daemon_mod.get_log_file(root)
    sock_path = daemon_mod.get_socket_file(root)
    status_p = daemon_mod.get_status_file(root)

    lock_f = _acquire_daemon_lock(daemon_dir, pid_p, log_p, sock_path, status_p)
    if lock_f is None:
        return 1

    rea_bin_fn = getattr(daemon_mod, "find_rea_binary", find_rea_binary)
    rea_bin = rea_bin_fn() or shutil.which("rea")
    if not rea_bin:
        _release_daemon_lock(lock_f)
        sys.stderr.write(theme.badge("FAIL", "'rea' binary not found in PATH.", stream=sys.stderr) + "\n")
        return 1

    dr_fn = getattr(daemon_mod, "get_dirtyroom_root", get_dirtyroom_root)
    env = prepare_daemon_env(root, dirtyroom_root_fn=dr_fn)

    try:
        with open(log_p, "a", encoding="utf-8") as log_f:
            log_f.write(f"\n--- REA Bridge Daemon Started at {utc_now_iso()} (Supervisor PID: {os.getpid()}) ---\n")
            log_f.flush()

            child: Optional[subprocess.Popen[str]] = None
            srv_sock: Optional[socket.socket] = None
            child_lock = threading.Lock()
            stop_event = threading.Event()

            def _handle_term(signum: int, frame: Any) -> None:
                cleanup_worker_resources(child, srv_sock, sock_path, pid_p, stop_event)
                if child and child.poll() is None:
                    try:
                        child.terminate()
                    except OSError:
                        pass
                sys.exit(0)

            signal.signal(signal.SIGTERM, _handle_term)
            signal.signal(signal.SIGINT, _handle_term)

            try:
                child = subprocess.Popen(
                    [str(rea_bin), "mcp"],
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=log_f,
                    text=True,
                    bufsize=1,
                    start_new_session=True,
                )
                srv_sock = setup_unix_socket(sock_path)
                perform_mcp_handshake(child, log_f)

                status_data = {
                    "status": "running",
                    "supervisor_pid": os.getpid(),
                    "child_pid": child.pid,
                    "child_pgid": child.pid,
                    "started_at": utc_now_iso(),
                    "started_at_ts": time.time(),
                    "socket_file": str(sock_path),
                    "ghidra_project": env.get("REA_GHIDRA_PROJECT_NAME"),
                    "ghidra_project_dir": env.get("REA_GHIDRA_PROJECT_DIR"),
                    "direct_mount": env.get("REA_GHIDRA_DIRECT_MOUNT"),
                }
                daemon_mod._write_status_data(status_data, root)
                atomic_write_text(pid_p, f"{os.getpid()}\n")

                srv_thread = threading.Thread(
                    target=serve_socket_clients,
                    args=(srv_sock, child, child_lock, stop_event),
                    daemon=True,
                )
                srv_thread.start()

                while child.poll() is None and not stop_event.is_set():
                    time.sleep(0.5)

                log_f.write(f"--- REA Bridge Child Exited with code {child.returncode} at {utc_now_iso()} ---\n")
                log_f.flush()
                return child.returncode or 0

            except Exception as exc:
                log_f.write(theme.badge("FAIL", f"REA Daemon Exception: {exc}", stream=log_f) + "\n")
                log_f.flush()
                return 1
            finally:
                cleanup_worker_resources(child, srv_sock, sock_path, pid_p, stop_event)
    finally:
        _release_daemon_lock(lock_f)
