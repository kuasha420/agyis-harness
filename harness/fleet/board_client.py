# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Pure-leaf Fleet Board discovery, token registry, unified `fleet_nodes.json` paths,
and strict loopback HTTP client (`harness/fleet/board_client.py`).

Architectural invariant: pure leaf module importing ONLY CPython >=3.12 stdlib,
`harness.telemetry.config.get_data_dir`, and `harness.utils.state`.
"""

from __future__ import annotations

from collections import OrderedDict
import errno
import http.client
import json
import os
from pathlib import Path
import secrets
import stat
import threading
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple, Union
from urllib.parse import urlencode, urlparse

from harness.telemetry.config import get_data_dir
from harness.utils.proc import is_pid_alive
from harness.utils.state import atomic_write_json, get_state_dir, utc_now_iso

MAX_CACHE = 256
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
LOOPBACK_HOST = "127.0.0.1"
ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

_TOKEN_FILE_LOCK = threading.Lock()


def _raw_path(explicit: Optional[Union[str, Path]], env_var: str, default: Path) -> Path:
    if explicit is not None and str(explicit).strip():
        return Path(str(explicit).strip()).expanduser()
    env_val = (os.environ.get(env_var) or "").strip()
    return Path(env_val).expanduser() if env_val else default


def _resolve_path(explicit: Optional[Union[str, Path]], env_var: str, default: Path) -> Path:
    return _raw_path(explicit, env_var, default).resolve()


def resolve_fleet_data_dir() -> Path:
    """Return canonical fleet persistent data directory (`get_data_dir() / 'fleet'`)."""
    return get_data_dir() / "fleet"


def resolve_broker_file_path(broker_file: Optional[Union[str, Path]] = None) -> Path:
    """Resolve 0600 broker.json: explicit > AGYIS_FLEET_BROKER_FILE > data_dir/fleet/broker.json."""
    return _resolve_path(broker_file, "AGYIS_FLEET_BROKER_FILE", resolve_fleet_data_dir() / "broker.json")


def resolve_token_file_path(token_file: Optional[Union[str, Path]] = None) -> Path:
    """Resolve 0600 broker_tokens.json: explicit > AGYIS_FLEET_TOKEN_FILE > data_dir/fleet/broker_tokens.json."""
    return _resolve_path(token_file, "AGYIS_FLEET_TOKEN_FILE", resolve_fleet_data_dir() / "broker_tokens.json")


def resolve_nodes_snapshot_path(
    nodes_file: Optional[Union[str, Path]] = None,
    *,
    fallback_state_dir: Optional[Union[str, Path]] = None,
    for_write: bool = False,
) -> Path:
    """Resolve canonical `fleet_nodes.json` path across CLI, MCP, Watchtower, and Sidecar.

    Precedence: explicit `nodes_file` > `AGYIS_FLEET_NODES_FILE` > canonical
    `get_data_dir()/fleet/fleet_nodes.json` (with legacy read-only fallbacks to
    `fallback_state_dir` and `get_state_dir()` when `for_write=False`).
    """
    if nodes_file is not None and str(nodes_file).strip():
        return Path(str(nodes_file).strip()).expanduser().resolve()
    env_val = (os.environ.get("AGYIS_FLEET_NODES_FILE") or "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()
    canonical = (resolve_fleet_data_dir() / "fleet_nodes.json").resolve()
    if for_write or canonical.is_file():
        return canonical
    if fallback_state_dir is not None and str(fallback_state_dir).strip():
        fb = (Path(str(fallback_state_dir).strip()).expanduser() / "fleet_nodes.json").resolve()
        if fb.is_file():
            return fb
    legacy_state = (get_state_dir() / "fleet_nodes.json").resolve()
    if legacy_state.is_file():
        return legacy_state
    return canonical


def read_token_map(path: Path) -> OrderedDict[str, str]:
    """Read bounded fleet_id -> Bearer token mapping from a 0600 JSON token file."""
    tokens: OrderedDict[str, str] = OrderedDict()
    try:
        parsed = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return tokens
    raw = parsed.get("tokens") if isinstance(parsed, dict) and isinstance(parsed.get("tokens"), dict) else parsed
    for k, v in (raw.items() if isinstance(raw, dict) else ()):
        if isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip():
            tokens[k.strip()] = v.strip()
            while len(tokens) > MAX_CACHE:
                tokens.popitem(last=False)
    return tokens


def write_secure_json(path: Path, payload: Dict[str, Any]) -> None:
    """Atomically persist sensitive fleet JSON with 0700 parent dir, 0600 file, symlink rejection."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.parent.chmod(0o700)
    except OSError:
        pass
    atomic_write_json(path, payload, indent=2, trailing_newline=True, mode=0o600, reject_symlink=True)


def register_fleet_token(
    fleet_id: str,
    token: Optional[str] = None,
    *,
    token_file: Optional[Union[str, Path]] = None,
) -> str:
    """Persist a per-fleet Bearer token atomically (mode 0600, bounded to MAX_CACHE entries)."""
    fid = (fleet_id or "").strip()
    if not fid:
        raise ValueError("fleet_id must not be empty.")
    tok, path = (token or "").strip() or secrets.token_hex(32), resolve_token_file_path(token_file)
    with _TOKEN_FILE_LOCK:
        tokens = read_token_map(path)
        tokens.pop(fid, None)
        tokens[fid] = tok
        while len(tokens) > MAX_CACHE:
            tokens.popitem(last=False)
        write_secure_json(path, {"version": 1, "updated_at": utc_now_iso(strip_microseconds=True), "tokens": dict(tokens)})
    return tok


def unregister_fleet_token(fleet_id: str, *, token_file: Optional[Union[str, Path]] = None) -> bool:
    """Remove a persisted per-fleet Bearer token from the 0600 token registry."""
    fid, path = (fleet_id or "").strip(), resolve_token_file_path(token_file)
    with _TOKEN_FILE_LOCK:
        tokens = read_token_map(path) if fid and path.is_file() else OrderedDict()
        if not fid or fid not in tokens:
            return False
        tokens.pop(fid, None)
        write_secure_json(path, {"version": 1, "updated_at": utc_now_iso(strip_microseconds=True), "tokens": dict(tokens)})
    return True


def discover_active_broker(
    broker_file: Optional[Union[str, Path]] = None,
    *,
    verify_health: bool = True,
    timeout: float = 0.5,
    include_operator_token: bool = False,
) -> Optional[Dict[str, Any]]:
    """Discover a live local sidecar or ephemeral Fleet Board broker from broker.json."""
    raw_path = _raw_path(broker_file, "AGYIS_FLEET_BROKER_FILE", resolve_fleet_data_dir() / "broker.json")
    try:
        if raw_path.is_symlink():
            return None
        st = os.lstat(raw_path)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_size > 65536:
            return None
        fd = os.open(raw_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode) or fst.st_size > 65536:
                return None
            with os.fdopen(fd, "r", encoding="utf-8") as fh:
                fd = -1
                raw_text = fh.read(65537)
        finally:
            if fd >= 0:
                os.close(fd)
        if len(raw_text) > 65536:
            return None
        data = json.loads(raw_text)
        if not isinstance(data, dict):
            return None
        raw_port, raw_pid = data.get("port"), data.get("pid")
        if isinstance(raw_port, bool) or isinstance(raw_pid, bool):
            return None
        host, port, pid = str(data.get("host") or "").strip(), int(raw_port or 0), int(raw_pid or 0)
        path = raw_path.resolve()
    except (OSError, AttributeError, TypeError, ValueError, OverflowError, RuntimeError, json.JSONDecodeError):
        return None
    if host != LOOPBACK_HOST or not (1 <= port <= 65535) or pid <= 0:
        return None
    if not is_pid_alive(pid):
        return None
    if verify_health:
        conn: Optional[http.client.HTTPConnection] = None
        try:
            conn = http.client.HTTPConnection(LOOPBACK_HOST, port, timeout=max(0.05, float(timeout)))
            conn.request("GET", "/health")
            resp = conn.getresponse()
            h = json.loads(resp.read(4096).decode("utf-8"))
            if resp.status != 200 or not isinstance(h, dict) or not h.get("ok") or int(h.get("port") or 0) != port:
                return None
        except (OSError, http.client.HTTPException, ValueError, json.JSONDecodeError):
            return None
        finally:
            if conn is not None:
                conn.close()
    info: Dict[str, Any] = {
        "pid": pid,
        "host": LOOPBACK_HOST,
        "port": port,
        "started_at": str(data.get("started_at") or ""),
        "mode": str(data.get("mode") or "sidecar"),
        "url": f"http://{LOOPBACK_HOST}:{port}",
        "broker_file": str(path),
    }
    if include_operator_token:
        info["operator_token"] = str(data.get("operator_token") or "").strip()
    return info


def _parse_loopback_url(raw_url: str, *, default_base_path: str = "/api/board") -> Tuple[str, int, str]:
    """Validate strict credential-free `http://` loopback URL and normalize base path."""
    raw = str(raw_url or "").strip()
    if not raw or any(ch.isspace() or ord(ch) < 32 for ch in raw):
        raise ValueError(f"Invalid loopback board URL: {raw_url!r}")
    try:
        parsed = urlparse(raw)
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"Invalid loopback board URL: {raw_url!r}") from exc
    host = (parsed.hostname or "").strip().lower()
    if parsed.scheme != "http" or parsed.username is not None or parsed.password is not None:
        raise ValueError(f"Board URL must be credential-free http:// loopback URL, got {raw_url!r}")
    if host not in ALLOWED_LOOPBACK_HOSTS:
        raise ValueError(f"Board URL host must be loopback (127.0.0.1/localhost/::1), got {host!r}")
    if parsed.query or parsed.fragment or parsed.params:
        raise ValueError(f"Board URL must not include query/fragment parameters: {raw_url!r}")
    eff_port = 80 if port is None else int(port)
    if not (1 <= eff_port <= 65535):
        raise ValueError(f"Board URL port out of range: {eff_port}")
    raw_path = (parsed.path or "").rstrip("/")
    if not raw_path or raw_path == "/api":
        base_path = default_base_path
    elif raw_path.endswith(default_base_path):
        base_path = raw_path
    else:
        base_path = raw_path
    return host, eff_port, base_path


def _parse_loopback_board_url(board_url: str) -> Tuple[str, int, str]:
    """Validate strict credential-free `http://` loopback board URL and normalize `/api/board` base path."""
    return _parse_loopback_url(board_url, default_base_path="/api/board")


def resolve_remote_board_env(
    env: Optional[Mapping[str, str]] = None,
    *,
    fleet_id: str = "",
    descriptor_path: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, str]]:
    """Detect remote SSH `-R` worker board env or scoped `0600` descriptor (#203)."""
    src = os.environ if env is None else env
    url = str(src.get("AGYIS_FLEET_BOARD_URL") or "").strip()
    tok = str(src.get("AGYIS_FLEET_TOKEN") or "").strip()
    if url and tok:
        try:
            _parse_loopback_board_url(url)
        except ValueError:
            return None
        return {
            "board_url": url.rstrip("/"),
            "token": tok,
            "fleet_id": str(src.get("AGYIS_FLEET_ID") or "").strip(),
            "worker": str(src.get("AGYIS_FLEET_WORKER") or "").strip(),
        }
    override = str(src.get("AGYIS_FLEET_REMOTE_DESCRIPTOR") or "").strip()
    target = Path(descriptor_path) if descriptor_path is not None else (Path(override) if override else resolve_fleet_data_dir() / "remote_board.json")
    if not target.is_file():
        return None
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    d_url, d_tok, d_fid = str(raw.get("board_url") or "").strip(), str(raw.get("token") or "").strip(), str(raw.get("fleet_id") or "").strip()
    if not d_url or not d_tok or not d_fid:
        return None
    try:
        _parse_loopback_board_url(d_url)
    except ValueError:
        return None
    expected_fid = (fleet_id or str(src.get("AGYIS_FLEET_ID") or "")).strip()
    if expected_fid and d_fid != expected_fid:
        return None
    if exp_raw := str(raw.get("expires_at") or "").strip():
        from datetime import datetime, timezone

        try:
            exp_dt = datetime.fromisoformat(exp_raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        if datetime.now(timezone.utc) >= (exp_dt.replace(tzinfo=timezone.utc) if exp_dt.tzinfo is None else exp_dt):
            return None
    return {"board_url": d_url.rstrip("/"), "token": d_tok, "fleet_id": d_fid, "worker": str(raw.get("worker") or src.get("AGYIS_FLEET_WORKER") or "").strip(), "source": "descriptor"}


def _request_loopback_json(
    base_url: str,
    token: str,
    method: str,
    endpoint: str,
    *,
    base_default: str = "/api/board",
    query: Optional[Mapping[str, str]] = None,
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 5.0,
    error_prefix: str = "Board HTTP request failed",
) -> Dict[str, Any]:
    host, port, base_path = _parse_loopback_url(base_url, default_base_path=base_default)
    tok = str(token or "").strip()
    if not tok:
        raise ValueError("Bearer token must not be empty.")
    path = f"{base_path}/{endpoint.lstrip('/')}"
    if query:
        qs = urlencode([(k, v) for k, v in query.items() if v != ""])
        if qs:
            path = f"{path}?{qs}"
    headers: Dict[str, str] = {"Authorization": f"Bearer {tok}", "Accept": "application/json"}
    body_bytes: Optional[bytes] = None
    if payload is not None:
        body_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
        headers["Content-Length"] = str(len(body_bytes))
    conn: Optional[http.client.HTTPConnection] = None
    try:
        conn = http.client.HTTPConnection(host, port, timeout=max(0.05, float(timeout)))
        conn.request(method, path, body=body_bytes, headers=headers)
        resp = conn.getresponse()
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            return {"ok": False, "http_status": resp.status, "error": f"Response exceeded {MAX_RESPONSE_BYTES} byte limit"}
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return {"ok": False, "http_status": resp.status, "error": f"Invalid JSON response: {exc}"}
        if not isinstance(parsed, dict):
            return {"ok": False, "http_status": resp.status, "error": "Unexpected non-object JSON response"}
        if resp.status >= 400:
            parsed["ok"] = False
            parsed.setdefault("error", f"HTTP {resp.status}")
            parsed["http_status"] = resp.status
            return parsed
        parsed.setdefault("ok", True)
        return parsed
    except (OSError, http.client.HTTPException) as exc:
        if isinstance(exc, ConnectionRefusedError) or getattr(exc, "errno", None) in (111, errno.ECONNREFUSED):
            return {
                "ok": False,
                "error_code": "connection_refused",
                "error": (
                    f"{error_prefix}: {exc} "
                    "(loopback Fleet Board is not listening; start or restart the sidecar via "
                    "'agyis fleet board' or verify broker.json via 'agyis fleet status')"
                ),
            }
        return {"ok": False, "error": f"{error_prefix}: {exc}"}
    finally:
        if conn is not None:
            conn.close()


def _request_board_json(
    board_url: str,
    token: str,
    method: str,
    endpoint: str,
    *,
    query: Optional[Mapping[str, str]] = None,
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    return _request_loopback_json(
        board_url, token, method, endpoint,
        base_default="/api/board", query=query, payload=payload, timeout=timeout,
        error_prefix="Board HTTP request failed",
    )


def remote_board_post(
    board_url: str,
    token: str,
    *,
    text: str,
    fleet_id: str = "",
    agent: str = "worker",
    channel: str = "main",
    kind: Optional[str] = None,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """POST a Fleet Board message over loopback HTTP with Bearer auth."""
    body: Dict[str, Any] = {
        "text": str(text),
        "agent": str(agent or "worker").strip() or "worker",
        "channel": str(channel or "main").strip() or "main",
    }
    if fleet_id and str(fleet_id).strip():
        body["fleet_id"] = str(fleet_id).strip()
    if kind is not None and str(kind).strip():
        body["kind"] = str(kind).strip()
    return _request_board_json(board_url, token, "POST", "post", payload=body, timeout=timeout)


def remote_board_read(
    board_url: str,
    token: str,
    *,
    fleet_id: str = "",
    since: Optional[int] = None,
    seqs: Optional[Sequence[int]] = None,
    channel: Optional[str] = None,
    limit: int = 50,
    status: bool = False,
    agent: str = "",
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """GET paginated messages or compact status table (`status=True`) over loopback HTTP."""
    q: Dict[str, str] = {}
    if fleet_id and str(fleet_id).strip():
        q["fleet_id"] = str(fleet_id).strip()
    if (eff_agent := str(agent or "").strip()):
        q["agent"] = eff_agent
    if status:
        q["status"] = "1"
    else:
        if since is not None:
            q["since"] = str(int(since))
        if seqs:
            clean = [str(int(s)) for s in seqs if int(s) > 0]
            if clean:
                q["seqs"] = ",".join(clean)
        if channel and str(channel).strip():
            q["channel"] = str(channel).strip()
        if limit is not None:
            q["limit"] = str(int(limit))
    return _request_board_json(board_url, token, "GET", "read", query=q, timeout=timeout)


def remote_board_activity(
    board_url: str,
    token: str,
    *,
    fleet_id: str = "",
    member: str,
    state: Optional[str] = None,
    activity: Optional[str] = None,
    steps: Optional[int] = None,
    tokens_used: Optional[int] = None,
    conversation_id: Optional[str] = None,
    model: Optional[str] = None,
    metadata_patch: Optional[Dict[str, Any]] = None,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """POST live worker activity heartbeat to `/api/board/activity` with Bearer auth."""
    body: Dict[str, Any] = {"member": str(member).strip()}
    if fleet_id and str(fleet_id).strip():
        body["fleet_id"] = str(fleet_id).strip()
    for key, val in (
        ("state", state),
        ("activity", activity),
        ("steps", steps),
        ("tokens_used", tokens_used),
        ("conversation_id", conversation_id),
        ("model", model),
        ("metadata_patch", metadata_patch),
    ):
        if val is not None:
            body[key] = val
    return _request_board_json(board_url, token, "POST", "activity", payload=body, timeout=timeout)


def notify_broker_wake(
    broker_url: str,
    token: str,
    *,
    fleet_id: str,
    message: Mapping[str, Any],
    timeout: float = 2.0,
) -> Dict[str, Any]:
    """Forward a coordinator wakeup notification to local sidecar `POST /api/board/wake`."""
    body = {"fleet_id": str(fleet_id or "").strip(), "message": dict(message)}
    return _request_board_json(broker_url, token, "POST", "wake", payload=body, timeout=timeout)


def remote_crosstalk_threads(
    broker_url: str,
    operator_token: str,
    *,
    query: str = "",
    limit: int = 25,
    surface: str = "all",
    include_archived: bool = False,
    timeout: float = 10.0,
) -> Dict[str, Any]:
    """GET live Antigravity conversation threads via sidecar `GET /api/crosstalk/threads`."""
    q: Dict[str, str] = {"limit": str(max(1, min(100, int(limit))))}
    if query and str(query).strip():
        q["query"] = str(query).strip()
    if surface and str(surface).strip():
        q["surface"] = str(surface).strip().lower()
    if include_archived:
        q["include_archived"] = "1"
    return _request_loopback_json(
        broker_url, operator_token, "GET", "threads",
        base_default="/api/crosstalk", query=q, timeout=timeout,
        error_prefix="Crosstalk HTTP request failed",
    )


def remote_crosstalk_send(
    broker_url: str,
    operator_token: str,
    *,
    target_cid: str,
    message: str,
    title: str = "",
    caller_cid: str = "",
    intent: str = "fleet_send",
    hop: int = 1,
    max_hops: int = 2,
    from_project: str = "",
    artifacts: Optional[Sequence[str]] = None,
    dry_run: bool = False,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """POST a sanitized steering message via sidecar `POST /api/crosstalk/send`."""
    body: Dict[str, Any] = {
        "target_cid": str(target_cid or "").strip(),
        "message": str(message),
        "intent": str(intent or "fleet_send").strip() or "fleet_send",
        "hop": int(hop),
        "max_hops": int(max_hops),
        "dry_run": bool(dry_run),
    }
    if title and str(title).strip():
        body["title"] = str(title).strip()
    if caller_cid and str(caller_cid).strip():
        body["caller_cid"] = str(caller_cid).strip()
    if from_project and str(from_project).strip():
        body["from_project"] = str(from_project).strip()
    if artifacts is not None:
        body["artifacts"] = [str(a).strip() for a in artifacts if str(a).strip()]
    return _request_loopback_json(
        broker_url, operator_token, "POST", "send",
        base_default="/api/crosstalk", payload=body, timeout=timeout,
        error_prefix="Crosstalk HTTP request failed",
    )


def remote_crosstalk_swarms(
    broker_url: str,
    operator_token: str,
    *,
    cid: str = "",
    active_only: bool = False,
    limit: int = 16,
    timeout: float = 10.0,
) -> Dict[str, Any]:
    """GET live Desktop/CLI native sub-swarms via sidecar `GET /api/crosstalk/swarms`."""
    q: Dict[str, str] = {"limit": str(max(1, min(64, int(limit))))}
    if cid and str(cid).strip():
        q["cid"] = str(cid).strip()
    if active_only:
        q["active_only"] = "1"
    return _request_loopback_json(
        broker_url, operator_token, "GET", "swarms",
        base_default="/api/crosstalk", query=q, timeout=timeout,
        error_prefix="Crosstalk HTTP request failed",
    )


def remote_crosstalk_create(
    broker_url: str,
    operator_token: str,
    *,
    prompt: str,
    title: str = "Fleet Dispatch",
    project_id: str = "",
    model: str = "",
    tags: Optional[Sequence[str]] = None,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """POST a visible conversation creation request via sidecar `POST /api/crosstalk/create`."""
    body: Dict[str, Any] = {
        "prompt": str(prompt),
        "title": str(title or "Fleet Dispatch").strip() or "Fleet Dispatch",
    }
    if project_id and str(project_id).strip():
        body["project_id"] = str(project_id).strip()
    if model and str(model).strip():
        body["model"] = str(model).strip()
    if tags is not None:
        body["tags"] = [str(t).strip() for t in tags if str(t).strip()]
    return _request_loopback_json(
        broker_url, operator_token, "POST", "create",
        base_default="/api/crosstalk", payload=body, timeout=timeout,
        error_prefix="Crosstalk HTTP request failed",
    )


__all__ = [
    "ALLOWED_LOOPBACK_HOSTS",
    "LOOPBACK_HOST",
    "MAX_CACHE",
    "MAX_RESPONSE_BYTES",
    "discover_active_broker",
    "notify_broker_wake",
    "read_token_map",
    "register_fleet_token",
    "remote_board_activity",
    "remote_board_post",
    "remote_board_read",
    "remote_crosstalk_create",
    "remote_crosstalk_send",
    "remote_crosstalk_swarms",
    "remote_crosstalk_threads",
    "resolve_broker_file_path",
    "resolve_fleet_data_dir",
    "resolve_nodes_snapshot_path",
    "resolve_remote_board_env",
    "resolve_token_file_path",
    "unregister_fleet_token",
    "write_secure_json",
]
