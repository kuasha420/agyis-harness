# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Native pure-Python Fleet Board sidecar UI & SSH `-R` broker (`harness/fleet/board_server.py`)."""

from __future__ import annotations

import argparse
from collections import OrderedDict
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.resources
import json
import os
from pathlib import Path
import secrets
import signal
import sys
import threading
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple, Union
from urllib.parse import parse_qs, quote, unquote, urlparse

from harness.crosstalk.crosstalk import discover_conversations, steer_conversation
from harness.crosstalk.crosstalk_baton import MAX_CROSSTALK_HOPS, validate_crosstalk_guards
from harness.fleet.board_client import (
    LOOPBACK_HOST,
    MAX_CACHE,
    discover_active_broker,
    read_token_map,
    register_fleet_token,
    resolve_broker_file_path,
    resolve_fleet_data_dir,
    resolve_nodes_snapshot_path,
    resolve_token_file_path,
    unregister_fleet_token,
    write_secure_json,
)
from harness.fleet.board_db import FleetBoardDB, MAX_LIMIT
from harness.fleet.board_wakeups import (
    WakeupCoalescer,
    has_desktop_ls_env,
    should_wake_coordinator,
)
from harness.fleet.harvest import land_fleet_worker
from harness.fleet.ops import recover_node
from harness.telemetry.redaction import sanitize_crosstalk_payload
from harness.utils.context import get_active_brain_dir
from harness.utils.state import utc_now_iso

MAX_BODY_BYTES = 1 * 1024 * 1024
MAX_FRAME_BYTES = 8 * 1024 * 1024
ALLOWED_ORIGIN_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
HTML_CSP = "frame-src 'none'; child-src 'none'"
STATIC_ROUTES: Dict[str, Tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"), "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"), "/bridge.js": ("bridge.js", "application/javascript; charset=utf-8"),
    "/preload.js": ("bridge.js", "application/javascript; charset=utf-8"), "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/graph.js": ("graph.js", "application/javascript; charset=utf-8"),
}
FRAME_MIME_TYPES: Dict[str, str] = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}

PostCallback = Callable[[str, Dict[str, Any]], None]
KillHandler = Callable[..., Optional[Dict[str, Any]]]
LandHandler = Callable[..., Dict[str, Any]]
RecoverHandler = Callable[..., Dict[str, Any]]
ThreadsHandler = Callable[..., Dict[str, Any]]
SteerHandler = Callable[..., Dict[str, Any]]

_read_token_map = read_token_map
_write_secure_json = write_secure_json
_ASSET_CACHE_LOCK = threading.Lock()
_ASSET_CACHE: OrderedDict[str, bytes] = OrderedDict()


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
    with _ASSET_CACHE_LOCK:
        if filename in _ASSET_CACHE:
            _ASSET_CACHE.move_to_end(filename)
            return _ASSET_CACHE[filename]
    try:
        raw = importlib.resources.files("harness.fleet.assets.board").joinpath(filename).read_bytes()
    except (FileNotFoundError, ModuleNotFoundError, OSError):
        return None
    with _ASSET_CACHE_LOCK:
        _ASSET_CACHE[filename] = raw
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
    wake_res = srv._wakeup.enqueue(
        fleet_id, msg, coordinator_cid=eff_cid, force_flush=True, board_db=srv.board_db
    )
    return {"ok": True, "woken": bool(wake_res.get("flushed")), "fleet_id": fleet_id, "wakeup": wake_res}


def _broker_payload(srv: FleetBoardServer) -> Dict[str, Any]:
    return {
        "pid": os.getpid(),
        "host": srv.host,
        "port": srv.port,
        "started_at": srv._started_at,
        "mode": srv.mode,
        "operator_token": srv.operator_token,
    }


def _enrich_fleet_snapshot(
    snap: Dict[str, Any], nodes_list: List[Dict[str, Any]], quota_obj: Dict[str, Any], *, ui_token: str, include_frame_token: bool, anchor_alias: str = "",
) -> Dict[str, Any]:
    """Attach cached hardware telemetry, owner badges, merge commands, and frame URLs."""
    dict_nodes = [n for n in nodes_list if isinstance(n, dict)]
    node_by_alias = {str(n["alias"]): n for n in dict_nodes if n.get("alias")}
    eff_anchor = str(anchor_alias or "").strip()
    local_anchor_node = (
        node_by_alias.get(eff_anchor)
        or next((n for n in dict_nodes if n.get("is_local") is True), None)
        or next((n for n in dict_nodes if str(n.get("role") or "").lower() == "anchor"), None)
    )
    member_nodes: Dict[str, str] = {}
    for mem in snap.get("members") or ():
        name, alias = str(mem.get("name") or ""), str(mem.get("node_alias") or mem.get("host_label") or "").strip()
        member_nodes[name] = alias
        host_lbl = str(mem.get("host_label") or alias or ("anchor" if mem.get("local") else "remote"))
        mem.setdefault("owner", {"label": f"{name}@{host_lbl}", "kind": "AGENT"})
        tr = str(mem.get("transport") or "").lower()
        mem.setdefault("ring", "ring4b" if tr.startswith("cloud") else ("ring1" if mem.get("local") else "ring3"))
        ni = node_by_alias.get(alias)
        if ni is None and (alias.lower() in {"anchor", "local", "localhost", ""} or bool(mem.get("local"))):
            ni = local_anchor_node
            if ni is not None:
                mem["resolved_node"] = str(ni.get("alias") or "")
        mem["hw"] = ({k: ni.get(k) for k in ("gpu", "ram_used_mb", "ram_total_mb", "cpu_load", "cpu_cores", "latency_ms")} | {"reachable": bool(ni.get("reachable", True))}) if ni is not None else None
    for msg in snap.get("messages") or ():
        msg["node_alias"] = msg.get("node_alias") or member_nodes.get(str(msg.get("agent") or ""), "")
    for h in snap.get("harvests") or ():
        if not h.get("merge_command") and h.get("branch_name"):
            br = str(h["branch_name"]).strip()
            ref = br if br.startswith("refs/") else (f"refs/remotes/{br}" if br.startswith("fleet/") else br)
            h["merge_command"] = f"git merge --no-ff -S {ref}"
    tok_q = f"&token={quote(ui_token, safe='')}" if include_frame_token and ui_token else ""
    for shot in snap.get("screenshots") or ():
        if str(shot.get("path") or "").startswith("/"):
            shot["url"] = f"/api/frame?path={quote(str(shot['path']), safe='')}{tok_q}"
    snap["nodes"], snap["quota"] = nodes_list, quota_obj
    return snap


class _LoopbackHTTPServer(ThreadingHTTPServer):
    allow_reuse_address, daemon_threads = True, True

    def __init__(self, server_address: Tuple[str, int], board_server: FleetBoardServer) -> None:
        self.board_server = board_server
        super().__init__(server_address, _BoardRequestHandler)


class _BoardRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _LoopbackHTTPServer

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
        if route == "/api/fleet":
            ui_tok = self._ui_token(query)
            if ctrl.ui_token and ui_tok and not ctrl.verify_ui_token(ui_tok):
                return self._send_json(401, {"ok": False, "error": "Invalid sidecar UI token"})
            return self._send_json(200, ctrl.build_fleet_response(query, include_frame_token=ctrl.verify_ui_token(ui_tok)))
        if route == "/api/frame":
            if not ctrl.authorize_ui_only(self._ui_token(query), has_any_auth=self._has_any_auth(query)):
                return self._send_json(401, {"ok": False, "error": "Unauthorized frame access"})
            status, payload, mime = ctrl.read_frame_bytes((query.get("path") or [""])[0])
            return self._send_bytes(200, payload, mime, {"Cache-Control": "private, max-age=60"}) if status == 200 and isinstance(payload, bytes) else self._send_json(status, {"ok": False, "error": str(payload)})
        if route == "/api/board/read":
            req_fleet = (query.get("fleet_id") or [""])[0].strip()
            ok, matched = ctrl.verify_bearer_token(_extract_bearer_token(self.headers.get("Authorization")), fleet_id=req_fleet)
            if not ok and ctrl.verify_ui_token(self._ui_token(query)):
                ok, matched = True, req_fleet
            return self._send_json(*ctrl.handle_board_read(query, fallback_fleet_id=matched)) if ok else self._send_json(401, {"ok": False, "error": "Unauthorized board read"})
        if route == "/api/crosstalk/threads":
            if not ctrl.verify_operator_token(_extract_bearer_token(self.headers.get("Authorization"))):
                return self._send_json(401, {"ok": False, "error": "Unauthorized crosstalk threads access"})
            return self._send_json(*ctrl.handle_crosstalk_threads(query))
        self._send_json(404, {"ok": False, "error": f"Not found: {route}"})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        route, query, ctrl = parsed.path or "/", parse_qs(parsed.query, keep_blank_values=False), self.server.board_server
        if not _is_allowed_origin(self.headers.get("Origin")):
            return self._send_json(403, {"ok": False, "error": "Forbidden cross-origin request"})
        body, err = self._read_json_body()
        if err is not None or body is None:
            return self._send_json((err or (400, ""))[0], {"ok": False, "error": (err or (400, "Invalid request"))[1]})
        bearer, ui_tok, req_fleet = _extract_bearer_token(self.headers.get("Authorization")), self._ui_token(query), str(body.get("fleet_id") or "").strip()
        if route == "/api/board/post":
            ok, auth_kind, matched = ctrl.authorize_post(req_fleet, bearer=bearer, ui_tok=ui_tok, has_auth_header=bool(self.headers.get("Authorization")), has_ui_header=bool(self.headers.get("X-Sidecar-Token") or query.get("token")))
            return self._send_json(*ctrl.handle_board_post(body, auth_kind=auth_kind, fallback_fleet_id=matched)) if ok else self._send_json(401, {"ok": False, "error": "Unauthorized board post"})
        if route == "/api/board/wake":
            ok, _auth_kind, matched = ctrl.authorize_post(req_fleet, bearer=bearer, ui_tok=ui_tok, has_auth_header=bool(self.headers.get("Authorization")), has_ui_header=bool(self.headers.get("X-Sidecar-Token") or query.get("token")))
            return self._send_json(*ctrl.handle_board_wake(body, fallback_fleet_id=matched)) if ok else self._send_json(401, {"ok": False, "error": "Unauthorized board wake"})
        if route == "/api/board/activity":
            ok, matched = ctrl.verify_bearer_token(bearer, fleet_id=req_fleet)
            return self._send_json(*ctrl.handle_board_activity(body, fallback_fleet_id=matched)) if ok else self._send_json(401, {"ok": False, "error": "Unauthorized board activity update"})
        if route == "/api/crosstalk/send":
            if not ctrl.verify_operator_token(bearer):
                return self._send_json(401, {"ok": False, "error": "Unauthorized crosstalk send"})
            return self._send_json(*ctrl.handle_crosstalk_send(body))
        if route == "/api/action":
            return self._send_json(*ctrl.handle_action(body)) if ctrl.authorize_ui_only(ui_tok, has_any_auth=self._has_any_auth(query)) else self._send_json(401, {"ok": False, "error": "Unauthorized action"})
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
        on_post: Optional[PostCallback] = None, wakeup_coalescer: Optional[WakeupCoalescer] = None,
        kill_handler: Optional[KillHandler] = None, land_handler: Optional[LandHandler] = None,
        recover_handler: Optional[RecoverHandler] = None,
        threads_handler: Optional[ThreadsHandler] = None, steer_handler: Optional[SteerHandler] = None,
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
        self._wakeup: Optional[WakeupCoalescer] = wakeup_coalescer
        self._on_post = on_post
        if self.mode == "sidecar" and self._on_post is None and (self._wakeup is not None or has_desktop_ls_env()):
            self._wakeup = self._wakeup or WakeupCoalescer(board_db=self.board_db)
            self._on_post = lambda fid, msg: _trigger_coordinator_wakeup(self, fid, msg)
        self._kill_handler, self._land_handler, self._recover_handler = kill_handler, land_handler, recover_handler
        self._threads_handler, self._steer_handler = threads_handler, steer_handler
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
        return {"ok": True, "host": self.host, "port": self.port, "mode": self.mode, "pid": os.getpid(), "started_at": self._started_at}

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

    def authorize_ui_only(self, ui_tok: str, *, has_any_auth: bool) -> bool:
        """Gate UI-only routes (/api/action, /api/frame): fail closed in ephemeral or bearer-active mode."""
        if self.ui_token:
            return self.verify_ui_token(ui_tok)
        global_tok = self._explicit_fleet_token if self._explicit_fleet_token is not None else (os.environ.get("AGYIS_FLEET_TOKEN") or "").strip()
        eff_tokens = _effective_fleet_tokens(self._lock, self._file_cache, self.token_file, self._fleet_tokens)
        return not (self.mode == "ephemeral" or has_any_auth or bool(global_tok) or bool(eff_tokens))

    def authorize_post(self, req_fleet: str, *, bearer: Optional[str], ui_tok: str, has_auth_header: bool, has_ui_header: bool) -> Tuple[bool, str, str]:
        if bearer is not None or has_auth_header:
            ok_b, matched = self.verify_bearer_token(bearer, fleet_id=req_fleet)
            return (True, "bearer", matched) if ok_b else (False, "", "")
        return (True, "ui", req_fleet) if self.authorize_ui_only(ui_tok, has_any_auth=has_ui_header) else (False, "", "")

    def build_fleet_response(self, query: Dict[str, List[str]], *, include_frame_token: bool) -> Dict[str, Any]:
        req_fleet, req_etag = (query.get("fleet_id") or [""])[0].strip() or None, (query.get("etag") or [""])[0].strip() or None
        raw_since, raw_tail = (query.get("since") or [""])[0].strip(), (query.get("tail") or [str(MAX_LIMIT)])[0].strip()
        nodes_path = (
            self.nodes_file
            if (self._nodes_file_explicit or self.nodes_file != self._initial_nodes_file)
            else resolve_nodes_snapshot_path(None)
        )
        nodes_snap, nodes_sig = _load_mtime_cached(
            self._lock, self._file_cache, nodes_path, lambda p: json.loads(p.read_text(encoding="utf-8"))
        )
        nodes_snap = nodes_snap if isinstance(nodes_snap, dict) else {}
        nodes_list = list(nodes_snap.get("nodes") or []) if isinstance(nodes_snap.get("nodes"), list) else []
        quota_obj = nodes_snap.get("quota") if isinstance(nodes_snap.get("quota"), dict) else {"available": False, "decision": "unknown"}
        eff_id, raw_ws = self.board_db.resolve_active_fleet_id(req_fleet), (query.get("workspace") or [""])[0].strip()
        if raw_ws and req_fleet is None:
            ws_norm = unquote(raw_ws.removeprefix("file://")).rstrip("/")
            eff_id = next((str(fl["fleet_id"]) for fl in self.board_db.list_fleets(limit=50) if str(fl.get("repo_root") or "").rstrip("/") == ws_norm), eff_id)
        combined_etag = ""
        if eff_id and self.board_db.get_fleet(eff_id) is not None:
            db_etag = self.board_db.compute_etag(eff_id)
            combined_etag = hashlib.sha256(f"{db_etag}:{nodes_sig}".encode("utf-8")).hexdigest()[:32] if nodes_sig else db_etag
            if req_etag is not None and req_etag == combined_etag:
                return {"unchanged": True, "delta": False, "etag": combined_etag, "fleets": self.board_db.list_fleets(limit=50), "fleet": self.board_db.get_fleet(eff_id), "plan": None, "channels": [], "members": [], "messages": [], "screenshots": [], "harvests": [], "alerts": [], "nodes": nodes_list, "quota": quota_obj}
        snap = self.board_db.build_board_snapshot(eff_id, etag=None, since=int(raw_since) if raw_since.isdigit() else None, tail=int(raw_tail) if raw_tail.isdigit() else MAX_LIMIT)
        if combined_etag:
            snap["etag"] = combined_etag
        anchor_alias = str(nodes_snap.get("anchor") or "").strip()
        return _enrich_fleet_snapshot(snap, nodes_list, quota_obj, ui_token=self.ui_token, include_frame_token=include_frame_token, anchor_alias=anchor_alias)

    def read_frame_bytes(self, raw_path: str) -> Tuple[int, Union[bytes, str], str]:
        """Serve <=8 MiB allowlisted images inside brain_root (rejecting traversal & escaping symlinks)."""
        cleaned = (raw_path or "").strip()
        if not cleaned:
            return 400, "Missing path query parameter", ""
        if "\x00" in cleaned or not cleaned.startswith("/"):
            return 403, "Frame path must be an absolute path inside brain_root", ""
        try:
            resolved = Path(cleaned).resolve()
        except (OSError, RuntimeError):
            return 403, "Invalid frame path", ""
        mime = FRAME_MIME_TYPES.get(resolved.suffix.lower())
        if not resolved.is_relative_to(self.brain_root) or not mime:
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
        return 200, {"ok": True, "fleet_id": eff_id, "messages": msgs, "head_seq": max((int(m.get("seq") or 0) for m in msgs), default=since or 0), "etag": self.board_db.compute_etag(eff_id)}

    def handle_board_post(self, body: Dict[str, Any], *, auth_kind: str, fallback_fleet_id: str) -> Tuple[int, Dict[str, Any]]:
        req_fleet = str(body.get("fleet_id") or "").strip() or fallback_fleet_id or None
        eff_id = _resolve_existing_fleet(self.board_db, req_fleet)
        if not eff_id:
            return 404, {"ok": False, "error": f"Unknown fleet_id: {req_fleet!r}"}
        text = str(body.get("text") or "").strip()
        if not text:
            return 400, {"ok": False, "error": "Field 'text' must not be empty"}
        agent = str(body.get("agent") or ("operator" if auth_kind == "ui" else "worker")).strip() or "operator"
        try:
            msg = self.board_db.post_message(eff_id, agent, text, channel=str(body.get("channel") or "main").strip() or "main", kind=str(body["kind"]).strip() if body.get("kind") is not None else None)
        except ValueError as exc:
            return 400, {"ok": False, "error": str(exc)}
        if self._on_post is not None:
            try:
                self._on_post(eff_id, msg)
            except Exception as exc:  # noqa: BLE001 — wakeup callback must never break append
                sys.stderr.write(f"[fleet-board] on_post callback error: {exc}\n")
        return 201, {"ok": True, "fleet_id": eff_id, **{k: msg[k] for k in ("seq", "channel", "agent", "kind", "mentions", "channel_mentions", "broadcast", "wake_targets")}, "message": msg}

    def handle_board_wake(self, body: Dict[str, Any], *, fallback_fleet_id: str = "") -> Tuple[int, Dict[str, Any]]:
        req_fleet = str(body.get("fleet_id") or "").strip() or fallback_fleet_id or None
        eff_id = _resolve_existing_fleet(self.board_db, req_fleet)
        if not eff_id:
            return 404, {"ok": False, "error": f"Unknown fleet_id: {req_fleet!r}"}
        raw_msg = body.get("message")
        if not isinstance(raw_msg, dict):
            return 400, {"ok": False, "error": "Field 'message' must be an object"}
        return 200, _trigger_coordinator_wakeup(self, eff_id, raw_msg)

    def handle_board_activity(self, body: Dict[str, Any], *, fallback_fleet_id: str) -> Tuple[int, Dict[str, Any]]:
        req_fleet = str(body.get("fleet_id") or "").strip() or fallback_fleet_id or None
        eff_id = _resolve_existing_fleet(self.board_db, req_fleet)
        if not eff_id:
            return 404, {"ok": False, "error": f"Unknown fleet_id: {req_fleet!r}"}
        member_name = str(body.get("member") or body.get("name") or body.get("agent") or "").strip()
        if not member_name:
            return 400, {"ok": False, "error": "Field 'member' (or 'name'/'agent') is required"}
        kwargs: Dict[str, Any] = {k: str(body[k]) for k in ("state", "activity", "conversation_id", "model") if body.get(k) is not None}
        for ik in ("steps", "tokens_used", "last_read_seq", "last_post_seq"):
            if body.get(ik) is not None:
                try:
                    kwargs[ik] = int(body[ik])
                except (TypeError, ValueError):
                    return 400, {"ok": False, "error": f"Field {ik!r} must be an integer"}
        if isinstance(body.get("metadata_patch"), dict):
            kwargs["metadata_patch"] = body["metadata_patch"]
        try:
            updated = self.board_db.update_member_activity(eff_id, member_name, **kwargs)
        except ValueError as exc:
            return 400, {"ok": False, "error": str(exc)}
        return (404, {"ok": False, "error": f"Member {member_name!r} not found"}) if updated is None else (200, {"ok": True, "fleet_id": eff_id, "member": updated})

    def handle_action(self, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        action = str(body.get("action") or "").strip().lower()
        if action not in {"kill", "land", "recover"}:
            return 400, {"ok": False, "error": f"Unsupported action {action!r}; expected kill, land, or recover"}
        if action == "recover":
            node_alias = str(body.get("node_alias") or body.get("node") or "").strip()
            if not node_alias:
                return 400, {"ok": False, "error": "Field 'node_alias' (or 'node') is required for recover"}
            res = self._recover_handler(node_alias) if self._recover_handler is not None else recover_node(node_alias)
            ok = bool(isinstance(res, dict) and res.get("ok"))
            return (200 if ok else 422), {"ok": ok, "action": "recover", "node_alias": node_alias, "result": res, **({} if ok else {"error": str((res.get("error") if isinstance(res, dict) else "") or "recover failed")})}
        req_fleet = str(body.get("fleet_id") or "").strip() or None
        eff_id = _resolve_existing_fleet(self.board_db, req_fleet)
        if not eff_id:
            return 404, {"ok": False, "error": f"Unknown fleet_id: {req_fleet!r}"}
        if action == "kill":
            member_name = str(body.get("member_name") or body.get("member") or body.get("name") or "").strip()
            if not member_name:
                return 400, {"ok": False, "error": "Field 'member_name' is required for kill"}
            reason = str(body.get("reason") or "killed via Fleet Board").strip()
            res = self._kill_handler(eff_id, member_name, reason=reason) if self._kill_handler is not None else self.board_db.mark_member_killed(eff_id, member_name, reason=reason)
            return (404, {"ok": False, "error": f"Member {member_name!r} not found"}) if res is None else (200, {"ok": True, "action": "kill", "fleet_id": eff_id, "member": res})
        worker_name = str(body.get("worker_name") or body.get("member_name") or body.get("name") or "").strip()
        if not worker_name:
            return 400, {"ok": False, "error": "Field 'worker_name' is required for land"}
        run_certify, repo_root = bool(body.get("run_certify", False)), body.get("repo_root")
        res = self._land_handler(eff_id, worker_name, run_certify=run_certify, repo_root=repo_root) if self._land_handler is not None else land_fleet_worker(self.board_db, eff_id, worker_name, repo_root=repo_root, run_certify=run_certify)
        ok = bool(isinstance(res, dict) and res.get("ok"))
        return (200 if ok else 422), {"ok": ok, "action": "land", "fleet_id": eff_id, "worker_name": worker_name, "result": res, **({} if ok else {"error": str((res.get("error") if isinstance(res, dict) else "") or "land failed")})}

    def handle_crosstalk_threads(self, query: Dict[str, List[str]]) -> Tuple[int, Dict[str, Any]]:
        """Discover live Desktop/CLI Antigravity conversation threads using sidecar LS credentials."""
        q_text = (query.get("query") or [""])[0].strip() or None
        raw_limit = (query.get("limit") or ["25"])[0].strip()
        try:
            limit = max(1, min(100, int(raw_limit)))
        except ValueError:
            limit = 25
        raw_surface = (query.get("surface") or ["all"])[0].strip().lower() or "all"
        if raw_surface not in {"all", "desktop", "cli"}:
            return 400, {"ok": False, "error": f"Invalid surface {raw_surface!r}; expected all, desktop, or cli"}
        include_archived = (query.get("include_archived") or [""])[0].strip().lower() in {"1", "true", "yes"}
        try:
            res = (
                self._threads_handler(query=q_text, limit=limit, surface=raw_surface, include_archived=include_archived)
                if self._threads_handler is not None
                else discover_conversations(query=q_text, limit=limit, surface=None if raw_surface == "all" else raw_surface, include_archived=include_archived)
            )
        except Exception as exc:  # noqa: BLE001 — return structured JSON error
            return 500, {"ok": False, "error": f"Crosstalk thread discovery failed: {exc}"}
        if not isinstance(res, dict):
            return 500, {"ok": False, "error": "Unexpected crosstalk thread discovery result"}
        if res.get("success") is False or res.get("ok") is False:
            return 422, {"ok": False, "error": str(res.get("error") or "Crosstalk thread discovery failed"), "result": res}
        raw_threads = res.get("threads") if isinstance(res.get("threads"), list) else res.get("conversations")
        threads = list(raw_threads) if isinstance(raw_threads, list) else []
        sources = res.get("sources") if isinstance(res.get("sources"), dict) else {
            "sqlite_counts": res.get("sqlite_counts") or {},
            "rpc": res.get("rpc") or {},
            "surfaces_queried": res.get("surfaces_queried") or [],
        }
        return 200, {"ok": True, "count": len(threads), "threads": threads, "sources": sources}

    def handle_crosstalk_send(self, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """Run D6 guards + secret redaction and steer a target Antigravity thread via sidecar LS/agentapi."""
        target_cid = str(body.get("target_cid") or "").strip()
        raw_msg = body.get("message")
        message = str(raw_msg) if raw_msg is not None else ""
        if not target_cid or not message.strip():
            return 400, {"ok": False, "error": "Fields 'target_cid' and 'message' must not be empty"}
        raw_hop, raw_max = body.get("hop", 1), body.get("max_hops", MAX_CROSSTALK_HOPS)
        if isinstance(raw_hop, bool) or isinstance(raw_max, bool):
            return 400, {"ok": False, "error": "Fields 'hop' and 'max_hops' must be integers"}
        try:
            hop, max_hops = int(raw_hop), int(raw_max)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "Fields 'hop' and 'max_hops' must be integers"}
        raw_artifacts = body.get("artifacts")
        if raw_artifacts is not None and not isinstance(raw_artifacts, list):
            return 400, {"ok": False, "error": "Field 'artifacts' must be a list of strings"}
        artifacts = [str(a).strip() for a in (raw_artifacts or []) if str(a).strip()]
        title = str(body.get("title") or "").strip() or None
        caller_cid = str(body.get("caller_cid") or "").strip() or None
        intent = str(body.get("intent") or "fleet_send").strip() or "fleet_send"
        from_project = str(body.get("from_project") or "").strip() or None
        dry_run = bool(body.get("dry_run", False))

        allowed, reason, guard_err = validate_crosstalk_guards(
            hop=hop, max_hops=max_hops, caller_cid=caller_cid, target_cid=target_cid,
            from_project=from_project, artifacts=artifacts, raw_text=message,
        )
        if not allowed:
            return 422, {"ok": False, "blocked": True, "reason": reason or "guard_blocked", "target_cid": target_cid, "error": guard_err or "Crosstalk send blocked"}
        sanitized_msg, redaction = sanitize_crosstalk_payload(message)
        if redaction.get("dirtyroom_detected"):
            return 422, {"ok": False, "blocked": True, "reason": "dirtyroom_leakage", "target_cid": target_cid, "redaction": redaction, "error": "Outbound message referenced `.dirtyroom/` and was blocked cleanly."}
        steer_fn = self._steer_handler if self._steer_handler is not None else steer_conversation
        try:
            res = steer_fn(
                target_cid, sanitized_msg, title=title, caller_cid=caller_cid,
                intent=intent, hop=hop, max_hops=max_hops, transport="auto", dry_run=dry_run,
            )
        except Exception as exc:  # noqa: BLE001 — return structured JSON error
            return 500, {"ok": False, "target_cid": target_cid, "redaction": redaction, "error": f"Crosstalk steer failed: {exc}"}
        if not isinstance(res, dict):
            return 422, {"ok": False, "target_cid": target_cid, "transport_used": "", "redaction": redaction, "result": res, "error": "Unexpected crosstalk steer result"}
        ok = bool(res.get("success") or res.get("ok"))
        transport_used = str(res.get("transport_used") or ("dry_run" if dry_run and ok else ""))
        out: Dict[str, Any] = {"ok": ok, "target_cid": target_cid, "transport_used": transport_used, "redaction": redaction, "result": res}
        if not ok:
            if res.get("blocked"):
                out["blocked"] = True
            out["error"] = str(res.get("error") or res.get("status") or "Crosstalk send failed")
        return (200 if ok else 422), out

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
        return self

    def serve_forever(self) -> None:
        """Write 0600 broker.json and serve blocking in the current thread until stopped."""
        with self._stop_lock:
            self._started_at = utc_now_iso(strip_microseconds=True)
            self._serving = True
            _write_secure_json(self.broker_file, _broker_payload(self))
        try:
            self._httpd.serve_forever(poll_interval=0.2)
        finally:
            self.stop()

    def stop(self) -> None:
        """Gracefully shut down HTTP server, close socket, and remove owned broker.json."""
        with self._stop_lock:
            if self._stopped:
                return
            self._stopped = True
            if self._serving:
                try:
                    self._httpd.shutdown()
                except OSError:
                    pass
            try:
                if self._thread and self._thread.is_alive() and threading.current_thread() is not self._thread:
                    self._thread.join(timeout=2.0)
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
    srv = FleetBoardServer(host=LOOPBACK_HOST, port=a.port, mode=a.mode, db_path=a.db, brain_root=a.brain_root, broker_file=a.broker_file, token_file=a.token_file, nodes_file=a.nodes_file)
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, lambda _s, _f: threading.Thread(target=srv._httpd.shutdown, daemon=True).start())
        except (ValueError, OSError):
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.stop()
    return 0


__all__ = [
    "ALLOWED_ORIGIN_HOSTS", "FRAME_MIME_TYPES", "FleetBoardServer", "HTML_CSP", "KillHandler", "LOOPBACK_HOST",
    "LandHandler", "MAX_BODY_BYTES", "MAX_CACHE", "MAX_FRAME_BYTES", "PostCallback", "RecoverHandler", "STATIC_ROUTES",
    "SteerHandler", "ThreadsHandler", "WakeupCoalescer", "discover_active_broker", "main", "read_token_map", "register_fleet_token",
    "resolve_broker_file_path", "resolve_fleet_data_dir", "resolve_nodes_snapshot_path", "resolve_token_file_path",
    "start_ephemeral_broker", "unregister_fleet_token", "write_secure_json",
]

if __name__ == "__main__":
    raise SystemExit(main())
