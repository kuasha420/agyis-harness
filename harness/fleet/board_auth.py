# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Loopback single-use bootstrap & HttpOnly session store (`harness/fleet/board_auth.py`).

Pure-stdlib leaf module with zero harness imports. Bounded OrderedDict stores for
external-browser bootstrap codes (60s TTL, max 32) and UI session cookies (12h TTL, max 32).
"""

from __future__ import annotations

from collections import OrderedDict
import hmac
import secrets
import threading
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import quote, urlencode

UI_SESSION_COOKIE_NAME = "agyis_board_sid"
BOOTSTRAP_TTL_SECONDS = 60.0
SESSION_TTL_SECONDS = 12 * 3600.0
MAX_AUTH_ENTRIES = 32
_ALLOWED_BOARD_TABS = frozenset({"overview", "board", "members", "hive", "graph", "raw"})


def parse_cookie(cookie_header: Optional[str], name: str = UI_SESSION_COOKIE_NAME) -> str:
    """Extract a named cookie value from an HTTP `Cookie` header."""
    for part in str(cookie_header or "").split(";"):
        k, sep, v = part.strip().partition("=")
        if sep and k == name:
            return v.strip()
    return ""


def _is_safe_rel_target(target: str) -> bool:
    return bool(target) and target.startswith("/") and not target.startswith("//") and not any(c in target for c in ("\\", "\r", "\n"))


def _clean_param(raw: Any, max_len: int) -> str:
    return "".join(ch for ch in str(raw or "") if 32 <= ord(ch) < 127).strip()[:max_len]


def sanitize_board_target(body: Mapping[str, Any]) -> str:
    """Build a strictly relative loopback board path (`/?...`) with allowlisted params."""
    params: Dict[str, str] = {}
    fid = _clean_param(body.get("fleet_id"), 128)
    if fid:
        params["fleet_id"] = fid
    tab = _clean_param(body.get("tab"), 24).lower()
    if tab in _ALLOWED_BOARD_TABS:
        params["tab"] = "graph" if tab == "hive" else tab
    ws = _clean_param(body.get("workspace"), 512)
    if ws:
        params["workspace"] = ws
    return f"/?{urlencode(params)}" if params else "/"


class BoardAuthStore:
    """Thread-safe bounded in-memory store for single-use bootstrap codes and UI sessions."""

    def __init__(self, *, max_entries: int = MAX_AUTH_ENTRIES) -> None:
        self._max_entries = max(1, int(max_entries))
        self._lock = threading.Lock()
        self._bootstrap_codes: OrderedDict[str, Tuple[float, str]] = OrderedDict()
        self._ui_sessions: OrderedDict[str, float] = OrderedDict()

    def _prune_locked(self, now: float) -> None:
        for k in [k for k, (exp, _) in self._bootstrap_codes.items() if exp <= now]:
            self._bootstrap_codes.pop(k, None)
        for k in [k for k, exp in self._ui_sessions.items() if exp <= now]:
            self._ui_sessions.pop(k, None)

    def mint_bootstrap_code(self, target: str) -> str:
        code, now = secrets.token_urlsafe(24), time.monotonic()
        with self._lock:
            self._prune_locked(now)
            while len(self._bootstrap_codes) >= self._max_entries:
                self._bootstrap_codes.popitem(last=False)
            self._bootstrap_codes[code] = (now + BOOTSTRAP_TTL_SECONDS, target if _is_safe_rel_target(target) else "/")
        return code

    def consume_bootstrap_code(self, code: str) -> Optional[str]:
        if not code:
            return None
        now, prov = time.monotonic(), code.encode("utf-8")
        with self._lock:
            self._prune_locked(now)
            matched_key = next((k for k in self._bootstrap_codes if hmac.compare_digest(prov, k.encode("utf-8"))), None)
            if matched_key is None:
                return None
            exp, target = self._bootstrap_codes.pop(matched_key)
            return target if exp > now else None

    def mint_ui_session(self) -> str:
        sid, now = secrets.token_urlsafe(32), time.monotonic()
        with self._lock:
            self._prune_locked(now)
            while len(self._ui_sessions) >= self._max_entries:
                self._ui_sessions.popitem(last=False)
            self._ui_sessions[sid] = now + SESSION_TTL_SECONDS
        return sid

    def verify_ui_session(self, sid: Optional[str]) -> bool:
        if not isinstance(sid, str) or not sid:
            return False
        now, prov = time.monotonic(), sid.encode("utf-8")
        with self._lock:
            self._prune_locked(now)
            return any(hmac.compare_digest(prov, k.encode("utf-8")) for k in self._ui_sessions)


def handle_auth_bootstrap_post(ctrl: Any, body: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """Mint a single-use external-browser bootstrap URL (or direct URL when tokenless)."""
    target = sanitize_board_target(body)
    if not ctrl.ui_token:
        return 200, {"ok": True, "url": f"{ctrl.url}{target}", "mode": "direct"}
    code = ctrl._auth.mint_bootstrap_code(target)
    return 200, {"ok": True, "url": f"{ctrl.url}/auth/bootstrap?code={quote(code, safe='')}", "mode": "bootstrap"}


def handle_auth_bootstrap_get(handler: Any, ctrl: Any, query: Dict[str, List[str]]) -> None:
    """Exchange a single-use bootstrap code for an HttpOnly loopback session cookie."""
    code = ((query.get("code") or [""])[0]).strip()
    target = ctrl._auth.consume_bootstrap_code(code)
    if not target or not _is_safe_rel_target(target):
        return handler._send_json(401, {"ok": False, "error": "Invalid or expired bootstrap code"})
    sid = ctrl._auth.mint_ui_session()
    handler.close_connection = True
    handler.send_response(302)
    for k, v in (
        ("Location", target),
        ("Set-Cookie", f"{UI_SESSION_COOKIE_NAME}={sid}; HttpOnly; SameSite=Lax; Path=/"),
        ("Cache-Control", "no-store"),
        ("X-Content-Type-Options", "nosniff"),
        ("Connection", "close"),
    ):
        handler.send_header(k, v)
    handler.end_headers()


__all__ = [
    "BOOTSTRAP_TTL_SECONDS",
    "BoardAuthStore",
    "MAX_AUTH_ENTRIES",
    "SESSION_TTL_SECONDS",
    "UI_SESSION_COOKIE_NAME",
    "handle_auth_bootstrap_get",
    "handle_auth_bootstrap_post",
    "parse_cookie",
    "sanitize_board_target",
]
