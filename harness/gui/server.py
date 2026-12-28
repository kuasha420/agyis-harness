# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Dynamic Trajectory HTTP Server (ADR-014 / PSL-INV-007).
Serves live conversation trajectory data and recent conversation lists over HTTP
for offline/headless trajectory playback and external browser inspection.

Note (D1-MIN-01): Port 40624 HTTP server is reserved for offline/headless playback only;
the live in-situ Electron HUD connects to ConnectRPC port 40623 directly.
"""

from __future__ import annotations

from collections import OrderedDict
import http.server
import importlib.resources
import json
import logging
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from typing import Any, Dict, Optional, Tuple
import urllib.error
import urllib.parse
import urllib.request

from harness import __version__
from harness.gui.trajectory_catalog import build_hud_runtime_payload
from harness.gui.trajectory_hud import (
    get_recent_conversations,
    load_conversation_trajectory,
)
from harness.gui.watchtower_data import (
    load_fleet_and_dag_snapshot,
    load_mcp_pruning_telemetry,
    load_obligation_coverage,
    load_policy_and_automations,
    load_re_overlay_snapshot,
)
from harness.runtime.feature_flags import is_feature_enabled
from harness.trajectory.transcript_reader import find_transcript_path
from harness.utils.context import get_active_brain_dir
from harness.utils.state import get_state_dir
from harness.watchtower.engine import get_default_engine
from harness.watchtower.fleet_cloud import (
    load_fleet_board_summary,
    load_fleet_nodes_snapshot,
    load_live_board_http_url,
    load_local_subswarms_summary,
    resolve_fleet_nodes_path,
)

DEFAULT_TRAJECTORY_PORT = 40624
DEFAULT_HOST = "127.0.0.1"

logger = logging.getLogger("harness.gui.server")

# Bounded, thread-safe trajectory cache:
# cache_key -> (mtime_ns, size, sibling_mtime_ns, sibling_size, trajectory_data)
_MAX_TRAJECTORY_CACHE_SIZE = 32
_MAX_TRAJECTORY_CACHE_BYTES = 64 * 1024 * 1024
_TRAJECTORY_CACHE_LOCK = threading.Lock()
_TRAJECTORY_CACHE: "OrderedDict[str, Tuple[int, int, int, int, Dict[str, Any]]]" = OrderedDict()

_ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_ALLOWED_PLAYBACK_ASSETS = frozenset({
    "hud_styles.css",
    "hud_theme.js",
    "hud_utils.js",
    "hud_header.js",
    "hud_context_bar.js",
    "hud_timeline.js",
    "hud_inspector.js",
    "hud_deck.js",
    "hud_stream.js",
    "hud_rpc.js",
    "hud_fleet.js",
    "playback_boot.js",
    "watchtower_v2.js",
    "watchtower_v2.css",
})
_ASSET_MIME_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".html": "text/html; charset=utf-8",
}


def _load_playback_asset_bytes(asset_name: str) -> bytes:
    """Loads an allowlisted static asset from harness.gui.assets via importlib.resources."""
    return importlib.resources.files("harness.gui.assets").joinpath(asset_name).read_bytes()


def _is_allowed_origin(origin: str) -> bool:
    """Returns True only for localhost, 127.0.0.1, [::1], vscode-file://, or file:// origins."""
    if not origin:
        return False
    try:
        parsed = urllib.parse.urlparse(origin)
    except ValueError:
        return False
    scheme = (parsed.scheme or "").lower()
    if scheme in ("vscode-file", "file"):
        return True
    if scheme in ("http", "https"):
        host = (parsed.hostname or "").lower()
        return host in _ALLOWED_LOOPBACK_HOSTS
    return False


def _resolve_brain_dir(brain_dir: Optional[Path] = None) -> Path:
    """Resolves active brain directory using canonical Antigravity/Gemini/Agyis env vars."""
    if brain_dir is not None:
        return Path(brain_dir)
    for key in ("ANTIGRAVITY_BRAIN_DIR", "ANTIGRAVITY_APP_DATA_DIR", "GEMINI_BRAIN_DIR"):
        if (os.environ.get(key) or "").strip():
            return get_active_brain_dir(None)
    env_agyis = (os.environ.get("AGYIS_BRAIN_DIR") or "").strip()
    if env_agyis:
        return Path(env_agyis)
    return get_active_brain_dir(None)


def _validate_convo_id(convo_id: str, base_brain: Path) -> str:
    """Validates decoded conversation ID against directory traversal outside base_brain."""
    cleaned = convo_id.strip()
    if (
        not cleaned
        or cleaned in (".", "..")
        or "/" in cleaned
        or "\\" in cleaned
        or "\x00" in cleaned
        or ".." in cleaned
    ):
        raise ValueError(f"Invalid conversation id: {convo_id!r}")
    resolved_base = base_brain.resolve()
    resolved_target = (resolved_base / cleaned).resolve()
    if resolved_target == resolved_base or not resolved_target.is_relative_to(resolved_base):
        raise ValueError(f"Conversation path escapes brain directory: {convo_id!r}")
    return cleaned


def get_cached_trajectory(
    convo_id: str,
    brain_dir: Optional[Path] = None,
    parent_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Loads trajectory using thread-safe, bounded mtime/size caching (ADR-014 / PSL-INV-007)."""
    base_brain = _resolve_brain_dir(brain_dir)
    clean_id = _validate_convo_id(convo_id, base_brain)
    clean_parent: Optional[str] = None
    if parent_id is not None and parent_id.strip():
        clean_parent = _validate_convo_id(parent_id, base_brain)

    transcript_path, _ = find_transcript_path(clean_id, brain_dir=base_brain)
    if transcript_path is None:
        convo_dir = base_brain / clean_id
        transcript_path = convo_dir / ".system_generated" / "logs" / "transcript.jsonl"
        if not transcript_path.is_file():
            transcript_path = convo_dir / "transcript.jsonl"

    full_path = transcript_path.with_name("transcript_full.jsonl")
    compact_path = transcript_path.with_name("transcript.jsonl")

    t_path_str = str(transcript_path)
    cache_key = t_path_str if not clean_parent else f"{t_path_str}::parent={clean_parent}"
    if transcript_path.is_file():
        try:
            st = os.stat(transcript_path)
            sibling = compact_path if transcript_path.name == "transcript_full.jsonl" else full_path
            sib_st = os.stat(sibling) if sibling.is_file() else None
            s_mtime = sib_st.st_mtime_ns if sib_st else 0
            s_size = sib_st.st_size if sib_st else 0
            with _TRAJECTORY_CACHE_LOCK:
                cached = _TRAJECTORY_CACHE.get(cache_key)
                if cached is not None:
                    c_mtime, c_size, c_smtime, c_ssize, cached_data = cached
                    if (
                        c_mtime == st.st_mtime_ns
                        and c_size == st.st_size
                        and c_smtime == s_mtime
                        and c_ssize == s_size
                    ):
                        _TRAJECTORY_CACHE.move_to_end(cache_key)
                        return cached_data

            data = load_conversation_trajectory(clean_id, brain_dir=base_brain, parent_id=clean_parent)
            with _TRAJECTORY_CACHE_LOCK:
                _TRAJECTORY_CACHE[cache_key] = (st.st_mtime_ns, st.st_size, s_mtime, s_size, data)
                _TRAJECTORY_CACHE.move_to_end(cache_key)
                while len(_TRAJECTORY_CACHE) > _MAX_TRAJECTORY_CACHE_SIZE or (
                    len(_TRAJECTORY_CACHE) > 1
                    and sum(max(entry[1], entry[3], 1024) * 3 for entry in _TRAJECTORY_CACHE.values()) > _MAX_TRAJECTORY_CACHE_BYTES
                ):
                    _TRAJECTORY_CACHE.popitem(last=False)
            return data
        except OSError:
            pass

    return load_conversation_trajectory(clean_id, brain_dir=base_brain, parent_id=clean_parent)


class TrajectoryRequestHandler(http.server.BaseHTTPRequestHandler):
    """HTTP request handler providing restricted-origin trajectory endpoints."""

    brain_dir: Optional[Path] = None
    workspace_root: Optional[Path] = None
    state_dir: Optional[Path] = None
    watchtower_engine: Any = None

    def address_string(self) -> str:
        """Avoid reverse DNS lookup on loopback request handling."""
        return str(self.client_address[0])

    def log_message(self, format: str, *args: Any) -> None:
        """Suppress standard stderr request noise."""
        pass

    def _request_origin(self) -> str:
        return (self.headers.get("Origin") or "").strip() if self.headers else ""

    def _send_cors_headers(self) -> None:
        origin = self._request_origin()
        self.send_header("Vary", "Origin")
        if _is_allowed_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _reject_disallowed_origin(self) -> bool:
        origin = self._request_origin()
        if origin and not _is_allowed_origin(origin):
            self._write_json(403, {"error": "Origin not allowed"})
            return True
        if self.headers:
            fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if fetch_site == "cross-site":
                self._write_json(403, {"error": "Cross-site request blocked"})
                return True
            parsed_path = urllib.parse.urlparse(self.path).path
            if not origin and parsed_path.startswith("/api/"):
                referer = (self.headers.get("Referer") or "").strip()
                if referer and not _is_allowed_origin(referer):
                    self._write_json(403, {"error": "Referer origin not allowed"})
                    return True
        return False

    def _reject_readonly_method(self) -> None:
        self._write_json(405, {"error": "Watchtower v2 is read-only"})

    def do_POST(self) -> None:
        self._reject_readonly_method()

    def do_PUT(self) -> None:
        self._reject_readonly_method()

    def do_DELETE(self) -> None:
        self._reject_readonly_method()

    def do_PATCH(self) -> None:
        self._reject_readonly_method()

    def do_OPTIONS(self) -> None:
        origin = self._request_origin()
        if origin and not _is_allowed_origin(origin):
            self.send_response(403)
            self.send_header("Vary", "Origin")
            self.end_headers()
            return
        if self.headers and (self.headers.get("Sec-Fetch-Site") or "").strip().lower() == "cross-site":
            self.send_response(403)
            self.send_header("Vary", "Origin")
            self.end_headers()
            return
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def _handle_watchtower_route(self, path: str, query: Dict[str, list[str]]) -> bool:
        """Handles /watchtower and /api/watchtower/* read-only routes (gated by watchtower_v2 flag)."""
        if path not in ("/watchtower", "/watchtower/") and not path.startswith("/api/watchtower/"):
            return False
        ws_root = self.workspace_root
        try:
            wt_on = is_feature_enabled("watchtower_v2", workspace_root=ws_root)
        except ValueError as exc:
            self._write_json(500, {"error": f"Feature flag configuration error: {exc}"})
            return True
        if not wt_on:
            self._write_json(503, {"error": "Feature flag 'watchtower_v2' is disabled"})
            return True

        if path in ("/watchtower", "/watchtower/"):
            try:
                html_text = _load_playback_asset_bytes("watchtower_shell.html").decode("utf-8")
                rendered = html_text.replace("__AGYIS_VERSION__", __version__).replace(
                    'id="wt-version" class="wt-badge wt-badge-dim">v2.2</span>',
                    f'id="wt-version" class="wt-badge wt-badge-dim">v{__version__}</span>',
                    1,
                )
                self._write_bytes(200, _ASSET_MIME_TYPES[".html"], rendered.encode("utf-8"))
            except (FileNotFoundError, OSError) as exc:
                self._write_json(404, {"error": str(exc), "path": path})
            return True

        cid = (query.get("cid") or [""])[0].strip() or None
        if path == "/api/watchtower/summary":
            base_brain = _resolve_brain_dir(self.brain_dir)
            convos = get_recent_conversations(brain_dir=base_brain, limit=50)
            re_snap = load_re_overlay_snapshot(ws_root, limit=1)
            mcp_snap = load_mcp_pruning_telemetry(self.state_dir, cid=cid)
            ob_snap = load_obligation_coverage(ws_root)
            fleet_snap = load_fleet_and_dag_snapshot(ws_root, brain_dir=base_brain, cid=cid)
            eff_state = self.state_dir if self.state_dir is not None else get_state_dir()
            home_override = self.state_dir.parent if self.state_dir is not None else None
            board_sum = load_fleet_board_summary(home_dir=home_override, home_dir_is_explicit=self.state_dir is not None)
            board_http_url = load_live_board_http_url(home_dir=home_override, home_dir_is_explicit=self.state_dir is not None)
            sub_roots = [base_brain.parent] if self.brain_dir is not None else None
            sub_sum = load_local_subswarms_summary(
                app_data_roots=sub_roots,
                home_dir=home_override,
                home_dir_is_explicit=self.state_dir is not None,
            )
            nodes_path = resolve_fleet_nodes_path(eff_state, state_dir_is_explicit=self.state_dir is not None)
            nodes_ok, nodes_snap = load_fleet_nodes_snapshot(nodes_path, now_ts=time.time(), home_dir=home_override)
            nodes_list = nodes_snap.get("nodes") or [] if nodes_ok else []
            reach_nodes = sum(1 for n in nodes_list if isinstance(n, dict) and n.get("reachable"))
            self._write_json(200, {
                "status": "ok",
                "version": __version__,
                "feature_flags": {
                    "watchtower_v2": True,
                    "interactive_cockpit_mcp": is_feature_enabled("interactive_cockpit_mcp", workspace_root=ws_root),
                },
                "conversations_count": len(convos),
                "re_counts": re_snap["counts"],
                "mcp_savings": {
                    "saved_bytes": mcp_snap["saved_bytes"],
                    "saved_pct": mcp_snap["saved_pct"],
                    "est_tokens_saved": mcp_snap["est_tokens_saved"],
                    "spills_prevented": mcp_snap["spills_prevented"],
                },
                "obligation_coverage": {
                    "total": ob_snap["total_obligations"],
                    "verified": ob_snap["verified"],
                    "coverage_pct": ob_snap["coverage_pct"],
                },
                "fleet_active_count": fleet_snap["active_count"],
                "fleet_board_summary": {
                    "available": bool(board_sum["available"] or sub_sum["available"] or nodes_ok),
                    "active_fleets": board_sum["active_fleets"],
                    "total_fleets": board_sum["total_fleets"],
                    "working_members": board_sum["working_members"],
                    "total_members": board_sum["total_members"],
                    "latest_fleet_title": board_sum["latest_fleet_title"],
                    "active_subswarms": sub_sum["active_subswarms"],
                    "total_subswarms": sub_sum["total_subswarms"],
                    "active_subworkers": sub_sum["active_subworkers"],
                    "reachable_nodes": reach_nodes,
                    "total_nodes": len(nodes_list),
                    "board_http_url": board_http_url,
                },
            })
            return True
        if path == "/api/watchtower/re-overlay":
            try:
                limit_val = max(1, min(200, int((query.get("limit") or ["100"])[0])))
            except ValueError:
                limit_val = 100
            q_val = (query.get("q") or [""])[0].strip() or None
            self._write_json(200, load_re_overlay_snapshot(ws_root, limit=limit_val, query=q_val))
            return True
        if path == "/api/watchtower/mcp-telemetry":
            self._write_json(200, load_mcp_pruning_telemetry(self.state_dir, cid=cid))
            return True
        if path == "/api/watchtower/fleet":
            base_brain = _resolve_brain_dir(self.brain_dir)
            fleet_snap = load_fleet_and_dag_snapshot(ws_root, brain_dir=base_brain, cid=cid)
            home_override = self.state_dir.parent if self.state_dir is not None else None
            fleet_snap["board_http_url"] = load_live_board_http_url(
                home_dir=home_override, home_dir_is_explicit=self.state_dir is not None,
            )
            self._write_json(200, fleet_snap)
            return True
        if path == "/api/watchtower/obligations":
            self._write_json(200, load_obligation_coverage(ws_root))
            return True
        if path == "/api/watchtower/policy":
            self._write_json(200, load_policy_and_automations(ws_root))
            return True
        self._write_json(404, {"error": "Not Found", "path": path})
        return True

    def _get_watchtower_engine(self) -> Any:
        if self.watchtower_engine is not None:
            return self.watchtower_engine
        return get_default_engine(
            brain_dir=_resolve_brain_dir(self.brain_dir),
            state_dir=self.state_dir,
        )

    def _stream_watchtower_v2(self, query: Dict[str, list[str]]) -> None:
        raw_interval = (query.get("interval") or ["5.0"])[0]
        try:
            interval = float(raw_interval)
            if interval != interval:  # NaN guard
                interval = 5.0
        except (TypeError, ValueError):
            interval = 5.0
        interval = max(0.05, min(30.0, interval))

        max_events: Optional[int] = None
        if "max_events" in query and query["max_events"]:
            try:
                parsed_max = int(query["max_events"][0])
                if parsed_max > 0:
                    max_events = min(1000, parsed_max)
            except (TypeError, ValueError):
                max_events = None

        try:
            engine = self._get_watchtower_engine()
        except Exception as exc:
            logger.warning("Watchtower v2 stream engine unavailable: %s", exc)
            self._write_json(500, {"error": "Watchtower state unavailable"})
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy", "no-referrer")
        self._send_cors_headers()
        self.end_headers()
        self.close_connection = True
        try:
            self.connection.settimeout(10.0)
        except OSError:
            pass

        stop_event = getattr(self.server, "_stop_event", None)
        last_sig: Any = None
        tick = 0
        emitted = 0
        try:
            while True:
                if stop_event is not None and stop_event.is_set():
                    break
                try:
                    state = engine.get_state(force_slow=False)
                except Exception as exc:
                    logger.warning("Watchtower v2 stream state error: %s", exc)
                    break
                macro = state.get("macro") if isinstance(state.get("macro"), dict) else {}
                dispatches = state.get("dispatches") if isinstance(state.get("dispatches"), dict) else {}
                live = state.get("live") if isinstance(state.get("live"), dict) else {}
                items_sig = tuple(
                    (it.get("id"), it.get("tier"), it.get("badge"))
                    for it in (state.get("items") or ())
                    if isinstance(it, dict)
                )
                counts = state.get("counts")
                sig = (
                    state.get("generated_ts"),
                    tuple(sorted(counts.items())) if isinstance(counts, dict) else (),
                    macro.get("tick"),
                    macro.get("updated_ts"),
                    dispatches.get("mode"),
                    dispatches.get("updated_ts"),
                    live.get("latest_git_repo"),
                    items_sig,
                )
                if sig != last_sig or tick % 3 == 0:
                    last_sig = sig
                    payload = json.dumps(state, separators=(",", ":"))
                    frame = f"data: {payload}\n\n".encode("utf-8")
                else:
                    frame = b": keepalive\n\n"
                self.wfile.write(frame)
                self.wfile.flush()
                emitted += 1
                tick += 1
                if max_events is not None and emitted >= max_events:
                    break
                if stop_event is not None:
                    if stop_event.wait(interval):
                        break
                else:
                    time.sleep(interval)
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            return

    def _handle_watchtower_v2_api(self, path: str, query: Dict[str, list[str]]) -> bool:
        """Handles read-only /api/v2/watchtower/{state,pulse,stream} endpoints."""
        if not path.startswith("/api/v2/watchtower/"):
            return False
        try:
            wt_on = is_feature_enabled("watchtower_v2", workspace_root=self.workspace_root)
        except ValueError as exc:
            self._write_json(500, {"error": f"Feature flag configuration error: {exc}"})
            return True
        if not wt_on:
            self._write_json(503, {"error": "Feature flag 'watchtower_v2' is disabled"})
            return True

        if path == "/api/v2/watchtower/state":
            raw_refresh = ((query.get("refresh") or [""])[0]).strip().lower()
            force = raw_refresh in ("1", "true", "yes")
            try:
                self._write_json(200, self._get_watchtower_engine().get_state(force_slow=force))
            except Exception as exc:
                logger.warning("Watchtower v2 state unavailable: %s", exc)
                self._write_json(500, {"error": "Watchtower state unavailable"})
            return True
        if path == "/api/v2/watchtower/pulse":
            try:
                self._write_json(200, self._get_watchtower_engine().get_pulse())
            except Exception as exc:
                logger.warning("Watchtower v2 pulse unavailable: %s", exc)
                self._write_json(500, {"error": "Watchtower state unavailable"})
            return True
        if path == "/api/v2/watchtower/stream":
            self._stream_watchtower_v2(query)
            return True
        self._write_json(404, {"error": "Not Found", "path": path})
        return True

    def do_GET(self) -> None:
        if self._reject_disallowed_origin():
            return

        parsed_url = urllib.parse.urlparse(self.path)
        path = parsed_url.path
        query = urllib.parse.parse_qs(parsed_url.query)

        if path in ("/", "/index.html"):
            try:
                html_text = _load_playback_asset_bytes("playback_shell.html").decode("utf-8")
                safe_json = json.dumps(build_hud_runtime_payload()).replace("</", "<\\/")
                rendered = html_text.replace(
                    "<!-- __AGYIS_HUD_PAYLOAD__ -->",
                    f"<script>window.__AGYIS_HUD_PAYLOAD__ = {safe_json};</script>",
                    1,
                )
                self._write_bytes(200, _ASSET_MIME_TYPES[".html"], rendered.encode("utf-8"))
            except (FileNotFoundError, OSError) as exc:
                self._write_json(500, {"error": str(exc)})
            return

        if self._handle_watchtower_route(path, query):
            return

        if self._handle_watchtower_v2_api(path, query):
            return

        if path.startswith("/assets/"):
            asset_name = urllib.parse.unquote(path[len("/assets/"):])
            if asset_name not in _ALLOWED_PLAYBACK_ASSETS:
                self._write_json(404, {"error": "Not Found", "path": path})
                return
            mime = _ASSET_MIME_TYPES.get(Path(asset_name).suffix, "application/octet-stream")
            try:
                body = _load_playback_asset_bytes(asset_name)
                self._write_bytes(200, mime, body)
            except (FileNotFoundError, OSError) as exc:
                self._write_json(404, {"error": str(exc), "path": path})
            return

        if path == "/health":
            payload = {"status": "ok", "port": self.server.server_port}
            self._write_json(200, payload)
            return

        if path == "/api/trajectory" or path.startswith("/api/trajectory/"):
            convo_id = ""
            if path.startswith("/api/trajectory/"):
                raw_suffix = path[len("/api/trajectory/"):]
                if raw_suffix.endswith("/") and raw_suffix.count("/") == 1:
                    raw_suffix = raw_suffix[:-1]
                convo_id = urllib.parse.unquote(raw_suffix).strip()
            if not convo_id:
                convo_ids = query.get("id") or query.get("conversation_id")
                if convo_ids and convo_ids[0].strip():
                    convo_id = urllib.parse.unquote(convo_ids[0]).strip()

            if not convo_id:
                self._write_json(400, {"error": "Missing required query or path parameter: id"})
                return

            parent_ids = query.get("parent_id")
            parent_id = urllib.parse.unquote(parent_ids[0]).strip() if (parent_ids and parent_ids[0].strip()) else None

            base_brain = _resolve_brain_dir(self.brain_dir)
            try:
                _validate_convo_id(convo_id, base_brain)
                if parent_id is not None:
                    _validate_convo_id(parent_id, base_brain)
            except ValueError as exc:
                self._write_json(400, {"error": str(exc)})
                return

            try:
                data = get_cached_trajectory(
                    convo_id,
                    brain_dir=base_brain,
                    parent_id=parent_id,
                )
                self._write_json(200, data)
            except ValueError as exc:
                self._write_json(400, {"error": str(exc), "convo_id": convo_id})
            except Exception as exc:
                self._write_json(500, {"error": str(exc), "convo_id": convo_id})
            return

        if path == "/api/conversations":
            limit_val = 30
            if "limit" in query:
                try:
                    limit_val = max(1, min(500, int(query["limit"][0])))
                except (ValueError, IndexError):
                    limit_val = 30

            try:
                base_brain = _resolve_brain_dir(self.brain_dir)
                convos = get_recent_conversations(brain_dir=base_brain, limit=limit_val)
                self._write_json(200, {"conversations": convos, "count": len(convos)})
            except Exception as exc:
                self._write_json(500, {"error": str(exc)})
            return

        self._write_json(404, {"error": "Not Found", "path": path})

    def _write_bytes(self, status_code: int, content_type: str, body: bytes) -> None:
        self.send_response(status_code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy", "no-referrer")
        if content_type.startswith("text/html"):
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                "connect-src 'self'; frame-ancestors 'self'",
            )
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def _write_json(self, status_code: int, data: Any) -> None:
        self._write_bytes(status_code, "application/json; charset=utf-8", json.dumps(data).encode("utf-8"))


class TrajectoryServer(http.server.ThreadingHTTPServer):
    """Threading HTTP server configured for trajectory servicing."""
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        RequestHandlerClass: type[TrajectoryRequestHandler] = TrajectoryRequestHandler,
        brain_dir: Optional[Path] = None,
        workspace_root: Optional[Path] = None,
        state_dir: Optional[Path] = None,
        watchtower_engine: Any = None,
    ):
        self.brain_dir = _resolve_brain_dir(brain_dir) if (
            brain_dir is not None
            or any(
                (os.environ.get(k) or "").strip()
                for k in ("ANTIGRAVITY_BRAIN_DIR", "ANTIGRAVITY_APP_DATA_DIR", "GEMINI_BRAIN_DIR", "AGYIS_BRAIN_DIR")
            )
        ) else None
        self.workspace_root = Path(workspace_root) if workspace_root is not None else None
        self.state_dir = Path(state_dir) if state_dir is not None else None
        self.watchtower_engine = watchtower_engine
        self._stop_event = threading.Event()

        class ConfiguredHandler(RequestHandlerClass):
            brain_dir = self.brain_dir
            workspace_root = self.workspace_root
            state_dir = self.state_dir
            watchtower_engine = self.watchtower_engine

        super().__init__(server_address, ConfiguredHandler)

    def server_bind(self) -> None:
        super(http.server.HTTPServer, self).server_bind()
        self.server_name, self.server_port = self.server_address[:2]

    def shutdown(self) -> None:
        self._stop_event.set()
        super().shutdown()

    def server_close(self) -> None:
        self._stop_event.set()
        super().server_close()


def is_server_alive(host: str = DEFAULT_HOST, port: int = DEFAULT_TRAJECTORY_PORT, timeout: float = 0.5) -> bool:
    """Checks if the Trajectory HTTP server is responding to /health."""
    url = f"http://{host}:{port}/health"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("status") == "ok"
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, ValueError):
        pass
    return False


def start_trajectory_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_TRAJECTORY_PORT,
    brain_dir: Optional[Path] = None,
    poll_interval: float = 0.5,
) -> TrajectoryServer:
    """Creates and starts the TrajectoryServer on a background daemon thread."""
    server = TrajectoryServer((host, port), RequestHandlerClass=TrajectoryRequestHandler, brain_dir=brain_dir)
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": poll_interval},
        daemon=True,
        name="AgyisTrajectoryServer",
    )
    thread.start()
    return server


def ensure_trajectory_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_TRAJECTORY_PORT,
    brain_dir: Optional[Path] = None,
) -> Optional[TrajectoryServer]:
    """Ensures that the trajectory server is alive; starts one as detached background process if not."""
    if is_server_alive(host=host, port=port):
        return None

    from harness.utils.pythonpath import with_harness_pythonpath

    cmd = [sys.executable, "-m", "harness.cli", "gui", "--server", "--server-port", str(port)]
    env = with_harness_pythonpath()
    if brain_dir is not None:
        env["ANTIGRAVITY_BRAIN_DIR"] = str(brain_dir)
        env["AGYIS_BRAIN_DIR"] = str(brain_dir)
    try:
        subprocess.Popen(cmd, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
        for _ in range(10):
            time.sleep(0.05)
            if is_server_alive(host=host, port=port):
                return None
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning(f"Failed to spawn detached background trajectory server: {exc}")

    try:
        return start_trajectory_server(host=host, port=port, brain_dir=brain_dir)
    except OSError:
        # May have raced with another process binding the port
        if is_server_alive(host=host, port=port):
            return None
        raise
