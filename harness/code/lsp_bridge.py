# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Opportunistic Pure-Stdlib JSON-RPC Stdio LSP Diagnostic Probe (`agyis code lsp-diag`).

Checks `clangd`, `pyright-langserver`, `typescript-language-server`, `rust-analyzer`,
and `gopls` via `shutil.which` with a bounded timeout, degrading gracefully with a
structured `available: false` payload when no language server is installed.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import select
import shutil
import signal
import subprocess
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import unquote

from harness.code.parsers import detect_language

LSP_SERVERS_BY_LANG: Dict[str, Tuple[Tuple[str, Tuple[str, ...]], ...]] = {
    "c": (("clangd", ("--log=error",)),),
    "cpp": (("clangd", ("--log=error",)),),
    "python": (("pyright-langserver", ("--stdio",)),),
    "typescript": (("typescript-language-server", ("--stdio",)),),
    "javascript": (("typescript-language-server", ("--stdio",)),),
    "rust": (("rust-analyzer", ()),),
    "go": (("gopls", ()),),
}

_LSP_LANGUAGE_ID: Dict[str, str] = {
    "python": "python",
    "typescript": "typescript",
    "javascript": "javascript",
    "rust": "rust",
    "go": "go",
    "c": "c",
    "cpp": "cpp",
}

_SEVERITY_NAMES: Dict[int, str] = {
    1: "error",
    2: "warning",
    3: "info",
    4: "hint",
}


def find_lsp_server(
    lang: str,
    *,
    which_fn: Optional[Callable[[str], Optional[str]]] = None,
) -> Tuple[Optional[List[str]], List[str]]:
    """Locate an installed LSP command for `lang`, returning `(cmd_or_none, checked_names)`."""
    resolver = which_fn if which_fn is not None else shutil.which
    candidates = LSP_SERVERS_BY_LANG.get(lang, ())
    checked: List[str] = []
    for binary, extra_args in candidates:
        checked.append(binary)
        found = resolver(binary)
        if found:
            return [found, *extra_args], checked
    return None, checked


def _encode_lsp_message(payload: Dict[str, Any]) -> bytes:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    return header + body


def _send_lsp_message(proc: subprocess.Popen[bytes], payload: Dict[str, Any]) -> None:
    if proc.stdin is None:
        return
    proc.stdin.write(_encode_lsp_message(payload))
    proc.stdin.flush()


class _WinPipeReader:
    """Thread-backed non-blocking reader for subprocess stdout pipes on Windows."""

    _MAX_QUEUE_ITEMS = 2048

    def __init__(self, fd: int) -> None:
        self._fd = fd
        self._closed = threading.Event()
        self._q: queue.Queue[Optional[bytes]] = queue.Queue(maxsize=self._MAX_QUEUE_ITEMS)
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()

    def _enqueue(self, item: Optional[bytes]) -> None:
        """Apply bounded backpressure without dropping framed JSON-RPC bytes."""
        while not self._closed.is_set():
            try:
                self._q.put(item, timeout=0.1)
                return
            except queue.Full:
                continue

    def _pump(self) -> None:
        try:
            while not self._closed.is_set():
                chunk = os.read(self._fd, 4096)
                if not chunk:
                    self._enqueue(None)
                    break
                self._enqueue(chunk)
        except OSError:
            self._enqueue(None)

    def close(self) -> None:
        """Signal the pump thread to stop and drain buffered items to release backpressure."""
        self._closed.set()
        while True:
            try:
                self._q.get_nowait()
            except queue.Empty:
                break

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def join(self, timeout: float = 0.5) -> None:
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def read(self, deadline: float) -> Optional[bytes]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        try:
            return self._q.get(timeout=min(remaining, 0.1))
        except queue.Empty:
            return b""


def _poll_read_chunk(
    fd: int,
    buf: bytearray,
    deadline: float,
    min_size: int = 4096,
    win_reader: Optional[_WinPipeReader] = None,
) -> Optional[bool]:
    """Read available bytes into `buf`. Returns True if data appended, False on poll timeout, None on EOF/deadline."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return None
    if win_reader is not None:
        chunk = win_reader.read(deadline)
        if chunk is None:
            return None
        if not chunk:
            return False
        buf.extend(chunk)
        return True
    ready, _, _ = select.select([fd], [], [], min(remaining, 0.1))
    if not ready:
        return False
    chunk = os.read(fd, min_size)
    if not chunk:
        return None
    buf.extend(chunk)
    return True


def _read_exact_fd(
    fd: int,
    buf: bytearray,
    count: int,
    deadline: float,
    win_reader: Optional[_WinPipeReader] = None,
) -> Optional[bytes]:
    while len(buf) < count:
        state = _poll_read_chunk(fd, buf, deadline, min_size=max(4096, count - len(buf)), win_reader=win_reader)
        if state is None:
            return None
    out = bytes(buf[:count])
    del buf[:count]
    return out


def _read_lsp_message(
    fd: int,
    buf: bytearray,
    deadline: float,
    win_reader: Optional[_WinPipeReader] = None,
) -> Optional[Dict[str, Any]]:
    """Read one JSON-RPC LSP framed message from `fd` before `deadline`."""
    sep = b"\r\n\r\n"
    while sep not in buf:
        state = _poll_read_chunk(fd, buf, deadline, min_size=4096, win_reader=win_reader)
        if state is None:
            return None

    sep_idx = buf.index(sep)
    header_bytes = bytes(buf[:sep_idx])
    del buf[: sep_idx + 4]

    content_len: Optional[int] = None
    for raw_line in header_bytes.decode("ascii", errors="replace").splitlines():
        if ":" not in raw_line:
            continue
        key, val = raw_line.split(":", 1)
        if key.strip().lower() == "content-length":
            try:
                content_len = int(val.strip())
            except ValueError:
                return None
    if content_len is None or content_len < 0 or content_len > 8 * 1024 * 1024:
        return None

    body = _read_exact_fd(fd, buf, content_len, deadline, win_reader=win_reader)
    if body is None:
        return None
    try:
        parsed = json.loads(body.decode("utf-8", errors="replace"))
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _normalize_diagnostics(rel_path: str, raw_diags: Sequence[Any], limit: int) -> Tuple[List[Dict[str, Any]], int]:
    items: List[Dict[str, Any]] = []
    for diag in raw_diags:
        if not isinstance(diag, dict):
            continue
        rng = diag.get("range") if isinstance(diag.get("range"), dict) else {}
        start = rng.get("start") if isinstance(rng.get("start"), dict) else {}
        end = rng.get("end") if isinstance(rng.get("end"), dict) else {}
        sev_num = diag.get("severity")
        severity = _SEVERITY_NAMES.get(int(sev_num), "info") if isinstance(sev_num, int) else "info"
        items.append({
            "file_path": rel_path,
            "line": int(start.get("line", 0)) + 1,
            "col": int(start.get("character", 0)) + 1,
            "end_line": int(end.get("line", start.get("line", 0))) + 1,
            "end_col": int(end.get("character", start.get("character", 0))) + 1,
            "severity": severity,
            "code": str(diag.get("code")) if diag.get("code") is not None else "",
            "source": str(diag.get("source") or ""),
            "message": " ".join(str(diag.get("message") or "").split()),
        })
    total = len(items)
    return items[:limit], total


def _terminate_proc(
    proc: subprocess.Popen[bytes],
    win_reader: Optional[_WinPipeReader] = None,
) -> None:
    if win_reader is not None:
        win_reader.close()
    try:
        if proc.stdin is not None and not proc.stdin.closed:
            proc.stdin.close()
    except OSError:
        pass
    if proc.poll() is None:
        can_killpg = os.name == "posix" and isinstance(getattr(proc, "pid", None), int) and proc.pid > 0
        try:
            if can_killpg:
                os.killpg(proc.pid, signal.SIGTERM)
            else:
                proc.terminate()
            proc.wait(timeout=0.5)
        except (OSError, subprocess.SubprocessError):
            try:
                if can_killpg:
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
                proc.wait(timeout=0.5)
            except (OSError, subprocess.SubprocessError):
                pass
    if win_reader is not None:
        win_reader.join(timeout=0.5)
    if win_reader is None or not win_reader.is_alive():
        try:
            if proc.stdout is not None and not proc.stdout.closed:
                proc.stdout.close()
        except OSError:
            pass


def probe_lsp_diagnostics(
    repo_root: Path,
    file_path: str | Path,
    *,
    timeout: float = 5.0,
    limit: int = 100,
    which_fn: Optional[Callable[[str], Optional[str]]] = None,
    server_cmd_override: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Opportunistically probe an installed stdio LSP server for diagnostics on `file_path`.

    Degrades gracefully with `available: False` if no matching server is installed.
    """
    root = Path(repo_root).resolve()
    raw = Path(file_path)
    target = raw.resolve() if raw.is_absolute() else (root / raw).resolve()
    try:
        rel = target.relative_to(root).as_posix()
    except ValueError:
        rel = target.as_posix()

    if not target.is_file():
        raise FileNotFoundError(f"File not found: {rel}")

    lang = detect_language(target) or "unknown"
    if server_cmd_override is not None:
        cmd: Optional[List[str]] = list(server_cmd_override)
        checked = [cmd[0]] if cmd else []
    else:
        cmd, checked = find_lsp_server(lang, which_fn=which_fn)

    if not cmd:
        checked_str = ", ".join(checked) if checked else "none configured"
        return {
            "v": 1,
            "available": False,
            "file_path": rel,
            "lang": lang,
            "server": None,
            "message": f"No LSP server installed for {lang} (checked: {checked_str}).",
            "items": [],
            "truncated": False,
            "total": 0,
        }

    server_name = Path(cmd[0]).name
    bounded_timeout = max(0.2, min(float(timeout), 30.0))
    deadline = time.monotonic() + bounded_timeout
    file_uri = target.as_uri()
    root_uri = root.as_uri()
    content = target.read_text(encoding="utf-8", errors="replace")

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(root),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=(os.name == "posix"),
        )
    except OSError as exc:
        return {
            "v": 1,
            "available": False,
            "file_path": rel,
            "lang": lang,
            "server": server_name,
            "message": f"Failed to start LSP server '{server_name}': {exc}",
            "items": [],
            "truncated": False,
            "total": 0,
        }

    raw_diags: List[Any] = []
    got_diagnostics = False
    timed_out = False
    buf = bytearray()
    win_reader: Optional[_WinPipeReader] = None
    try:
        if proc.stdout is None:
            raise OSError("LSP subprocess stdout pipe unavailable")
        out_fd = proc.stdout.fileno()
        win_reader = _WinPipeReader(out_fd) if os.name == "nt" else None

        _send_lsp_message(proc, {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "processId": os.getpid(),
                "rootUri": root_uri,
                "capabilities": {"textDocument": {"publishDiagnostics": {}}},
            },
        })

        initialized = False
        while time.monotonic() < deadline:
            msg = _read_lsp_message(out_fd, buf, deadline, win_reader=win_reader)
            if msg is None:
                timed_out = True
                break
            if msg.get("id") == 1:
                initialized = True
                break
            if "id" in msg and "method" in msg:
                _send_lsp_message(proc, {"jsonrpc": "2.0", "id": msg["id"], "result": None})

        if initialized:
            _send_lsp_message(proc, {"jsonrpc": "2.0", "method": "initialized", "params": {}})
            _send_lsp_message(proc, {
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {
                    "textDocument": {
                        "uri": file_uri,
                        "languageId": _LSP_LANGUAGE_ID.get(lang, lang),
                        "version": 1,
                        "text": content,
                    }
                },
            })

            while time.monotonic() < deadline:
                msg = _read_lsp_message(out_fd, buf, deadline, win_reader=win_reader)
                if msg is None:
                    timed_out = not got_diagnostics
                    break
                method = msg.get("method")
                if method == "textDocument/publishDiagnostics":
                    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
                    pub_uri = str(params.get("uri") or "")
                    if not pub_uri or pub_uri == file_uri or Path(unquote(pub_uri.replace("file://", ""))).name == target.name:
                        raw_diags = list(params.get("diagnostics") or [])
                        got_diagnostics = True
                        break
                elif "id" in msg and method:
                    _send_lsp_message(proc, {"jsonrpc": "2.0", "id": msg["id"], "result": None})

            try:
                _send_lsp_message(proc, {"jsonrpc": "2.0", "id": 2, "method": "shutdown", "params": None})
                _send_lsp_message(proc, {"jsonrpc": "2.0", "method": "exit", "params": None})
            except OSError:
                pass
    except OSError as exc:
        return {
            "v": 1,
            "available": False,
            "file_path": rel,
            "lang": lang,
            "server": server_name,
            "message": f"LSP communication error with '{server_name}': {exc}",
            "items": [],
            "truncated": False,
            "total": 0,
        }
    finally:
        _terminate_proc(proc, win_reader=win_reader)

    items, total = _normalize_diagnostics(rel, raw_diags, limit)
    return {
        "v": 1,
        "available": True,
        "file_path": rel,
        "lang": lang,
        "server": server_name,
        "timed_out": timed_out,
        "items": items,
        "truncated": total > len(items),
        "total": total,
    }


__all__ = [
    "LSP_SERVERS_BY_LANG",
    "find_lsp_server",
    "probe_lsp_diagnostics",
]
