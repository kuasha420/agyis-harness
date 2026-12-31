# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Native pure-Python Fleet Board sidecar UI & SSH `-R` broker (`harness/fleet/board_server.py`)."""

from __future__ import annotations

import argparse, hashlib, hmac, importlib.resources, json, os, secrets, signal, sys, threading, time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union
from urllib.parse import parse_qs, unquote, urlparse

from harness.fleet.board_auth import BoardAuthStore, handle_auth_bootstrap_get as _route_handle_auth_bootstrap_get, handle_auth_bootstrap_post as _route_handle_auth_bootstrap_post, parse_cookie as _parse_cookie
from harness.fleet.board_client import LOOPBACK_HOST, MAX_CACHE, discover_active_broker, read_token_map, register_fleet_token, resolve_broker_file_path, resolve_fleet_data_dir, resolve_nodes_snapshot_path, resolve_token_file_path, unregister_fleet_token, write_secure_json
from harness.fleet.board_db import FleetBoardDB, MAX_LIMIT
from harness.fleet.board_server_routes import _enrich_fleet_snapshot, attach_subswarms_to_snapshot, collect_member_subswarms, handle_action as _route_handle_action, handle_crosstalk_create as _route_handle_crosstalk_create, handle_crosstalk_send as _route_handle_crosstalk_send, handle_crosstalk_swarms as _route_handle_crosstalk_swarms, handle_crosstalk_threads as _route_handle_crosstalk_threads, handle_member_logs as _route_handle_member_logs, handle_sse_events as _route_handle_sse_events
from harness.fleet.board_sse import BoardEventHub, DEFAULT_KEEPALIVE_SECONDS, DEFAULT_MAX_CLIENTS, DEFAULT_MAX_CLIENT_TTL_SECONDS
from harness.fleet.board_stream import execute_activity_get, execute_activity_post
from harness.fleet.board_wakeups import WakeupCoalescer, has_desktop_ls_env, should_wake_coordinator
from harness.fleet.monitor_watchdog import advance_read_cursor_from_messages
from harness.utils.context import get_active_brain_dir
from harness.utils.state import atomic_write_text, utc_now_iso

MAX_BODY_BYTES, MAX_FRAME_BYTES, NODES_REFRESH_TTL_S = 1 * 1024 * 1024, 8 * 1024 * 1024, 120.0
ALLOWED_ORIGIN_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
HTML_CSP = "frame-src 'none'; child-src 'none'"
STATIC_ROUTES: Dict[str, Tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"), "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"), "/bridge.js": ("bridge.js", "application/javascript; charset=utf-8"),
    "/preload.js": ("bridge.js", "application/javascript; charset=utf-8"), "/dom.js": ("dom.js", "application/javascript; charset=utf-8"),
    "/hive.js": ("hive.js", "application/javascript; charset=utf-8"), "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/graph.js": ("graph.js", "application/javascript; charset=utf-8"), "/raw.js": ("raw.js", "application/javascript; charset=utf-8"),
}
FRAME_MIME_TYPES: Dict[str, str] = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}

PostCallback = Callable[[str, Dict[str, Any]], None]
KillHandler = Callable[..., Optional[Dict[str, Any]]]
LandHandler = Callable[..., Dict[str, Any]]
RecoverHandler = Callable[..., Dict[str, Any]]
ThreadsHandler = Callable[..., Dict[str, Any]]
SteerHandler = Callable[..., Dict[str, Any]]
SwarmsHandler = Callable[..., Any]
CreateHandler = Callable[..., Dict[str, Any]]
RemoteSteerHandler = Callable[..., Dict[str, Any]]

_read_token_map = read_token_map
_write_secure_json = write_secure_json
_ASSET_CACHE_LOCK = threading.Lock()
_ASSET_CACHE: OrderedDict[str, Tuple[Optional[Tuple[int, int]], bytes]] = OrderedDict()


def _is_allowed_origin(origin: Optional[str]) -> bool:
    """Allow missing Origin (CLI/SSH worker), 'null' (webview), or loopback http/https Origin."""
    if origin is None or not origin.strip() or origin.strip().lower() == "null":
        return True
    try:
        parsed = urlparse(origin.strip())
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and parsed.username is None and parsed.password is None and (parsed.hostname or "").strip().lower() in ALLOWED_ORIGIN_HOSTS


def _extract_bearer_token(auth_header: Optional[str]) -> Optional[str]:
    if not isinstance(auth_header, str) or not auth_header.strip():
        return None
    parts = auth_header.strip().split(None, 1)
    tok = parts[1].strip() if len(parts) == 2 and parts[0].lower() == "bearer" else ""
    return tok if tok and " " not in tok else None


def _load_static_asset(filename: str) -> Optional[bytes]:
    try:
        res = importlib.resources.files("harness.fleet.assets.board").joinpath(filename)
    except (FileNotFoundError, ModuleNotFoundError, OSError):
        return None
    sig: Optional[Tuple[int, int]] = None
    stat_fn = getattr(res, "stat", None)
    if callable(stat_fn):
        try:
            st = stat_fn()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            with _ASSET_CACHE_LOCK:
                _ASSET_CACHE.pop(filename, None)
            return None
    with _ASSET_CACHE_LOCK:
        cached = _ASSET_CACHE.get(filename)
        if cached is not None and cached[0] == sig:
            _ASSET_CACHE.move_to_end(filename)
            return cached[1]
    try:
        raw = res.read_bytes()
    except (FileNotFoundError, ModuleNotFoundError, OSError):
        return None
    with _ASSET_CACHE_LOCK:
        _ASSET_CACHE[filename] = (sig, raw)
        while len(_ASSET_CACHE) > MAX_CACHE:
            _ASSET_CACHE.popitem(last=False)
    return raw


def _load_mtime_cached(
    lock: threading.Lock,
    cache: OrderedDict[Tuple[str, int, int, int], Any],
    path: Path,
    loader: Callable[[Path], Any],
) -> Tuple[Any, str]:
    try:
        st = path.stat()
    except OSError:
        return None, ""
    sig, ck = f"{st.st_ino}:{st.st_mtime_ns}:{st.st_size}", (str(path), st.st_ino, st.st_mtime_ns, st.st_size)
    with lock:
        if ck in cache:
            cache.move_to_end(ck)
            return cache[ck], sig
    try:
        val = loader(path)
    except (OSError, json.JSONDecodeError, ValueError):
        return None, ""
    with lock:
        cache[ck] = val
        while len(cache) > MAX_CACHE:
            cache.popitem(last=False)
    return val, sig


def _effective_fleet_tokens(
    lock: threading.Lock,
    file_cache: OrderedDict[Tuple[str, int, int, int], Any],
    token_file: Path,
    fleet_tokens: OrderedDict[str, str],
) -> Dict[str, str]:
    loaded, _ = _load_mtime_cached(lock, file_cache, token_file, _read_token_map)
    merged: Dict[str, str] = dict(loaded) if isinstance(loaded, dict) else {}
    with lock:
        merged.update(fleet_tokens)
    return merged


def _resolve_existing_fleet(board_db: FleetBoardDB, requested: Optional[str]) -> Optional[str]:
    eff_id = board_db.resolve_active_fleet_id(requested)
    return eff_id if (eff_id and board_db.get_fleet(eff_id) is not None) else None


def _trigger_coordinator_wakeup(srv: FleetBoardServer, fleet_id: str, msg: Mapping[str, Any]) -> Dict[str, Any]:
    if not should_wake_coordinator(msg):
        return {"ok": True, "woken": False, "reason": "not_wakeable", "fleet_id": fleet_id}
    if srv._wakeup is None:
        if has_desktop_ls_env():
            srv._wakeup = WakeupCoalescer(board_db=srv.board_db)
        else:
            return {"ok": True, "woken": False, "reason": "wakeup_unavailable", "fleet_id": fleet_id}
    fleet = srv.board_db.get_fleet(fleet_id)
    eff_cid = str(fleet.get("coordinator_cid") or "").strip() if fleet else ""
    wake_res = srv._wakeup.enqueue(fleet_id, msg, coordinator_cid=eff_cid, board_db=srv.board_db)
    return {"ok": True, "woken": bool(wake_res.get("flushed")), "queued": bool(wake_res.get("queued")), "suppressed": bool(wake_res.get("suppressed")), "fleet_id": fleet_id, "wakeup": wake_res}


def _broker_payload(srv: FleetBoardServer) -> Dict[str, Any]:
    return {"pid": os.getpid(), "host": srv.host, "port": srv.port, "started_at": srv._started_at, "mode": srv.mode, "operator_token": srv.operator_token}


def _touch_board_wake_sentinel(db_path: Optional[Union[str, Path]], fleet_id: str, seq: int) -> None:
    """Atomically write 0600 `board_wake.seq` sentinel (rejecting symlinks & :memory:) for <50ms wakeups."""
    if not isinstance(db_path, (str, Path)):
        return
    raw = str(db_path).strip()
    if not raw or raw == ":memory:" or raw.startswith("file::memory:"):
        return
    sentinel = Path(raw).parent / "board_wake.seq"
    try:
        if not sentinel.parent.is_dir() or sentinel.is_symlink():
            return
        atomic_write_text(sentinel, f"{fleet_id}:{int(seq)}\n", mode=0o600, fsync=False, reject_symlink=True)
    except OSError:
        pass


def _run_bg_nodes_refresh(srv: FleetBoardServer) -> None:
    """Background daemon target for single-flight `fleet_nodes.json` refresh + `nodes:refresh` SSE tick."""
    try:
        if srv._stopped:
            return
        if srv._nodes_refresh_fn is not None:
            srv._nodes_refresh_fn()
        else:
            from harness.fleet.status import collect_fleet_status

            snap_path = srv.nodes_file if (srv._nodes_file_explicit or srv.nodes_file != srv._initial_nodes_file) else None
            collect_fleet_status(write_snapshot=True, timeout=12.0, snapshot_path=snap_path)
        if not srv._stopped:
            fid = ""
            try:
                fid = srv.board_db.resolve_active_fleet_id(None) or ""
            except Exception:  # noqa: BLE001 — SSE refresh tick must remain best-effort
                fid = ""
            srv.publish_tick(fid, kind="nodes:refresh")
    except Exception as exc:  # noqa: BLE001 — background refresh must never crash daemon
        if os.environ.get("AGYIS_FLEET_SERVER_DEBUG") == "1":
            sys.stderr.write(f"[fleet-board] bg nodes refresh error: {exc}\n")
    finally:
        with srv._nodes_refresh_lock:
            srv._nodes_refresh_inflight = False


class _LoopbackHTTPServer(ThreadingHTTPServer):
    allow_reuse_address, daemon_threads, request_queue_size = True, True, 64

    def __init__(self, server_address: Tuple[str, int], board_server: FleetBoardServer) -> None:
        self.board_server = board_server
        super().__init__(server_address, _BoardRequestHandler)

    def server_bind(self) -> None:
        super(HTTPServer, self).server_bind()
        self.server_name, self.server_port = self.server_address[:2]


class _BoardRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _LoopbackHTTPServer

    def address_string(self) -> str:
        return str(self.client_address[0])

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        if os.environ.get("AGYIS_FLEET_SERVER_DEBUG") == "1":
            sys.stderr.write(f"[fleet-board] {format % args}\n")

    def _send_bytes(self, status: int, body: bytes, content_type: str, extra: Optional[Dict[str, str]] = None) -> None:
        self.close_connection = True
        self.send_response(status)
        for k, v in (("Content-Type", content_type), ("Content-Length", str(len(body))), ("Connection", "close"), ("X-Content-Type-Options", "nosniff"), *((extra or {}).items())):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        self._send_bytes(status, json.dumps(payload, separators=(",", ":")).encode("utf-8"), "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    def _read_json_body(self) -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[int, str]]]:
        try:
            length = int((self.headers.get("Content-Length") or "0").strip())
        except ValueError:
            return None, (400, "Invalid Content-Length")
        if length < 0 or length > MAX_BODY_BYTES:
            return None, (413, "Request body exceeds 1 MiB limit") if length > MAX_BODY_BYTES else (400, "Invalid Content-Length")
        if length == 0:
            return {}, None
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None, (400, "Invalid JSON payload")
        return (data, None) if isinstance(data, dict) else (None, (400, "JSON payload must be an object"))

    def _ui_token(self, query: Dict[str, List[str]]) -> str:
        return (self.headers.get("X-Sidecar-Token") or "").strip() or ((query.get("token") or [""])[0]).strip()

    def _session_id(self) -> str:
        return _parse_cookie(self.headers.get("Cookie"))

    def _has_any_auth(self, query: Dict[str, List[str]]) -> bool:
        return bool(self.headers.get("X-Sidecar-Token") or query.get("token") or self.headers.get("Authorization"))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        route, query, ctrl = parsed.path or "/", parse_qs(parsed.query, keep_blank_values=False), self.server.board_server
        if route in STATIC_ROUTES:
            asset_name, mime = STATIC_ROUTES[route]
            body = _load_static_asset(asset_name)
            if body is None:
                return self._send_json(404, {"ok": False, "error": f"Asset not found: {asset_name}"})
            return self._send_bytes(200, body, mime, {"Cache-Control": "no-store", **({"Content-Security-Policy": HTML_CSP} if asset_name == "index.html" else {})})
        if route == "/health":
            return self._send_json(200, ctrl.health_payload())
        if route == "/auth/bootstrap":
            return _route_handle_auth_bootstrap_get(self, ctrl, query)
        if route == "/api/events":
            return _route_handle_sse_events(self, ctrl, query)
        if route == "/api/fleet":
            ui_tok = self._ui_token(query)
            if ctrl.ui_token and ui_tok and not ctrl.verify_ui_token(ui_tok):
                return self._send_json(401, {"ok": False, "error": "Invalid sidecar UI token"})
            return self._send_json(200, ctrl.build_fleet_response(query, include_frame_token=ctrl.verify_ui_token(ui_tok)))
        if route == "/api/member/logs":
            return self._send_json(*_route_handle_member_logs(ctrl, query)) if ctrl.authorize_ui_only(self._ui_token(query), has_any_auth=self._has_any_auth(query), session_id=self._session_id()) else self._send_json(401, {"ok": False, "error": "Unauthorized member logs access"})
        if route == "/api/frame":
            if not ctrl.authorize_ui_only(self._ui_token(query), has_any_auth=self._has_any_auth(query), session_id=self._session_id()):
                return self._send_json(401, {"ok": False, "error": "Unauthorized frame access"})
            status, payload, mime = ctrl.read_frame_bytes((query.get("path") or [""])[0])
            return self._send_bytes(200, payload, mime, {"Cache-Control": "private, max-age=60"}) if status == 200 and isinstance(payload, bytes) else self._send_json(status, {"ok": False, "error": str(payload)})
        if route == "/api/board/read":
            req_fleet = (query.get("fleet_id") or [""])[0].strip()
            ok, matched = ctrl.verify_bearer_token(_extract_bearer_token(self.headers.get("Authorization")), fleet_id=req_fleet)
            if not ok and (ctrl.verify_ui_token(self._ui_token(query)) or ctrl._auth.verify_ui_session(self._session_id())):
                ok, matched = True, req_fleet
            return self._send_json(*ctrl.handle_board_read(query, fallback_fleet_id=matched)) if ok else self._send_json(401, {"ok": False, "error": "Unauthorized board read"})
        if route == "/api/board/activity":
            req_fleet = (query.get("fleet_id") or [""])[0].strip()
            ok, matched = ctrl.verify_bearer_token(_extract_bearer_token(self.headers.get("Authorization")), fleet_id=req_fleet)
            return self._send_json(*ctrl.handle_board_activity_get(query, fallback_fleet_id=matched)) if ok else self._send_json(401, {"ok": False, "error": "Unauthorized board activity read"})
        if route == "/api/crosstalk/threads":
            if not ctrl.verify_operator_token(_extract_bearer_token(self.headers.get("Authorization"))):
                return self._send_json(401, {"ok": False, "error": "Unauthorized crosstalk threads access"})
            return self._send_json(*_route_handle_crosstalk_threads(ctrl, query))
        if route == "/api/crosstalk/swarms":
            if not ctrl.verify_operator_token(_extract_bearer_token(self.headers.get("Authorization"))):
                return self._send_json(401, {"ok": False, "error": "Unauthorized crosstalk swarms access"})
            return self._send_json(*_route_handle_crosstalk_swarms(ctrl, query))
        self._send_json(404, {"ok": False, "error": f"Not found: {route}"})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        route, query, ctrl = parsed.path or "/", parse_qs(parsed.query, keep_blank_values=False), self.server.board_server
        if not _is_allowed_origin(self.headers.get("Origin")):
            return self._send_json(403, {"ok": False, "error": "Forbidden cross-origin request"})
        body, err = self._read_json_body()
        if err is not None or body is None:
            return self._send_json((err or (400, ""))[0], {"ok": False, "error": (err or (400, "Invalid request"))[1]})
        bearer, ui_tok, sid, req_fleet = _extract_bearer_token(self.headers.get("Authorization")), self._ui_token(query), self._session_id(), str(body.get("fleet_id") or "").strip()
        if route == "/api/auth/bootstrap":
            return self._send_json(*_route_handle_auth_bootstrap_post(ctrl, body)) if ctrl.authorize_ui_only(ui_tok, has_any_auth=self._has_any_auth(query), session_id=sid) else self._send_json(401, {"ok": False, "error": "Unauthorized bootstrap"})
        if route == "/api/board/post":
            ok, auth_kind, matched = ctrl.authorize_post(req_fleet, bearer=bearer, ui_tok=ui_tok, has_auth_header=bool(self.headers.get("Authorization")), has_ui_header=bool(self.headers.get("X-Sidecar-Token") or query.get("token")), session_id=sid)
            return self._send_json(*ctrl.handle_board_post(body, auth_kind=auth_kind, fallback_fleet_id=matched)) if ok else self._send_json(401, {"ok": False, "error": "Unauthorized board post"})
        if route == "/api/board/wake":
            ok, _auth_kind, matched = ctrl.authorize_post(req_fleet, bearer=bearer, ui_tok=ui_tok, has_auth_header=bool(self.headers.get("Authorization")), has_ui_header=bool(self.headers.get("X-Sidecar-Token") or query.get("token")), session_id=sid)
            return self._send_json(*ctrl.handle_board_wake(body, fallback_fleet_id=matched)) if ok else self._send_json(401, {"ok": False, "error": "Unauthorized board wake"})
        if route == "/api/board/activity":
            ok, matched = ctrl.verify_bearer_token(bearer, fleet_id=req_fleet)
            return self._send_json(*ctrl.handle_board_activity(body, fallback_fleet_id=matched)) if ok else self._send_json(401, {"ok": False, "error": "Unauthorized board activity update"})
        if route == "/api/crosstalk/send":
            if not ctrl.verify_operator_token(bearer):
                return self._send_json(401, {"ok": False, "error": "Unauthorized crosstalk send"})
            return self._send_json(*_route_handle_crosstalk_send(ctrl, body))
        if route == "/api/crosstalk/create":
            if not ctrl.verify_operator_token(bearer):
                return self._send_json(401, {"ok": False, "error": "Unauthorized crosstalk create"})
            return self._send_json(*_route_handle_crosstalk_create(ctrl, body))
        if route == "/api/action":
            return self._send_json(*_route_handle_action(ctrl, body)) if ctrl.authorize_ui_only(ui_tok, has_any_auth=self._has_any_auth(query), session_id=sid) else self._send_json(401, {"ok": False, "error": "Unauthorized action"})
        self._send_json(404, {"ok": False, "error": f"Not found: {route}"})


class FleetBoardServer:
    """Pure-stdlib loopback HTTP server for the native Fleet Board sidecar and SSH `-R` broker."""

    def __init__(
        self, *, host: str = LOOPBACK_HOST, port: int = 0, mode: str = "sidecar",
        board_db: Optional[FleetBoardDB] = None, db_path: Optional[Union[str, Path]] = None,
        brain_root: Optional[Union[str, Path]] = None, broker_file: Optional[Union[str, Path]] = None,
        token_file: Optional[Union[str, Path]] = None, nodes_file: Optional[Union[str, Path]] = None,
        ui_token: Optional[str] = None, fleet_token: Optional[str] = None,
        operator_token: Optional[str] = None,
        app_data_roots: Optional[Sequence[Union[str, Path]]] = None,
        on_post: Optional[PostCallback] = None, wakeup_coalescer: Optional[WakeupCoalescer] = None,
        driver: Optional[Any] = None,
        kill_handler: Optional[KillHandler] = None, land_handler: Optional[LandHandler] = None,
        recover_handler: Optional[RecoverHandler] = None,
        model_handler: Optional[Callable[..., Any]] = None, suspend_handler: Optional[Callable[..., Any]] = None, revive_handler: Optional[Callable[..., Any]] = None,
        threads_handler: Optional[ThreadsHandler] = None, steer_handler: Optional[SteerHandler] = None,
        swarms_handler: Optional[SwarmsHandler] = None, create_handler: Optional[CreateHandler] = None,
        remote_steer_handler: Optional[RemoteSteerHandler] = None,
        sse_keepalive_seconds: float = DEFAULT_KEEPALIVE_SECONDS,
        max_sse_clients: int = DEFAULT_MAX_CLIENTS,
        sse_max_lifetime_seconds: float = DEFAULT_MAX_CLIENT_TTL_SECONDS,
        sse_evict_oldest: bool = True,
        enable_bg_node_refresh: bool = False,
        nodes_refresh_ttl_s: float = NODES_REFRESH_TTL_S,
        nodes_refresh_fn: Optional[Callable[[], Any]] = None,
    ) -> None:
        if host != LOOPBACK_HOST or not (0 <= port <= 65535) or mode not in {"sidecar", "ephemeral"}:
            raise ValueError(f"Invalid FleetBoardServer bind config: host={host!r}, port={port!r}, mode={mode!r}")
        self.host, self.mode = LOOPBACK_HOST, mode
        self.board_db = board_db if board_db is not None else FleetBoardDB(db_path)
        self.brain_root = (Path(brain_root) if brain_root is not None else get_active_brain_dir()).expanduser().resolve()
        self.broker_file = resolve_broker_file_path(broker_file)
        self.token_file = resolve_token_file_path(token_file)
        self._nodes_file_explicit = bool(nodes_file is not None and str(nodes_file).strip())
        self.nodes_file = resolve_nodes_snapshot_path(nodes_file)
        self._initial_nodes_file = self.nodes_file
        self.ui_token = str(ui_token).strip() if ui_token is not None else (os.environ.get("ANTIGRAVITY_SIDECAR_UI_TOKEN") or "").strip()
        self._explicit_fleet_token = str(fleet_token).strip() if fleet_token is not None else None
        self.operator_token = (operator_token or "").strip() or secrets.token_urlsafe(32)
        self._app_data_roots = tuple(app_data_roots) if app_data_roots is not None else None
        self._wakeup: Optional[WakeupCoalescer] = wakeup_coalescer
        self._driver: Optional[Any] = driver
        self._on_post = on_post
        if self.mode == "sidecar" and self._on_post is None and (self._wakeup is not None or has_desktop_ls_env()):
            self._wakeup = self._wakeup or WakeupCoalescer(board_db=self.board_db)
            self._on_post = lambda fid, msg: _trigger_coordinator_wakeup(self, fid, msg)
        self._kill_handler, self._land_handler, self._recover_handler = kill_handler, land_handler, recover_handler
        self._model_handler, self._suspend_handler, self._revive_handler = model_handler, suspend_handler, revive_handler
        self._threads_handler, self._steer_handler = threads_handler, steer_handler
        self._swarms_handler, self._create_handler, self._remote_steer_handler = swarms_handler, create_handler, remote_steer_handler
        self._event_hub = BoardEventHub(max_clients=max_sse_clients, evict_oldest=bool(sse_evict_oldest))
        self._sse_keepalive = max(0.05, float(sse_keepalive_seconds))
        self.sse_max_lifetime_seconds = max(0.05, float(sse_max_lifetime_seconds))
        self._auth = BoardAuthStore()
        self._enable_bg_node_refresh = bool(enable_bg_node_refresh)
        self._nodes_refresh_ttl_s = max(0.0, float(nodes_refresh_ttl_s))
        self._nodes_refresh_fn = nodes_refresh_fn
        self._nodes_refresh_lock = threading.Lock()
        self._nodes_refresh_inflight = False
        self._nodes_refresh_thread: Optional[threading.Thread] = None
        self._last_nodes_refresh_mono = 0.0
        self._lock, self._stop_lock = threading.Lock(), threading.Lock()
        self._fleet_tokens: OrderedDict[str, str] = OrderedDict()
        self._file_cache: OrderedDict[Tuple[str, int, int, int], Any] = OrderedDict()
        self._started_at, self._thread, self._serving, self._stopped = "", None, False, False
        self._httpd = _LoopbackHTTPServer((self.host, int(port)), self)
        self.port = int(self._httpd.server_address[1])

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def health_payload(self) -> Dict[str, Any]:
        return {"ok": True, "host": self.host, "port": self.port, "board_url": self.url, "mode": self.mode, "pid": os.getpid(), "started_at": self._started_at}

    def publish_tick(self, fleet_id: str, *, head_seq: int = 0, kind: str = "tick") -> int:
        """Emit an SSE tick on `BoardEventHub` with current DB ETag when fleet exists."""
        etag = ""
        if fleet_id:
            try:
                etag = self.board_db.compute_etag(fleet_id)
            except Exception:  # noqa: BLE001 — SSE publish must never break mutations
                etag = ""
        return self._event_hub.publish(fleet_id, etag=etag, head_seq=head_seq, kind=kind)

    def _read_nodes_snapshot(self) -> Tuple[Dict[str, Any], str]:
        nodes_path = (
            self.nodes_file
            if (self._nodes_file_explicit or self.nodes_file != self._initial_nodes_file)
            else resolve_nodes_snapshot_path(None)
        )
        raw, sig = _load_mtime_cached(
            self._lock, self._file_cache, nodes_path, lambda p: json.loads(p.read_text(encoding="utf-8"))
        )
        return (raw if isinstance(raw, dict) else {}), sig

    def maybe_refresh_nodes_async(self, *, force: bool = False) -> bool:
        """Non-blocking single-flight background `fleet_nodes.json` refresher (sidecar mode only)."""
        if not self._enable_bg_node_refresh or self.mode != "sidecar" or self._stopped:
            return False
        if not force:
            nodes_path = (
                self.nodes_file
                if (self._nodes_file_explicit or self.nodes_file != self._initial_nodes_file)
                else resolve_nodes_snapshot_path(None)
            )
            try:
                st = nodes_path.stat()
                if (time.time() - st.st_mtime) < self._nodes_refresh_ttl_s:
                    return False
            except OSError:
                pass
        now_mono = time.monotonic()
        with self._nodes_refresh_lock:
            if self._nodes_refresh_inflight:
                return False
            if (
                not force
                and self._last_nodes_refresh_mono > 0.0
                and (now_mono - self._last_nodes_refresh_mono) < self._nodes_refresh_ttl_s
            ):
                return False
            self._nodes_refresh_inflight = True
            self._last_nodes_refresh_mono = now_mono
            t = threading.Thread(target=_run_bg_nodes_refresh, args=(self,), name="agyis-fleet-nodes-refresh", daemon=True)
            self._nodes_refresh_thread = t
        t.start()
        return True

    def register_token(self, fleet_id: str, token: Optional[str] = None, *, persist: bool = True) -> str:
        """Register a per-fleet Bearer token in bounded memory or 0600 token file."""
        fid = (fleet_id or "").strip()
        if not fid:
            raise ValueError("fleet_id must not be empty.")
        if persist:
            return register_fleet_token(fid, token, token_file=self.token_file)
        tok = (token or "").strip() or secrets.token_hex(32)
        with self._lock:
            self._fleet_tokens.pop(fid, None)
            self._fleet_tokens[fid] = tok
            while len(self._fleet_tokens) > MAX_CACHE:
                self._fleet_tokens.popitem(last=False)
        return tok

    def verify_ui_token(self, provided: str) -> bool:
        return bool(self.ui_token and provided and hmac.compare_digest(provided.encode("utf-8"), self.ui_token.encode("utf-8")))

    def verify_operator_token(self, provided: Optional[str]) -> bool:
        """Strict constant-time check against the dedicated host-local operator_token."""
        if not isinstance(provided, str) or not provided or not self.operator_token:
            return False
        return hmac.compare_digest(provided.encode("utf-8"), self.operator_token.encode("utf-8"))

    def verify_bearer_token(self, provided: Optional[str], *, fleet_id: str = "") -> Tuple[bool, str]:
        """Constant-time Bearer token check against per-fleet registry and AGYIS_FLEET_TOKEN."""
        if not provided:
            return False, ""
        prov_b, tokens, target = (
            provided.encode("utf-8"),
            _effective_fleet_tokens(self._lock, self._file_cache, self.token_file, self._fleet_tokens),
            fleet_id.strip(),
        )
        if target:
            exp = tokens.get(target)
            if exp and hmac.compare_digest(prov_b, exp.encode("utf-8")):
                return True, target
        else:
            for fid, exp in tokens.items():
                if fid != "*" and hmac.compare_digest(prov_b, exp.encode("utf-8")):
                    return True, fid
        global_tok = self._explicit_fleet_token if self._explicit_fleet_token is not None else (os.environ.get("AGYIS_FLEET_TOKEN") or "").strip()
        for cand in (tokens.get("*"), global_tok):
            if cand and hmac.compare_digest(prov_b, cand.encode("utf-8")):
                return True, target
        return False, ""

    def authorize_ui_only(self, ui_tok: str, *, has_any_auth: bool, session_id: str = "") -> bool:
        """Gate UI-only routes (/api/action, /api/frame): fail closed in ephemeral or bearer-active mode."""
        if self.ui_token:
            return self.verify_ui_token(ui_tok) or self._auth.verify_ui_session(session_id)
        global_tok = self._explicit_fleet_token if self._explicit_fleet_token is not None else (os.environ.get("AGYIS_FLEET_TOKEN") or "").strip()
        eff_tokens = _effective_fleet_tokens(self._lock, self._file_cache, self.token_file, self._fleet_tokens)
        return not (self.mode == "ephemeral" or has_any_auth or bool(global_tok) or bool(eff_tokens))

    def authorize_post(self, req_fleet: str, *, bearer: Optional[str], ui_tok: str, has_auth_header: bool, has_ui_header: bool, session_id: str = "") -> Tuple[bool, str, str]:
        if bearer is not None or has_auth_header:
            ok_b, matched = self.verify_bearer_token(bearer, fleet_id=req_fleet)
            return (True, "bearer", matched) if ok_b else (False, "", "")
        return (True, "ui", req_fleet) if self.authorize_ui_only(ui_tok, has_any_auth=has_ui_header, session_id=session_id) else (False, "", "")

    def build_fleet_response(self, query: Dict[str, List[str]], *, include_frame_token: bool) -> Dict[str, Any]:
        self.maybe_refresh_nodes_async()
        req_fleet, req_etag = (query.get("fleet_id") or [""])[0].strip() or None, (query.get("etag") or [""])[0].strip() or None
        raw_cid = ((query.get("conversation_id") or query.get("conversationId") or [""])[0]).strip() or None
        raw_ws = (query.get("workspace") or [""])[0].strip()
        ws_norm = (unquote(raw_ws.removeprefix("file://")).rstrip("/\\") or None) if raw_ws else None
        query_cid, query_ws, scope_fallback = raw_cid, (None if raw_cid else ws_norm), ""
        raw_since, raw_tail = (query.get("since") or [""])[0].strip(), (query.get("tail") or [str(MAX_LIMIT)])[0].strip()
        nodes_snap, nodes_sig = self._read_nodes_snapshot()
        nodes_list = list(nodes_snap.get("nodes") or []) if isinstance(nodes_snap.get("nodes"), list) else []
        quota_obj = nodes_snap.get("quota") if isinstance(nodes_snap.get("quota"), dict) else {"available": False, "decision": "unknown"}
        eff_id = self.board_db.resolve_active_fleet_id(req_fleet, coordinator_cid=query_cid, repo_root=query_ws)
        if raw_cid and not eff_id and ws_norm:
            fb_fleets = self.board_db.list_fleets(repo_root=ws_norm, limit=50)
            if fb_fleets:
                chosen = next((f for f in fb_fleets if req_fleet and str(f.get("fleet_id") or "") == req_fleet), None) or next((f for f in fb_fleets if str(f.get("status") or "").lower() == "active"), fb_fleets[0])
                eff_id, query_cid, query_ws, scope_fallback = str(chosen.get("fleet_id") or "") or None, None, ws_norm, "workspace"
        combined_etag, sub_map = "", {}
        fleet_row = self.board_db.get_fleet(eff_id) if eff_id else None
        if eff_id and fleet_row is not None:
            db_etag = self.board_db.compute_etag(eff_id)
            sub_map, sub_sig = collect_member_subswarms(self.board_db.list_members(eff_id), fleet_row, app_data_roots=self._app_data_roots)
            sig_parts = [p for p in (nodes_sig, sub_sig) if p]
            combined_etag = hashlib.sha256(f"{db_etag}:{':'.join(sig_parts)}".encode("utf-8")).hexdigest()[:32] if sig_parts else db_etag
            if req_etag is not None and req_etag == combined_etag:
                res_unch: Dict[str, Any] = {"unchanged": True, "delta": False, "etag": combined_etag, "board_url": self.url, "fleets": self.board_db.list_fleets(coordinator_cid=query_cid, repo_root=query_ws, limit=50), "fleet": fleet_row, "plan": None, "channels": [], "members": [], "messages": [], "screenshots": [], "harvests": [], "alerts": [], "sub_swarms": [], "nodes": nodes_list, "quota": quota_obj}
                if scope_fallback:
                    res_unch["scope_fallback"] = scope_fallback
                return res_unch
        snap = self.board_db.build_board_snapshot(eff_id, etag=None, since=int(raw_since) if raw_since.isdigit() else None, tail=int(raw_tail) if raw_tail.isdigit() else MAX_LIMIT, coordinator_cid=query_cid, repo_root=query_ws)
        snap["board_url"] = self.url
        if scope_fallback:
            snap["scope_fallback"] = scope_fallback
        if combined_etag:
            snap["etag"] = combined_etag
        _enrich_fleet_snapshot(snap, nodes_list, quota_obj, ui_token=self.ui_token, include_frame_token=include_frame_token, anchor_alias=str(nodes_snap.get("anchor") or "").strip())
        return attach_subswarms_to_snapshot(snap, sub_map, ui_token=self.ui_token, include_frame_token=include_frame_token)

    def read_frame_bytes(self, raw_path: str) -> Tuple[int, Union[bytes, str], str]:
        """Serve <=8 MiB allowlisted images inside brain_root (rejecting traversal & escaping symlinks)."""
        cleaned = (raw_path or "").strip()
        if not cleaned:
            return 400, "Missing path query parameter", ""
        if "\x00" in cleaned or not (cleaned.startswith("/") or (len(cleaned) >= 3 and cleaned[0].isalpha() and cleaned[1] == ":" and cleaned[2] in "\\/")):
            return 403, "Frame path must be an absolute path inside brain_root", ""
        try:
            resolved = Path(cleaned).resolve()
        except (OSError, RuntimeError):
            return 403, "Invalid frame path", ""
        mime = FRAME_MIME_TYPES.get(resolved.suffix.lower())
        allowed_roots = [self.brain_root]
        if self._app_data_roots:
            allowed_roots.extend((Path(r).expanduser() / "brain").resolve() for r in self._app_data_roots)
        if not any(resolved.is_relative_to(root) for root in allowed_roots) or not mime:
            return 403, "Frame path forbidden or unsupported extension", ""
        if not resolved.is_file():
            return 404, "Frame file not found", ""
        try:
            size = resolved.stat().st_size
            return (413, f"Frame exceeds {MAX_FRAME_BYTES} byte limit ({size} bytes)", "") if size > MAX_FRAME_BYTES else (200, resolved.read_bytes(), mime)
        except OSError as exc:
            return 500, f"Failed to read frame: {exc}", ""

    def handle_board_read(self, query: Dict[str, List[str]], *, fallback_fleet_id: str) -> Tuple[int, Dict[str, Any]]:
        req_fleet = (query.get("fleet_id") or [""])[0].strip() or fallback_fleet_id or None
        eff_id = _resolve_existing_fleet(self.board_db, req_fleet)
        if not eff_id:
            return 404, {"ok": False, "error": f"Unknown fleet_id: {req_fleet!r}"}
        if (query.get("status") or [""])[0].strip().lower() in {"1", "true", "yes"}:
            return 200, {"ok": True, **self.board_db.read_status_table(eff_id)}
        raw_since, raw_seqs, raw_limit = (query.get("since") or [""])[0].strip(), (query.get("seqs") or [""])[0].strip(), (query.get("limit") or ["50"])[0].strip()
        since = int(raw_since) if raw_since.isdigit() else None
        seqs = [int(x) for x in raw_seqs.split(",") if x.strip().isdigit()] if raw_seqs else None
        msgs = self.board_db.read_messages(eff_id, since=since, seqs=seqs, channel=(query.get("channel") or [""])[0].strip() or None, limit=int(raw_limit) if raw_limit.isdigit() else 50)
        max_ret_seq = max((int(m.get("seq") or 0) for m in msgs), default=0)
        req_agent = ((query.get("agent") or query.get("reader") or [""])[0]).strip()
        if req_agent:
            advance_read_cursor_from_messages(self.board_db, eff_id, req_agent, msgs, since=since)
        return 200, {"ok": True, "fleet_id": eff_id, "messages": msgs, "head_seq": max_ret_seq or (since or 0), "etag": self.board_db.compute_etag(eff_id)}

    def handle_board_post(self, body: Dict[str, Any], *, auth_kind: str, fallback_fleet_id: str) -> Tuple[int, Dict[str, Any]]:
        req_fleet = str(body.get("fleet_id") or "").strip() or fallback_fleet_id or None
        eff_id = _resolve_existing_fleet(self.board_db, req_fleet)
        if not eff_id:
            return 404, {"ok": False, "error": f"Unknown fleet_id: {req_fleet!r}"}
        text = str(body.get("text") or "").strip()
        if not text:
            return 400, {"ok": False, "error": "Field 'text' must not be empty"}
        agent = str(body.get("agent") or ("operator" if auth_kind == "ui" else "worker")).strip() or "operator"
        prev_fleet = self.board_db.get_fleet(eff_id)
        try:
            msg = self.board_db.post_message(eff_id, agent, text, channel=str(body.get("channel") or "main").strip() or "main", kind=str(body["kind"]).strip() if body.get("kind") is not None else None)
        except ValueError as exc:
            return 400, {"ok": False, "error": str(exc)}
        after_fleet = self.board_db.get_fleet(eff_id)
        fleet_closed = (
            after_fleet is not None
            and str(after_fleet.get("status") or "").strip().lower() == "done"
            and (str((prev_fleet or {}).get("status") or "").strip().lower() != "done" or (agent.lower() == "coordinator" and bool(msg.get("is_done"))))
        )
        stopped_count, stopped_workers = 0, []
        if fleet_closed and self._driver is not None and callable(getattr(self._driver, "stop_fleet", None)):
            try:
                stop_res = self._driver.stop_fleet(eff_id)
                stopped_count, stopped_workers = int(stop_res.get("stopped_count") or 0), list(stop_res.get("stopped_workers") or [])
            except Exception as exc:  # noqa: BLE001 — handle teardown must never break append
                sys.stderr.write(f"[fleet-board] stop_fleet error: {exc}\n")
        tick_kind = "board:peer" if msg.get("direct_peer") else "post"
        _touch_board_wake_sentinel(getattr(self.board_db, "db_path", None), eff_id, int(msg.get("seq") or 0))
        self.publish_tick(eff_id, head_seq=int(msg.get("seq") or 0), kind=tick_kind)
        if self._on_post is not None:
            try:
                self._on_post(eff_id, msg)
            except Exception as exc:  # noqa: BLE001 — wakeup callback must never break append
                sys.stderr.write(f"[fleet-board] on_post callback error: {exc}\n")
        return 201, {"ok": True, "fleet_id": eff_id, **{k: msg[k] for k in ("seq", "channel", "agent", "kind", "mentions", "channel_mentions", "broadcast", "wake_targets", "direct_peer", "peer_targets")}, "message": msg, "fleet_closed": fleet_closed, "stopped_count": stopped_count, "stopped_workers": stopped_workers}

    def handle_board_wake(self, body: Dict[str, Any], *, fallback_fleet_id: str = "") -> Tuple[int, Dict[str, Any]]:
        req_fleet = str(body.get("fleet_id") or "").strip() or fallback_fleet_id or None
        eff_id = _resolve_existing_fleet(self.board_db, req_fleet)
        if not eff_id:
            return 404, {"ok": False, "error": f"Unknown fleet_id: {req_fleet!r}"}
        raw_msg = body.get("message")
        if not isinstance(raw_msg, dict):
            return 400, {"ok": False, "error": "Field 'message' must be an object"}
        msg_seq = int(raw_msg.get("seq") or 0)
        if msg_seq > 0:
            _touch_board_wake_sentinel(getattr(self.board_db, "db_path", None), eff_id, msg_seq)
        self.publish_tick(eff_id, head_seq=msg_seq, kind=str(raw_msg.get("kind") or "post"))
        return 200, _trigger_coordinator_wakeup(self, eff_id, raw_msg)

    def handle_board_activity_get(self, query: Dict[str, List[str]], *, fallback_fleet_id: str) -> Tuple[int, Dict[str, Any]]:
        return execute_activity_get(self.board_db, query, fallback_fleet_id=fallback_fleet_id)

    def handle_board_activity(self, body: Dict[str, Any], *, fallback_fleet_id: str) -> Tuple[int, Dict[str, Any]]:
        status, payload, tick = execute_activity_post(self.board_db, body, fallback_fleet_id=fallback_fleet_id)
        if tick is not None:
            self.publish_tick(tick[0], kind=tick[1])
        return status, payload

    def start(self) -> FleetBoardServer:
        """Write 0600 broker.json and start serving on a background daemon thread (idempotent)."""
        with self._stop_lock:
            if self._serving:
                return self
            self._started_at = utc_now_iso(strip_microseconds=True)
            self._serving = True
            _write_secure_json(self.broker_file, _broker_payload(self))
            self._thread = threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.01}, name=f"agyis-fleet-board-{self.port}", daemon=True)
            self._thread.start()
        self.maybe_refresh_nodes_async()
        return self

    def serve_forever(self) -> None:
        """Write 0600 broker.json and serve blocking in the current thread until stopped."""
        with self._stop_lock:
            self._started_at = utc_now_iso(strip_microseconds=True)
            self._serving = True
            _write_secure_json(self.broker_file, _broker_payload(self))
        self.maybe_refresh_nodes_async()
        try:
            self._httpd.serve_forever(poll_interval=0.2)
        finally:
            self.stop()

    def stop(self) -> None:
        """Close SSE hub, shut down HTTP server, close socket, and remove owned broker.json."""
        with self._stop_lock:
            if self._stopped:
                return
            self._stopped = True
            if self._wakeup is not None:
                self._wakeup.close()
            self._event_hub.close()
            if self._serving:
                try:
                    self._httpd.shutdown()
                except OSError:
                    pass
            try:
                if self._thread and self._thread.is_alive() and threading.current_thread() is not self._thread:
                    self._thread.join(timeout=2.0)
                if self._nodes_refresh_thread and self._nodes_refresh_thread.is_alive() and threading.current_thread() is not self._nodes_refresh_thread:
                    self._nodes_refresh_thread.join(timeout=0.3)
                self._httpd.server_close()
            except OSError:
                pass
            try:
                data = json.loads(self.broker_file.read_text(encoding="utf-8")) if self.broker_file.is_file() else None
                if isinstance(data, dict) and int(data.get("pid") or 0) == os.getpid() and int(data.get("port") or 0) == self.port:
                    self.broker_file.unlink(missing_ok=True)
            except (OSError, ValueError, json.JSONDecodeError):
                pass

    def __enter__(self) -> FleetBoardServer:
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()


def start_ephemeral_broker(*, port: int = 0, **kwargs: Any) -> FleetBoardServer:
    """Start a background CLI ephemeral loopback broker on 127.0.0.1:<port>."""
    return FleetBoardServer(host=LOOPBACK_HOST, port=port, mode="ephemeral", **{k: v for k, v in kwargs.items() if k not in {"host", "mode"}}).start()


def main(argv: Optional[List[str]] = None) -> int:
    """CLI / sidecar entry point serving `sidecar://agyis-harness/fleet_board/` on 127.0.0.1."""
    env_port = (os.environ.get("ANTIGRAVITY_SIDECAR_WEB_PORT") or "0").strip()
    p = argparse.ArgumentParser(description="Agyis native Fleet Board sidecar server.")
    p.add_argument("--port", type=int, default=int(env_port) if env_port.isdigit() else 0)
    p.add_argument("--mode", choices=("sidecar", "ephemeral"), default="sidecar")
    for flag in ("--db", "--brain-root", "--broker-file", "--token-file", "--nodes-file"):
        p.add_argument(flag, default=None)
    a = p.parse_args(argv)
    srv = FleetBoardServer(
        host=LOOPBACK_HOST, port=a.port, mode=a.mode, db_path=a.db, brain_root=a.brain_root,
        broker_file=a.broker_file, token_file=a.token_file, nodes_file=a.nodes_file,
        enable_bg_node_refresh=(a.mode == "sidecar"),
    )
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, lambda _s, _f: threading.Thread(target=srv.stop, daemon=True).start())
        except (ValueError, OSError):
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.stop()
    return 0


__all__ = [
    "ALLOWED_ORIGIN_HOSTS", "BoardEventHub", "CreateHandler", "FRAME_MIME_TYPES", "FleetBoardServer", "HTML_CSP",
    "KillHandler", "LOOPBACK_HOST", "LandHandler", "MAX_BODY_BYTES", "MAX_CACHE", "MAX_FRAME_BYTES", "NODES_REFRESH_TTL_S", "PostCallback",
    "RecoverHandler", "RemoteSteerHandler", "STATIC_ROUTES", "SteerHandler", "SwarmsHandler", "ThreadsHandler",
    "WakeupCoalescer", "discover_active_broker", "main", "read_token_map", "register_fleet_token",
    "resolve_broker_file_path", "resolve_fleet_data_dir", "resolve_nodes_snapshot_path", "resolve_token_file_path",
    "start_ephemeral_broker", "unregister_fleet_token", "write_secure_json",
]

if __name__ == "__main__":
    raise SystemExit(main())
