# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Remote stdin-driven sidecar crosstalk bridge executed via `python3 -s -c` over SSH."""

from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlencode

MAX_RESPONSE_BYTES = 4 * 1024 * 1024


def _emit(obj: dict[str, object], code: int) -> int:
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    return code


def _not_running(reason: str) -> int:
    return _emit(
        {"ok": False, "code": "SIDECAR_NOT_RUNNING", "error": f"No live fleet_board sidecar with operator_token found on target host ({reason})"},
        42,
    )


def _resolve_broker_path(explicit: str) -> Path:
    if explicit and explicit.strip():
        return Path(explicit.strip()).expanduser().resolve()
    env_broker = (os.environ.get("AGYIS_FLEET_BROKER_FILE") or "").strip()
    if env_broker:
        return Path(env_broker).expanduser().resolve()
    data_dir = (os.environ.get("AGYIS_DATA_DIR") or os.environ.get("AGYIS_HARNESS_STATE_DIR") or "").strip()
    base = Path(data_dir).expanduser().resolve() if data_dir else (Path.home() / ".local" / "share" / "agyis").resolve()
    return base / "fleet" / "broker.json"


def _load_broker(broker_path: Path) -> tuple[int, str] | int:
    try:
        data = json.loads(broker_path.read_text(encoding="utf-8")) if broker_path.is_file() else None
    except (OSError, json.JSONDecodeError, ValueError):
        return _not_running(f"unreadable {broker_path}")
    if not isinstance(data, dict):
        return _not_running(f"missing or malformed {broker_path}")
    raw_port, raw_pid = data.get("port"), data.get("pid")
    if isinstance(raw_port, bool) or isinstance(raw_pid, bool):
        return _not_running("invalid port or pid")
    try:
        port, pid = int(raw_port or 0), int(raw_pid or 0)
    except (TypeError, ValueError):
        return _not_running("invalid port or pid")
    if str(data.get("host") or "").strip() != "127.0.0.1" or not (1 <= port <= 65535) or pid <= 0:
        return _not_running("invalid loopback broker host/port/pid")
    try:
        os.kill(pid, 0)
    except PermissionError:
        pass
    except OSError:
        return _not_running(f"dead pid {pid}")
    token = str(data.get("operator_token") or "").strip()
    return (port, token) if token else _not_running("missing operator_token")


def main() -> int:
    try:
        req = json.loads(sys.stdin.read() or "{}")
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return _emit({"ok": False, "code": "INVALID_REQUEST", "error": f"Invalid stdin JSON: {exc}"}, 1)
    if not isinstance(req, dict):
        return _emit({"ok": False, "code": "INVALID_REQUEST", "error": "Stdin payload must be a JSON object"}, 1)
    action = str(req.get("action") or "").strip().lower()
    if action not in {"threads", "send"}:
        return _emit({"ok": False, "code": "INVALID_ACTION", "error": f"Unsupported action: {action!r}"}, 1)
    try:
        timeout = max(0.5, float(req.get("timeout") or 15.0))
    except (TypeError, ValueError):
        timeout = 15.0
    payload = req.get("payload") if isinstance(req.get("payload"), dict) else {}
    broker_info = _load_broker(_resolve_broker_path(str(req.get("broker_file") or "")))
    if isinstance(broker_info, int):
        return broker_info
    port, operator_token = broker_info
    headers = {"Authorization": f"Bearer {operator_token}", "Accept": "application/json"}
    if action == "threads":
        q: dict[str, str] = {}
        if str(payload.get("query") or "").strip():
            q["query"] = str(payload["query"]).strip()
        if payload.get("limit") is not None and not isinstance(payload.get("limit"), bool):
            try:
                q["limit"] = str(max(1, min(100, int(payload["limit"]))))
            except (TypeError, ValueError):
                pass
        if str(payload.get("surface") or "").strip():
            q["surface"] = str(payload["surface"]).strip().lower()
        if payload.get("include_archived"):
            q["include_archived"] = "1"
        method, path, body = "GET", (f"/api/crosstalk/threads?{urlencode(q)}" if q else "/api/crosstalk/threads"), None
    else:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        headers.update({"Content-Type": "application/json; charset=utf-8", "Content-Length": str(len(body))})
        method, path = "POST", "/api/crosstalk/send"
    conn: http.client.HTTPConnection | None = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
    except ConnectionRefusedError:
        return _not_running("connection refused on loopback sidecar port")
    except (OSError, http.client.HTTPException) as exc:
        return _emit({"ok": False, "code": "SIDECAR_HTTP_ERROR", "error": f"Sidecar HTTP error: {exc}"}, 1)
    finally:
        if conn is not None:
            conn.close()
    if len(raw) > MAX_RESPONSE_BYTES:
        return _emit({"ok": False, "code": "RESPONSE_TOO_LARGE", "http_status": resp.status, "error": "Response exceeded size limit"}, 1)
    raw_text = raw.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(raw_text) if raw_text.strip() else {}
    except json.JSONDecodeError:
        return _emit({"ok": False, "code": "INVALID_RESPONSE", "http_status": resp.status, "error": f"Non-JSON response (HTTP {resp.status})"}, 1)
    if not isinstance(parsed, dict):
        return _emit({"ok": False, "code": "INVALID_RESPONSE", "http_status": resp.status, "error": "Unexpected non-object JSON"}, 1)
    if resp.status >= 400:
        parsed["ok"] = False
        parsed.setdefault("http_status", resp.status)
        parsed.setdefault("error", f"HTTP {resp.status}")
        return _emit(parsed, 1)
    sys.stdout.write(raw_text if raw_text.endswith("\n") else raw_text + "\n")
    return 0 if (200 <= resp.status < 300 and parsed.get("ok") is True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
