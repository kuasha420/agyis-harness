# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Google Antigravity Desktop GUI Telemetry & DevTools Controller (ADR-014 / REA-SPEC-ANTIGRAVITY-GUI-DEVTOOLS-2026-10-17).

Provides zero-dependency introspection and runtime control over Google Antigravity's Electron GUI
via the local Chromium DevTools Protocol (CDP) WebSocket:
- Read active port from ~/.config/Antigravity/DevToolsActivePort
- Query active browser targets via http://127.0.0.1:<port>/json
- Standard-library-only RFC 6455 WebSocket client framing
- Runtime.evaluate injection:
  * Best-effort LocalStorage jetski.developer.customFlagOverrides (enable-trajectory-debug-tools, enable-developer-mode)
  * In-Situ Trajectory Debug HUD & persistent F12 / Ctrl+Shift+T hotkeys
- Non-invasive DevTools inspector URL formatting and status reporting
"""

from __future__ import annotations

import argparse
from contextvars import ContextVar
from dataclasses import dataclass
import importlib.resources
import json
import logging
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional, Union

@dataclass
class _LsEndpointSlot:
    endpoint: Optional[Dict[str, Any]] = None


_logger = logging.getLogger(__name__)
_WAIT_LS_ENDPOINT_SLOT: ContextVar[Optional[_LsEndpointSlot]] = ContextVar("agyis_wait_ls_endpoint_slot", default=None)

from harness.utils import theme

from harness.gui.cdp import (  # noqa: F401
    CDPConnectionError,
    CDPError,
    CDPTargetNotFoundError,
    CDPTimeoutError,
    CDPWebSocketClient,
    DEFAULT_DEVTOOLS_PORT_FILE,
    detect_antigravity_without_cdp,
    find_page_target,
    format_cdp_restart_instructions,
    format_devtools_urls,
    get_cdp_targets,
    get_devtools_active_port,
)
from harness.gui.launcher import install_cdp_launcher  # noqa: F401
from harness.gui.systemd import (  # noqa: F401
    GUI_PATH_UNIT,
    GUI_SERVICE_UNIT,
    _run_gui_systemctl,
    generate_gui_systemd_path_unit,
    generate_gui_systemd_service_unit,
    get_gui_systemd_unit_dir,
    handle_gui_service_command as _systemd_handle_gui_service_command,
)

FLAG_OVERRIDES_KEY = "jetski.developer.customFlagOverrides"
DEFAULT_TARGET_FLAGS = {
    "enable-trajectory-debug-tools": True,
    "enable-developer-mode": True,
}


def _load_gui_asset(name: str) -> str:
    """Loads a GUI JavaScript/CSS asset cleanly from package resources (PSL-INV-011)."""
    return importlib.resources.files("harness.gui.assets").joinpath(name).read_text(encoding="utf-8")


def build_hotkey_script() -> str:
    """
    Loads the JavaScript snippet to listen for F12, Ctrl+Shift+T, and Esc hotkeys
    and directly toggle the In-Situ Trajectory Debug HUD element ('agyis-trajectory-hud').
    """
    return _load_gui_asset("hotkey.js")


def discover_language_server_endpoint(
    timeout: float = 0.25,
    candidate_ports: Optional[List[int]] = None,
    preferred_proto: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Discovers the active ephemeral loopback port and protocol used by Antigravity's
    embedded Go language_server for ConnectRPC service (PSL-SPEC-ANTIGRAVITY-SSOT).
    Probes listening sockets identified from `ss -tlnp` for LanguageServerService,
    prioritizing HTTPS to align with the running Electron webview and --https_server_port 0.
    """
    import re
    import ssl
    import subprocess
    import urllib.error
    import urllib.request

    ports: List[int] = list(candidate_ports or [])
    try:
        out = subprocess.check_output(["ss", "-tlnp"], text=True, stderr=subprocess.DEVNULL)
        for line in out.splitlines():
            if "language_server" in line:
                m = re.search(r"127\.0\.0\.1:(\d+)", line)
                if m:
                    ports.append(int(m.group(1)))
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        _logger.debug("ss port probe skipped: %s", exc)

    if not ports:
        return None

    # Deduplicate while preserving discovery order
    unique_ports = list(dict.fromkeys(ports))

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    # Honor preferred_proto (when http/https) on candidate_ports first; default stays HTTPS-first
    protos = ("http", "https") if (preferred_proto or "").strip().lower() == "http" else ("https", "http")
    for proto in protos:
        ssl_ctx = ctx if proto == "https" else None
        for p in unique_ports:
            for method in ("Heartbeat", "GetCascadeTrajectory"):
                url = f"{proto}://127.0.0.1:{p}/exa.language_server_pb.LanguageServerService/{method}"
                req = urllib.request.Request(
                    url,
                    method="POST",
                    headers={
                        "Content-Type": "application/json",
                        "Connect-Protocol-Version": "1",
                    },
                )
                try:
                    with urllib.request.urlopen(req, timeout=timeout, context=ssl_ctx):
                        return {"port": p, "url": f"{proto}://127.0.0.1:{p}", "proto": proto}
                except urllib.error.HTTPError as err:
                    try:
                        if err.code == 200:
                            return {"port": p, "url": f"{proto}://127.0.0.1:{p}", "proto": proto}
                        if err.code in (400, 401):
                            ctype = (err.headers.get("Content-Type") or "").lower() if err.headers else ""
                            if any(tok in ctype for tok in ("json", "connect", "proto")):
                                return {"port": p, "url": f"{proto}://127.0.0.1:{p}", "proto": proto}
                    finally:
                        err.close()
                except (urllib.error.URLError, OSError, TimeoutError) as exc:
                    _logger.debug("Language server probe on %s failed: %s", url, exc)

    return None


def inject_trajectory_debug(
    client: CDPWebSocketClient,
    flags: Optional[Dict[str, bool]] = None,
    toggle: bool = False,
    open_view: bool = True,
    conversation_id: Optional[str] = None,
    brain_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Injects developer custom flag overrides into localStorage, mounts/toggles
    the In-Situ Trajectory Debug HUD in the Antigravity GUI, and installs hotkey listeners
    (F12, Ctrl+Shift+T, Esc) surviving page reloads (ADR-014 / PSL-INV-007).
    """
    import re
    from harness.gui.server import ensure_trajectory_server
    from harness.gui.trajectory_hud import (
        build_trajectory_hud_script,
        get_recent_conversations,
        load_conversation_trajectory,
    )

    # 0. Ensure background trajectory server daemon is listening (PSL-INV-010)
    try:
        ensure_trajectory_server(brain_dir=brain_dir)
    except OSError as exc:
        _logger.debug("ensure_trajectory_server failed: %s", exc)

    target_flags = flags or DEFAULT_TARGET_FLAGS
    flags_json = json.dumps(target_flags)

    # 1. Resolve active conversation ID and candidate ports from page context
    convo_id = conversation_id
    parent_convo_id: Optional[str] = None
    page_url: Optional[str] = None
    preferred_proto: Optional[str] = None
    candidate_ports: List[int] = []
    try:
        page_url = client.evaluate("window.location.href")
        if isinstance(page_url, str):
            m_sub = re.search(r"[?&]tab=subagent_convo__([a-zA-Z0-9_-]+)", page_url)
            m_focused = re.search(r"[?&]focused=([a-zA-Z0-9_-]+)", page_url)
            m = re.search(r"/c/([^/?#]+)", page_url)
            route_id = m.group(1).split("+")[0] if m else None
            if m_focused:
                route_id = m_focused.group(1)
            if route_id:
                parent_convo_id = route_id
            if m_sub and not convo_id:
                convo_id = m_sub.group(1)
            elif route_id and not convo_id:
                convo_id = route_id
            if page_url.startswith(("http://", "https://")):
                preferred_proto = page_url.split("://", 1)[0]
            m_port = re.search(r"https?://127\.0\.0\.1:(\d+)", page_url)
            if m_port:
                candidate_ports.append(int(m_port.group(1)))
    except CDPConnectionError:
        raise
    except (ConnectionResetError, BrokenPipeError) as exc:
        raise CDPConnectionError(str(exc)) from exc
    except (CDPError, TimeoutError, OSError):
        pass

    # Discover active language_server ConnectRPC port/URL with candidate ports (reuse cached endpoint across --wait retries)
    ls_slot = _WAIT_LS_ENDPOINT_SLOT.get()
    if ls_slot is not None and ls_slot.endpoint is not None:
        ls_endpoint = ls_slot.endpoint
    else:
        ls_endpoint = discover_language_server_endpoint(
            candidate_ports=candidate_ports,
            preferred_proto=preferred_proto,
        )
        if ls_slot is not None and ls_endpoint is not None:
            ls_slot.endpoint = ls_endpoint
    connect_rpc_port = ls_endpoint["port"] if ls_endpoint else None
    connect_rpc_url = ls_endpoint["url"] if ls_endpoint else None

    no_popup_boot = (not open_view) and (not toggle)
    if no_popup_boot:
        conversations = []
        trajectory_data = {
            "conversation_id": "",
            "steps": [],
            "checkpoints": [],
            "subagent_trajectories": {},
            "step_count": 0,
        }
        hud_convo_id = ""
        convo_id = convo_id or ""
    else:
        conversations = get_recent_conversations(brain_dir=brain_dir)
        if not convo_id:
            from harness.utils.context import get_active_conversation_id

            active_cid = get_active_conversation_id() if brain_dir is None else "default"
            if active_cid and active_cid != "default":
                convo_id = active_cid
            elif conversations:
                convo_id = str(conversations[0].get("id") or "").strip()
            if not convo_id:
                convo_id = "active-session"

        # 2. Load trajectory data
        resolved_parent_id = parent_convo_id if (parent_convo_id and convo_id != parent_convo_id) else None
        trajectory_data = load_conversation_trajectory(convo_id, brain_dir=brain_dir, parent_id=resolved_parent_id)
        hud_convo_id = convo_id

    # 3. Build in-situ Trajectory Debug HUD script
    hud_script = build_trajectory_hud_script(
        convo_id=hud_convo_id,
        trajectory_data=trajectory_data,
        conversations=conversations,
        open_view=open_view,
        toggle=toggle,
        connect_rpc_port=connect_rpc_port,
        connect_rpc_url=connect_rpc_url,
    )

    # 4. Register hotkey and persistent navigation script with Page.addScriptToEvaluateOnNewDocument
    hotkey_script = build_hotkey_script()
    persistent_script = _load_gui_asset("hotkey_persistent.js").replace("/* __HOTKEY_SCRIPT__ */", hotkey_script)
    try:
        client.send_command("Page.addScriptToEvaluateOnNewDocument", {"source": persistent_script})
    except CDPConnectionError:
        raise
    except (ConnectionResetError, BrokenPipeError) as exc:
        raise CDPConnectionError(str(exc)) from exc
    except (CDPError, TimeoutError, OSError) as exc:
        _logger.debug("addScriptToEvaluateOnNewDocument failed: %s", exc)

    if connect_rpc_url or connect_rpc_port:
        try:
            port_val = json.dumps(connect_rpc_port)
            url_val = json.dumps(connect_rpc_url)
            client.evaluate(f"window.__AGYIS_CONNECT_PORT__ = {port_val}; window.__AGYIS_CONNECT_URL__ = {url_val};")
        except CDPConnectionError:
            raise
        except (ConnectionResetError, BrokenPipeError) as exc:
            raise CDPConnectionError(str(exc)) from exc
        except (CDPError, TimeoutError, OSError) as exc:
            _logger.debug("Setting ConnectRPC globals failed: %s", exc)

    # 5. Set developer flags in localStorage for runtime backwards-compatibility
    flags_expr = (
        _load_gui_asset("flags_override.js")
        .replace("__FLAG_KEY__", FLAG_OVERRIDES_KEY)
        .replace("__FLAGS_JSON__", flags_json)
    )
    try:
        client.evaluate(flags_expr)
    except CDPConnectionError:
        raise
    except (ConnectionResetError, BrokenPipeError) as exc:
        raise CDPConnectionError(str(exc)) from exc
    except (CDPError, TimeoutError, OSError) as exc:
        _logger.debug("Setting localStorage developer flags failed: %s", exc)

    # 6. Evaluate HUD script in active document
    res = client.evaluate(hud_script)
    if isinstance(res, dict) and not res.get("success", True):
        err = res.get("error", "Unknown evaluation error")
        raise CDPError(f"Failed to inject trajectory debug HUD: {err}")

    is_open = res.get("open", open_view) if isinstance(res, dict) else open_view
    page_url_str = page_url if isinstance(page_url, str) else "https://127.0.0.1:37277/"
    resolved_url = page_url_str

    return {
        "success": True,
        "flags": target_flags,
        "open": is_open,
        "url": resolved_url,
        "convo_id": convo_id,
        "steps": trajectory_data.get("step_count", 0),
        "hotkey_registered": True,
    }


def inject_telemetry_hud(
    client: CDPWebSocketClient,
    tokens: int,
    burn_rate: float = 0.0,
    mins_to_compaction: Optional[float] = None,
    velocity_tier: Optional[str] = None,
    remove: bool = False,
) -> Dict[str, Any]:
    """
    Injects or removes a real-time floating token velocity telemetry HUD in Google Antigravity GUI.
    """
    if remove:
        expr = _load_gui_asset("telemetry_hud.js").replace("__HUD_DATA__", json.dumps({"remove": True}), 1)
        res = client.evaluate(expr)
        if isinstance(res, dict):
            return res
        return {"success": True, "removed": bool(res), "injected": False}

    tier = (velocity_tier or "SAFE").upper()
    if not velocity_tier:
        if burn_rate >= 4000.0:
            tier = "CRITICAL"
        elif burn_rate >= 2000.0:
            tier = "ELEVATED"
        else:
            tier = "SAFE"

    if tier == "CRITICAL":
        border_color = "#FF6B6B"
        bg_color = "rgba(42, 16, 22, 0.94)"
        text_color = "#FF6B6B"
        badge_bg = "rgba(255, 107, 107, 0.20)"
    elif tier == "ELEVATED":
        border_color = "#F5B74F"
        bg_color = "rgba(38, 28, 14, 0.94)"
        text_color = "#F5B74F"
        badge_bg = "rgba(245, 183, 79, 0.18)"
    else:
        border_color = "#2AD089"
        bg_color = "rgba(16, 25, 43, 0.94)"
        text_color = "#2AD089"
        badge_bg = "rgba(42, 208, 137, 0.16)"

    rate_str = f"+{int(round(burn_rate)):,} tok/min" if burn_rate > 0 else "+0 tok/min"
    horizon_str = f"~{int(round(mins_to_compaction))}m to compaction" if mins_to_compaction is not None else "Nominal"

    hud_data = {
        "remove": False,
        "tokens": f"{tokens:,}",
        "burn_rate": rate_str,
        "horizon": horizon_str,
        "tier": tier,
        "border_color": border_color,
        "bg_color": bg_color,
        "text_color": text_color,
        "badge_bg": badge_bg,
    }
    expr = _load_gui_asset("telemetry_hud.js").replace("__HUD_DATA__", json.dumps(hud_data), 1)
    res = client.evaluate(expr)
    if isinstance(res, dict) and res.get("success"):
        return res
    if isinstance(res, dict) and "error" in res:
        raise CDPError(f"Failed to inject telemetry HUD: {res['error']}")
    return {"success": True, "removed": False, "injected": True, "tokens": tokens, "burn_rate": burn_rate, "tier": tier}


def handle_gui_service_command(
    action: str,
    json_output: bool = False,
    unit_dir: Optional[Union[str, Path]] = None,
    working_dir: Optional[Union[str, Path]] = None,
) -> int:
    """Manage systemd user path and service units for Trajectory Debug HUD."""
    return _systemd_handle_gui_service_command(
        action=action,
        json_output=json_output,
        unit_dir=unit_dir,
        working_dir=working_dir,
        run_systemctl=_run_gui_systemctl,
    )


def _run_gui_server_mode(args: argparse.Namespace) -> int:
    """Starts the offline/headless Trajectory HTTP API server."""
    from harness.gui.server import TrajectoryServer, TrajectoryRequestHandler, DEFAULT_TRAJECTORY_PORT, DEFAULT_HOST

    server_port = getattr(args, "server_port", None) or DEFAULT_TRAJECTORY_PORT
    server = TrajectoryServer((DEFAULT_HOST, server_port), RequestHandlerClass=TrajectoryRequestHandler)
    if not getattr(args, "json", False):
        print(theme.badge("PASS", f"Trajectory API server (offline/headless playback) listening on http://{DEFAULT_HOST}:{server_port}"))
    else:
        print(json.dumps({"status": "running", "host": DEFAULT_HOST, "port": server_port, "mode": "offline_playback"}))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def _inject_hud_via_cdp(ws_url: str, timeout: float, do_hud_remove: bool) -> Dict[str, Any]:
    """Connects to CDP target and injects or removes the real-time telemetry HUD badge."""
    client = CDPWebSocketClient(timeout=timeout)
    try:
        client.connect(ws_url)
        if do_hud_remove:
            return inject_telemetry_hud(client, tokens=0, remove=True)
        from harness.hooks.token_proximity_guard import (
            get_active_conversation_token_velocity,
            get_active_conversation_tokens,
            get_conversations_dir,
        )
        from harness.utils.context import get_active_conversation_id

        c_id = get_active_conversation_id() or os.environ.get("CONVERSATION_ID")
        if not c_id:
            c_dir = get_conversations_dir()
            if c_dir.is_dir():
                dbs = sorted([f for f in c_dir.glob("*.db") if not f.name.endswith(".tmp")], key=lambda f: f.stat().st_mtime, reverse=True)
                if dbs:
                    c_id = dbs[0].stem
        c_id = c_id or "default"
        vel = get_active_conversation_token_velocity(c_id)
        t_cnt = vel.get("tokens", 0)
        if t_cnt <= 0:
            t_cnt = get_active_conversation_tokens(c_id)
        mins_left = vel.get("mins_to_compaction")
        if mins_left is None:
            mins_left = vel.get("mins_to_50k")
        return inject_telemetry_hud(
            client,
            tokens=t_cnt,
            burn_rate=vel.get("burn_rate_tokens_per_min", 0.0),
            mins_to_compaction=mins_left,
            velocity_tier=vel.get("velocity_tier"),
            remove=False,
        )
    finally:
        client.close()


def _poll_cdp_and_inject(
    port_file: Optional[Path],
    timeout: float,
    wait: Optional[float],
    verbose: bool,
    do_trajectory: bool,
    do_toggle: bool,
    no_popup: bool,
    do_hud: bool,
    do_hud_remove: bool,
) -> Dict[str, Any]:
    """Resolves CDP port/target and performs requested injections within retry budget."""
    deadline = (time.time() + wait) if (wait is not None and wait > 0) else 0.0
    port: int = 0
    browser_target: str = ""
    targets: List[Dict[str, Any]] = []
    target: Optional[Dict[str, Any]] = None
    trajectory_result: Optional[Dict[str, Any]] = None
    hud_result: Optional[Dict[str, Any]] = None
    last_phase = "port"
    last_error: Optional[Exception] = None
    first_pass = True
    ls_slot_token = _WAIT_LS_ENDPOINT_SLOT.set(_LsEndpointSlot())
    try:
        while first_pass or time.time() < deadline:
            first_pass = False
            try:
                last_phase = "port"
                port, browser_target = get_devtools_active_port(port_file)
                last_phase = "connection"
                targets = get_cdp_targets(port, timeout=min(timeout, 2.0))
                last_phase = "page"
                cur_target = find_page_target(targets)
                if not cur_target or not cur_target.get("webSocketDebuggerUrl"):
                    raise CDPTargetNotFoundError(f"No active Antigravity page target found on 127.0.0.1:{port}")
                if wait is not None and wait > 0:
                    target_url = cur_target.get("url", "")
                    if target_url.startswith("about:blank") or "127.0.0.1:" not in target_url:
                        raise CDPTargetNotFoundError(f"Page target not fully hydrated ({target_url})")
                    target_title = (cur_target.get("title") or "").strip()
                    if not target_title and (deadline - time.time()) > 2.0:
                        raise CDPTargetNotFoundError(
                            f"Page target title not yet populated ({target_url}), awaiting window hydration"
                        )
                target = cur_target
                if do_trajectory:
                    last_phase = "injection"
                    client = CDPWebSocketClient(timeout=timeout)
                    try:
                        client.connect(target["webSocketDebuggerUrl"])
                        trajectory_result = inject_trajectory_debug(
                            client,
                            toggle=do_toggle,
                            open_view=(not no_popup),
                        )
                    finally:
                        client.close()
                if do_hud or do_hud_remove:
                    last_phase = "injection"
                    hud_result = _inject_hud_via_cdp(target["webSocketDebuggerUrl"], timeout, do_hud_remove)
                break
            except Exception as exc:
                last_error = exc
                if time.time() < deadline:
                    if verbose:
                        sys.stderr.write(f"[agyis gui] Retrying after {last_phase} error: {exc}\n")
                        sys.stderr.flush()
                    time.sleep(0.5)
                    continue
                break
    finally:
        _WAIT_LS_ENDPOINT_SLOT.reset(ls_slot_token)

    return {
        "port": port,
        "browser_target": browser_target,
        "targets": targets,
        "target": target,
        "trajectory_result": trajectory_result,
        "hud_result": hud_result,
        "last_phase": last_phase,
        "last_error": last_error,
    }


def _format_gui_error(
    last_phase: str,
    last_error: Optional[Exception],
    port: int,
    targets: List[Dict[str, Any]],
    as_json: bool,
) -> int:
    """Formats CDP failure output for JSON or terminal output and returns exit code 1."""
    if last_phase == "port":
        is_headless = not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY")
        missing_cdp_procs = detect_antigravity_without_cdp()
        instructions = format_cdp_restart_instructions(missing_cdp_procs) if missing_cdp_procs else []
        if as_json:
            err_payload: Dict[str, Any] = {
                "status": "error",
                "error": "port_file_not_found",
                "message": str(last_error or "DevTools port file not found"),
                "headless": is_headless,
            }
            if missing_cdp_procs:
                err_payload["missing_cdp_pids"] = [p["pid"] for p in missing_cdp_procs]
                err_payload["remediation"] = [line.strip() for line in instructions]
            print(json.dumps(err_payload, indent=2))
        else:
            print(theme.badge("FAIL", f"Could not resolve Antigravity DevTools port: {last_error or 'DevTools port file not found'}"))
            if is_headless:
                print("   (Host environment appears headless: neither DISPLAY nor WAYLAND_DISPLAY is set)")
            if missing_cdp_procs:
                for line in instructions:
                    print(line)
            else:
                print("   Ensure Google Antigravity Desktop GUI is running with --remote-debugging-port=0.")
        return 1

    if last_phase == "connection":
        if as_json:
            print(json.dumps({"status": "error", "error": "connection_failed", "port": port, "message": str(last_error or "CDP connection failed")}, indent=2))
        else:
            print(theme.badge("FAIL", f"Failed to connect to CDP endpoint on 127.0.0.1:{port}: {last_error}"))
            print("   The DevToolsActivePort file may be stale from a terminated session.")
        return 1

    if last_phase == "page":
        if as_json:
            print(json.dumps({"status": "error", "error": "no_page_target", "port": port, "target_count": len(targets)}, indent=2))
        else:
            print(theme.badge("FAIL", f"No active Antigravity page target found on 127.0.0.1:{port}."))
        return 1

    if as_json:
        print(json.dumps({"status": "error", "error": "injection_failed", "port": port, "message": str(last_error or "CDP injection failed")}, indent=2))
    else:
        print(theme.badge("FAIL", f"Failed to inject trajectory debug flags via CDP: {last_error}"))
    return 1


def _format_gui_success(
    port: int,
    browser_target: str,
    target: Dict[str, Any],
    trajectory_result: Optional[Dict[str, Any]],
    hud_result: Optional[Dict[str, Any]],
    do_devtools: bool,
    do_trajectory: bool,
    no_popup: bool,
    do_hud_remove: bool,
    as_json: bool,
) -> int:
    """Formats successful CDP inspection/injection output and returns exit code 0."""
    urls = format_devtools_urls(port, target)
    if as_json:
        payload: Dict[str, Any] = {
            "status": "success",
            "port": port,
            "browser_target": browser_target,
            "target": target,
            "urls": urls,
        }
        if trajectory_result is not None:
            payload["trajectory_debug"] = trajectory_result
        if hud_result is not None:
            payload["hud"] = hud_result
        print(json.dumps(payload, indent=2))
        return 0

    print(theme.banner("Google Antigravity GUI Telemetry & DevTools CDP Controller"))
    print(f" DevTools Port:      {port} (active loopback)")
    print(f" Active Window:      {target.get('title')}")
    print(f" Webview URL:        {target.get('url')}")
    print(f" WebSocket Endpoint: {target.get('webSocketDebuggerUrl')}")

    if hud_result is not None:
        print(theme.rule())
        if do_hud_remove:
            print(" " + theme.badge("PASS", "Real-time telemetry HUD removed from Antigravity GUI."))
        else:
            print(" " + theme.badge("PASS", f"Real-time telemetry HUD injected into Antigravity GUI ({hud_result.get('tokens', '0')} tokens, {hud_result.get('burn_rate', '0 tok/min')}, tier: {hud_result.get('tier', 'SAFE')})"))

    if trajectory_result is not None:
        print(theme.rule())
        is_open = trajectory_result.get("open", True)
        if no_popup:
            print(" " + theme.badge("PASS", "In-Situ Trajectory Debug HUD shortcuts primed successfully (modal popup suppressed)"))
            print("   • Best-effort flags written: 'enable-trajectory-debug-tools', 'enable-developer-mode'")
            print("   • Keyboard hotkey active: [F12] or [Ctrl+Shift+T] directly toggle HUD inside Antigravity.")
        else:
            state_str = "unlocked" if is_open else "closed"
            convo_label = trajectory_result.get("convo_id", "active")
            step_count = trajectory_result.get("steps", 0)
            print(" " + theme.badge("PASS", f"Trajectory Debug View {state_str} successfully (In-Situ HUD, {step_count} steps, conversation: {convo_label[:12]}...):"))
            print("   • Cleanroom HUD mounted into Antigravity Electron DOM")
            print("   • Injected flags: 'enable-trajectory-debug-tools', 'enable-developer-mode'")
            print("   • Keyboard hotkey active: [F12], [Ctrl+Shift+T], or [Esc] to toggle/close")
            print("   • Arrow keys: [Left] / [Right] navigate step cards")

    if do_devtools or not do_trajectory:
        print(theme.rule())
        print(" DevTools Inspection Guides:")
        print(f"   • Chrome Inspect:       {urls['chrome_inspect_url']}")
        if urls["devtools_frontend_url"]:
            print(f"   • Direct Web Inspector: {urls['devtools_frontend_url']}")
        if urls["bundled_inspector_url"]:
            print(f"   • Bundled URL:          {urls['bundled_inspector_url']}")

    print(theme.rule())
    print(" Quick Controls:")
    print("   • agyis gui          : Open trajectory debug view (default)")
    print("   • agyis gui --no-popup : Prime shortcuts and flags without opening modal")
    print("   • agyis gui --toggle : Toggle open/closed state")
    print("   • In-window hotkey   : Press F12 or Ctrl+Shift+T inside Antigravity")
    print("   • agyis gui --devtools : Display DevTools inspector connection endpoints")
    print(theme.rule("━"))
    return 0


def cmd_gui(args: argparse.Namespace) -> int:
    """Primary handler for 'agyis gui' subcommand.

    Note (D1-MIN-01): The --server option (port 40624) starts an HTTP API server
    reserved for offline/headless playback and external browser inspection.
    The in-situ Electron HUD operates via ConnectRPC port 40623 directly.
    """
    if getattr(args, "mcp", False):
        from harness.gui.mcp_app import run_mcp_app_server

        return run_mcp_app_server(
            brain_dir=getattr(args, "brain_dir", None),
            dev_html_path=getattr(args, "mcp_dev_html", None),
        )

    if getattr(args, "server", False):
        return _run_gui_server_mode(args)

    service_action: Optional[str] = getattr(args, "service", None)
    if service_action:
        return handle_gui_service_command(
            action=service_action,
            json_output=getattr(args, "json", False),
        )

    if getattr(args, "install_launcher", False):
        res = install_cdp_launcher()
        if getattr(args, "json", False):
            print(json.dumps({"status": "installed", **res}, indent=2))
        else:
            print(theme.badge("PASS", f"Installed CDP-enabled Antigravity launcher at {res['path']}"))
            print(f"  Exec={res['exec']}")
            print("  Restart Antigravity from your desktop launcher to enable DevToolsActivePort.")
        return 0

    port_file: Optional[Path] = getattr(args, "port_file", None)
    timeout: float = getattr(args, "timeout", 5.0)
    wait: Optional[float] = getattr(args, "wait", None)
    as_json: bool = getattr(args, "json", False)
    do_devtools: bool = getattr(args, "devtools", False)
    do_trajectory: bool = getattr(args, "trajectory_debug", False)
    do_toggle: bool = getattr(args, "toggle", False)
    no_popup: bool = getattr(args, "no_popup", False)
    verbose: bool = getattr(args, "verbose", False)
    do_hud: bool = getattr(args, "hud", False)
    do_hud_remove: bool = getattr(args, "hud_remove", False)

    hud_only = (do_hud or do_hud_remove) and not do_trajectory and not do_toggle
    if hud_only:
        do_trajectory = False
    elif (no_popup and not do_devtools) or (not do_devtools and not do_trajectory and not do_toggle) or do_toggle:
        do_trajectory = True

    res = _poll_cdp_and_inject(
        port_file=port_file,
        timeout=timeout,
        wait=wait,
        verbose=verbose,
        do_trajectory=do_trajectory,
        do_toggle=do_toggle,
        no_popup=no_popup,
        do_hud=do_hud,
        do_hud_remove=do_hud_remove,
    )
    target = res["target"]
    trajectory_result = res["trajectory_result"]
    hud_result = res["hud_result"]

    success = (
        (trajectory_result is not None)
        if do_trajectory
        else (
            (hud_result is not None)
            if (do_hud or do_hud_remove)
            else (target is not None and bool(target.get("webSocketDebuggerUrl")))
        )
    )
    if not success or target is None:
        return _format_gui_error(res["last_phase"], res["last_error"], res["port"], res["targets"], as_json)

    return _format_gui_success(
        port=res["port"],
        browser_target=res["browser_target"],
        target=target,
        trajectory_result=trajectory_result,
        hud_result=hud_result,
        do_devtools=do_devtools,
        do_trajectory=do_trajectory,
        no_popup=no_popup,
        do_hud_remove=do_hud_remove,
        as_json=as_json,
    )
