# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Remote stdin-driven sidecar crosstalk bridge executed via `python3 -s -c` over SSH."""

from __future__ import annotations

import http.client
import json
import math
import os
from pathlib import Path
import stat
import sys
from urllib.parse import urlencode

MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_BROKER_BYTES = 65536


def _emit(obj: dict[str, object], code: int) -> int:
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    return code


def _not_running(reason: str) -> int:
    return _emit(
        {"ok": False, "code": "SIDECAR_NOT_RUNNING", "error": f"No live fleet_board sidecar with operator_token found on target host ({reason})"},
        42,
    )


def _clamp_timeout(raw: object, default: float = 15.0) -> float:
    if raw is None or isinstance(raw, bool):
        return default
    try:
        val = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return default
    return max(0.5, min(300.0, val)) if math.isfinite(val) else default


def _is_pid_alive(pid: int) -> bool:
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0 or pid > 0xFFFFFFFF:
        return False
    if sys.platform == "win32":
        import ctypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        k32.GetExitCodeProcess.restype = ctypes.c_int
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_int
        h = k32.OpenProcess(0x1000, 0, pid)
        if not h:
            return ctypes.get_last_error() == 5
        try:
            code = ctypes.c_uint32(0)
            return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False


def _resolve_broker_path(explicit: str) -> Path:
    if explicit and explicit.strip():
        return Path(explicit.strip()).expanduser()
    env_broker = (os.environ.get("AGYIS_FLEET_BROKER_FILE") or "").strip()
    if env_broker:
        return Path(env_broker).expanduser()
    data_dir = (os.environ.get("AGYIS_DATA_DIR") or os.environ.get("AGYIS_HARNESS_STATE_DIR") or "").strip()
    base = Path(data_dir).expanduser() if data_dir else (Path.home() / ".local" / "share" / "agyis")
    return base / "fleet" / "broker.json"


def _load_broker(raw_explicit: str) -> tuple[int, str] | int:
    try:
        broker_path = _resolve_broker_path(raw_explicit)
        st_l = os.lstat(broker_path)
        if stat.S_ISLNK(st_l.st_mode) or not stat.S_ISREG(st_l.st_mode):
            return _not_running("broker.json must be a regular non-symlink file")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(broker_path, flags)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_BROKER_BYTES:
                return _not_running("broker.json is not a valid bounded regular file")
            with os.fdopen(fd, "rb") as f:
                fd = -1
                raw_bytes = f.read(MAX_BROKER_BYTES + 1)
        finally:
            if fd >= 0:
                os.close(fd)
        if len(raw_bytes) > MAX_BROKER_BYTES:
            return _not_running("broker.json exceeds 64 KiB limit")
        data = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, ValueError, RuntimeError):
        return _not_running("missing, symlinked, or unreadable broker.json")
    if not isinstance(data, dict):
        return _not_running("malformed broker.json")
    raw_port, raw_pid = data.get("port"), data.get("pid")
    if isinstance(raw_port, bool) or isinstance(raw_pid, bool):
        return _not_running("invalid port or pid")
    try:
        port, pid = int(raw_port or 0), int(raw_pid or 0)
    except (TypeError, ValueError, OverflowError):
        return _not_running("invalid port or pid")
    if str(data.get("host") or "").strip() != "127.0.0.1" or not (1 <= port <= 65535) or pid <= 0:
        return _not_running("invalid loopback broker host/port/pid")
    if not _is_pid_alive(pid):
        return _not_running("stale or invalid broker pid")
    raw_token = data.get("operator_token")
    if not isinstance(raw_token, str) or not raw_token or any(ord(ch) <= 32 or ord(ch) >= 127 for ch in raw_token):
        return _not_running("missing or invalid operator_token")
    return port, raw_token


SUPPORTED_ACTIONS = frozenset({"threads", "send", "swarms", "create"})


def _parse_bool_flag(raw: object) -> bool | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int):
        return raw != 0
    if isinstance(raw, str):
        norm = raw.strip().lower()
        if norm in {"1", "true", "yes"}:
            return True
        if norm in {"0", "false", "no", ""}:
            return False
    return bool(raw)


def _build_request(action: str, payload: dict[str, object], headers: dict[str, str]) -> tuple[str, str, bytes | None]:
    if action == "threads":
        q: dict[str, str] = {}
        if str(payload.get("query") or "").strip():
            q["query"] = str(payload["query"]).strip()
        if payload.get("limit") is not None and not isinstance(payload.get("limit"), bool):
            try:
                q["limit"] = str(max(1, min(100, int(payload["limit"]))))
            except (TypeError, ValueError, OverflowError):
                pass
        if str(payload.get("surface") or "").strip():
            q["surface"] = str(payload["surface"]).strip().lower()
        if payload.get("include_archived"):
            q["include_archived"] = "1"
        return "GET", (f"/api/crosstalk/threads?{urlencode(q)}" if q else "/api/crosstalk/threads"), None
    if action == "swarms":
        q = {}
        if str(payload.get("cid") or "").strip():
            q["cid"] = str(payload["cid"]).strip()
        if "active_only" in payload and payload.get("active_only") is not None:
            flag = _parse_bool_flag(payload.get("active_only"))
            if flag is not None:
                q["active_only"] = "1" if flag else "0"
        if payload.get("limit") is not None and not isinstance(payload.get("limit"), bool):
            try:
                q["limit"] = str(max(1, min(64, int(payload["limit"]))))
            except (TypeError, ValueError, OverflowError):
                pass
        return "GET", (f"/api/crosstalk/swarms?{urlencode(q)}" if q else "/api/crosstalk/swarms"), None
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers.update({"Content-Type": "application/json; charset=utf-8", "Content-Length": str(len(body))})
    path = "/api/crosstalk/create" if action == "create" else "/api/crosstalk/send"
    return "POST", path, body


def main() -> int:
    try:
        req = json.loads(sys.stdin.read() or "{}")
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return _emit({"ok": False, "code": "INVALID_REQUEST", "error": f"Invalid stdin JSON: {exc}"}, 1)
    if not isinstance(req, dict):
        return _emit({"ok": False, "code": "INVALID_REQUEST", "error": "Stdin payload must be a JSON object"}, 1)
    action = str(req.get("action") or "").strip().lower()
    if action not in SUPPORTED_ACTIONS:
        return _emit({"ok": False, "code": "INVALID_ACTION", "error": f"Unsupported action: {action!r}"}, 1)
    timeout = _clamp_timeout(req.get("timeout"), default=15.0)
    payload = req.get("payload") if isinstance(req.get("payload"), dict) else {}
    raw_broker = req.get("broker_file")
    broker_info = _load_broker(raw_broker if isinstance(raw_broker, str) else "")
    if isinstance(broker_info, int):
        return broker_info
    port, operator_token = broker_info
    headers = {"Authorization": f"Bearer {operator_token}", "Accept": "application/json"}
    method, path, body = _build_request(action, payload, headers)
    conn: http.client.HTTPConnection | None = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
    except ConnectionRefusedError:
        return _not_running("connection refused on loopback sidecar port")
    except ValueError:
        return _emit({"ok": False, "code": "SIDECAR_HTTP_ERROR", "error": "Sidecar HTTP request rejected"}, 1)
    except (OSError, OverflowError, http.client.HTTPException) as exc:
        return _emit({"ok": False, "code": "SIDECAR_HTTP_ERROR", "error": f"Sidecar HTTP error: {type(exc).__name__}"}, 1)
    finally:
        if conn is not None:
            conn.close()
    if len(raw) > MAX_RESPONSE_BYTES:
        return _emit({"ok": False, "code": "RESPONSE_TOO_LARGE", "http_status": resp.status, "error": "Response exceeded size limit"}, 1)
    raw_text = raw.decode("utf-8", errors="replace").strip()
    if not raw_text:
        return _emit({"ok": False, "code": "INVALID_RESPONSE", "http_status": resp.status, "error": f"Empty response body (HTTP {resp.status})"}, 1)
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        return _emit({"ok": False, "code": "INVALID_RESPONSE", "http_status": resp.status, "error": f"Non-JSON response (HTTP {resp.status})"}, 1)
    if not isinstance(parsed, dict):
        return _emit({"ok": False, "code": "INVALID_RESPONSE", "http_status": resp.status, "error": "Unexpected non-object JSON"}, 1)
    if resp.status >= 400:
        parsed["ok"] = False
        parsed["http_status"] = resp.status
        parsed.setdefault("error", f"HTTP {resp.status}")
        return _emit(parsed, 1)
    return _emit(parsed, 0 if (200 <= resp.status < 300 and parsed.get("ok") is True) else 1)


if __name__ == "__main__":
    raise SystemExit(main())
