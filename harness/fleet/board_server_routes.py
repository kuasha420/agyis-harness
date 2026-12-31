# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Route & snapshot helpers for `FleetBoardServer` (`harness/fleet/board_server_routes.py`).

Extracted from `board_server.py` to keep the HTTP server concise (`<=680L`, `<=25` methods)
while preserving a strictly acyclic import graph (ZERO imports from `board_server.py`).
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union
from urllib.parse import quote

from harness.crosstalk.crosstalk import discover_conversations, steer_conversation
from harness.crosstalk.crosstalk_baton import MAX_CROSSTALK_HOPS, validate_crosstalk_guards
from harness.fleet.board_sse import DEFAULT_SSE_RETRY_MS, SSE_KEEPALIVE_BYTES, format_sse_event
from harness.fleet.board_stream import sanitize_activity
from harness.fleet.harvest import land_fleet_worker
from harness.fleet.ops import recover_node
from harness.fleet.remote_steer import send_to_remote_conversation
from harness.fleet.subswarm_reader import list_local_subswarms, read_subswarm_for_cid
from harness.telemetry.redaction import sanitize_crosstalk_payload
from harness.utils.conversation_api import call_conversation_service, resolve_ls_credentials
from harness.utils.state import atomic_write_text, utc_now_iso

LOCAL_NODE_ALIASES = frozenset({"", "local", "localhost", "anchor"})
MAX_SUBSWARM_RETIRED_WORKERS, MAX_SUBSWARM_RECENT_MESSAGES, MAX_SUBSWARM_RECENT_EDGES, MAX_SUBSWARM_MSG_CHARS = 12, 16, 32, 320
MAX_MEMBER_LOGS_LINES, MAX_MEMBER_LOGS_BYTES = 200, 16 * 1024
_MEMBER_LOG_META_KEYS = (
    "stderr", "stderr_tail", "last_error", "error", "errors", "log", "logs", "log_tail", "output_tail",
    "kill_reason", "suspend_reason", "unlanded_share_warning", "model_switch_reason",
    "kill_requested_at", "suspend_requested_at", "revive_requested_at", "model_switched_at",
)
_SAFE_MEMBER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")


def _resolve_existing_fleet(board_db: Any, requested: Optional[str]) -> Optional[str]:
    eff_id = board_db.resolve_active_fleet_id(requested)
    return eff_id if (eff_id and board_db.get_fleet(eff_id) is not None) else None


_ABS_FRAME_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|/)")


def _enrich_fleet_snapshot(
    snap: Dict[str, Any], nodes_list: List[Dict[str, Any]], quota_obj: Dict[str, Any],
    *, ui_token: str, include_frame_token: bool, anchor_alias: str = "",
) -> Dict[str, Any]:
    """Attach cached hardware telemetry, owner badges, merge commands, and frame URLs."""
    dict_nodes = [n for n in nodes_list if isinstance(n, dict)]
    node_by_alias = {str(n["alias"]): n for n in dict_nodes if n.get("alias")}
    eff_anchor = str(anchor_alias or "").strip()
    local_anchor_node = (
        node_by_alias.get(eff_anchor) or next((n for n in dict_nodes if n.get("is_local") is True), None)
        or next((n for n in dict_nodes if str(n.get("role") or "").lower() == "anchor"), None)
    )
    member_nodes: Dict[str, str] = {}
    for mem in snap.get("members") or ():
        name = str(mem.get("name") or "")
        if mem.get("activity"):
            mem["activity"] = sanitize_activity(mem["activity"])
        alias = str(mem.get("node_alias") or mem.get("host_label") or "").strip()
        member_nodes[name] = alias
        host_lbl = str(mem.get("host_label") or alias or ("anchor" if mem.get("local") else "remote"))
        mem.setdefault("owner", {"label": f"{name}@{host_lbl}", "kind": "AGENT"})
        tr = str(mem.get("transport") or "").lower()
        mem.setdefault("ring", "ring4b" if tr.startswith("cloud") else ("ring1" if mem.get("local") else "ring3"))
        ni = node_by_alias.get(alias)
        if ni is None and (alias.lower() in LOCAL_NODE_ALIASES or bool(mem.get("local"))):
            ni = local_anchor_node
            if ni is not None:
                mem["resolved_node"] = str(ni.get("alias") or "")
        if ni is not None:
            hw = {k: ni.get(k) for k in ("gpu", "ram_used_mb", "ram_total_mb", "cpu_load", "cpu_cores", "latency_ms")}
            hw["reachable"] = bool(ni.get("reachable", True))
            mem["hw"] = hw
        else:
            mem["hw"] = None
    for msg in snap.get("messages") or ():
        msg["node_alias"] = msg.get("node_alias") or member_nodes.get(str(msg.get("agent") or ""), "")
    for h in snap.get("harvests") or ():
        if not h.get("merge_command") and h.get("branch_name"):
            br = str(h["branch_name"]).strip()
            ref = br if br.startswith("refs/") else (f"refs/remotes/{br}" if br.startswith("fleet/") else br)
            h["merge_command"] = f"git merge --no-ff -S {ref}"
    tok_q = f"&token={quote(ui_token, safe='')}" if include_frame_token and ui_token else ""
    for shot in snap.get("screenshots") or ():
        if _ABS_FRAME_RE.match(str(shot.get("path") or "")):
            shot["url"] = f"/api/frame?path={quote(str(shot['path']), safe='')}{tok_q}"
    snap["nodes"], snap["quota"] = nodes_list, quota_obj
    return snap


def _compact_subswarm(raw_sub: Mapping[str, Any], *, tok_q: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Compact sub-swarm rollup: keep all live workers + <=12 most recent retired, preserving exact counts."""
    live_workers: List[Dict[str, Any]] = []
    retired_rows: List[Tuple[int, int, int, Dict[str, Any]]] = []
    for idx, raw_w in enumerate(raw_sub.get("workers") or ()):
        if not isinstance(raw_w, Mapping):
            continue
        w = dict(raw_w)
        if isinstance(w.get("activity"), str) and len(w["activity"]) > 160:
            w["activity"] = w["activity"][:159].rstrip() + "…"
        st = str(w.get("state") or w.get("phase") or "waiting").strip().lower()
        is_killed = bool(w.get("killed")) or st in {"killed", "failed", "error"}
        if is_killed or st in {"stopped", "done", "completed"}:
            retired_rows.append((int(w.get("last_post_seq") or 0), int(w.get("last_read_seq") or 0), idx, w))
        else:
            live_workers.append(w)
    all_seen = len(live_workers) + len(retired_rows)
    total_count = max(int(raw_sub.get("total_count") or 0), all_seen)
    active_count = int(raw_sub["active_count"]) if raw_sub.get("active_count") is not None else len(live_workers)
    inferred_retired = max(0, total_count - len(live_workers)) if all_seen else max(0, total_count - active_count)
    retired_count = max(int(raw_sub.get("retired_count") or 0), len(retired_rows), inferred_retired)
    retired_rows.sort(key=lambda r: (r[0], r[1], r[2]), reverse=True)
    compact_workers = [*live_workers, *(r[3] for r in sorted(retired_rows[:MAX_SUBSWARM_RETIRED_WORKERS], key=lambda r: (r[0], r[1], r[2])))]
    shots: List[Dict[str, Any]] = []
    for shot in raw_sub.get("screenshots") or ():
        if isinstance(shot, Mapping):
            item = dict(shot)
            if _ABS_FRAME_RE.match(str(item.get("path") or "")):
                item["url"] = f"/api/frame?path={quote(str(item['path']), safe='')}{tok_q}"
            shots.append(item)
    recent_msgs: List[Dict[str, Any]] = []
    for raw_m in list(raw_sub.get("recent_messages") or ())[-MAX_SUBSWARM_RECENT_MESSAGES:]:
        if isinstance(raw_m, Mapping):
            m_item, txt = dict(raw_m), str(raw_m.get("text") or "")
            if len(txt) > MAX_SUBSWARM_MSG_CHARS:
                m_item["text"] = txt[: MAX_SUBSWARM_MSG_CHARS - 1].rstrip() + "…"
            recent_msgs.append(m_item)
    recent_edges = [dict(e) for e in list(raw_sub.get("recent_edges") or ())[-MAX_SUBSWARM_RECENT_EDGES:] if isinstance(e, Mapping)]
    summary: Dict[str, Any] = {
        "swarm_id": str(raw_sub.get("swarm_id") or ""), "surface": str(raw_sub.get("surface") or ""),
        "title": str(raw_sub.get("title") or ""), "head": int(raw_sub.get("head") or 0),
        "active_count": active_count, "total_count": total_count, "retired_count": retired_count,
    }
    full: Dict[str, Any] = {
        **summary, "workers": compact_workers, "recent_edges": recent_edges,
        "recent_messages": recent_msgs, "screenshots": shots, "updated_at": str(raw_sub.get("updated_at") or ""),
    }
    return full, summary


def collect_member_subswarms(
    members: Sequence[Mapping[str, Any]], fleet: Optional[Mapping[str, Any]],
    *, app_data_roots: Optional[Sequence[Union[str, Path]]] = None,
) -> Tuple[Dict[str, Dict[str, Any]], str]:
    """Resolve per-member sub-swarm rollups (pushed metadata; live local disk only on active fleets)."""
    by_member: Dict[str, Dict[str, Any]] = {}
    sig_parts: List[str] = []
    fleet_active = str((fleet or {}).get("status") or "active").strip().lower() == "active"
    coord_cid = str((fleet or {}).get("coordinator_cid") or "").strip()
    for mem in members:
        name = str(mem.get("name") or "").strip()
        if not name:
            continue
        meta = mem.get("metadata") if isinstance(mem.get("metadata"), Mapping) else {}
        pushed = (
            meta.get("pushed_sub_swarm") if isinstance(meta.get("pushed_sub_swarm"), Mapping) and meta["pushed_sub_swarm"]
            else (meta.get("sub_swarm") if isinstance(meta.get("sub_swarm"), Mapping) and meta["sub_swarm"] else None)
        )
        sub: Optional[Dict[str, Any]] = dict(pushed) if pushed is not None else None
        if sub is None and fleet_active and (bool(mem.get("local")) or str(mem.get("node_alias") or "").strip().lower() in LOCAL_NODE_ALIASES):
            cid = str(mem.get("conversation_id") or "").strip() or (coord_cid if str(mem.get("role") or "").lower() == "coordinator" else "")
            if cid and (live := read_subswarm_for_cid(cid, app_data_roots=app_data_roots)) is not None:
                sub = live
        if sub is not None:
            by_member[name] = sub
            sig_parts.append(f"{name}:{sub.get('swarm_id', '')}:{sub.get('head', 0)}:{sub.get('active_count', 0)}:{sub.get('updated_at', '')}")
    return by_member, "|".join(sig_parts)


def attach_subswarms_to_snapshot(
    snap: Dict[str, Any], sub_map: Mapping[str, Dict[str, Any]], *, ui_token: str, include_frame_token: bool,
) -> Dict[str, Any]:
    """Expose compact summaries on members and full compacted sub-swarms in top-level `snap['sub_swarms']`."""
    tok_q = f"&token={quote(ui_token, safe='')}" if include_frame_token and ui_token else ""
    summary_list: List[Dict[str, Any]] = []
    for mem in snap.get("members") or ():
        meta = mem.get("metadata")
        if isinstance(meta, Mapping) and ("sub_swarm" in meta or "pushed_sub_swarm" in meta):
            clean_meta = {k: v for k, v in meta.items() if k not in {"sub_swarm", "pushed_sub_swarm"}}
            mem["metadata"] = clean_meta
            if "metadata_json" in mem:
                mem["metadata_json"] = json.dumps(clean_meta, sort_keys=True)
        name = str(mem.get("name") or "").strip()
        raw_sub = sub_map.get(name)
        if not isinstance(raw_sub, Mapping):
            continue
        compact_full, compact_summary = _compact_subswarm(raw_sub, tok_q=tok_q)
        mem["sub_swarm"], mem["sub_swarm_summary"] = dict(compact_summary), dict(compact_summary)
        summary_list.append({**compact_full, "member_name": name, "node_alias": str(mem.get("node_alias") or mem.get("resolved_node") or ("local" if mem.get("local") else ""))})
    snap["sub_swarms"] = summary_list
    return snap


def handle_sse_events(handler: Any, ctrl: Any, query: Dict[str, List[str]]) -> None:
    """Serve `GET /api/events` as `text/event-stream` backed by `BoardEventHub`."""
    ui_tok = handler._ui_token(query)
    sid = handler._session_id() if hasattr(handler, "_session_id") else ""
    if ctrl.ui_token and not (ctrl.verify_ui_token(ui_tok) or ctrl._auth.verify_ui_session(sid)):
        return handler._send_json(401, {"ok": False, "error": "Unauthorized events stream"})
    hub = ctrl._event_hub
    cid = hub.register_client() if hasattr(hub, "register_client") else (1 if hub.client_enter() else None)
    if cid is None:
        return handler._send_json(503, {"ok": False, "error": "SSE client capacity reached"})
    req_fleet = (query.get("fleet_id") or [""])[0].strip()
    try:
        handler.close_connection = True
        handler.send_response(200)
        for k, v in (("Content-Type", "text/event-stream; charset=utf-8"), ("Cache-Control", "no-store"), ("Connection", "close"), ("X-Accel-Buffering", "no"), ("X-Content-Type-Options", "nosniff")):
            handler.send_header(k, v)
        handler.end_headers()
        last_ver, eff_fleet = hub.version, req_fleet or (ctrl.board_db.resolve_active_fleet_id(None) or "")
        handler.wfile.write(f"retry: {int(DEFAULT_SSE_RETRY_MS)}\n\n".encode("utf-8"))
        handler.wfile.write(format_sse_event("hello", {"ok": True, "version": last_ver, "fleet_id": eff_fleet, "ts": round(time.time(), 3)}))
        handler.wfile.flush()
        keepalive = float(getattr(ctrl, "_sse_keepalive", 25.0))
        ttl = max(0.05, float(getattr(ctrl, "sse_max_lifetime_seconds", 75.0)))
        deadline = time.monotonic() + ttl
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                break
            next_ver, ev, closed = hub.wait_next(last_ver, timeout=min(keepalive, remaining), client_id=cid)
            if closed:
                break
            if ev is None:
                if time.monotonic() >= deadline:
                    break
                handler.wfile.write(SSE_KEEPALIVE_BYTES)
                handler.wfile.flush()
                continue
            last_ver = next_ver
            if req_fleet and (ev_fleet := str(ev.get("fleet_id") or "")) and ev_fleet != req_fleet:
                continue
            handler.wfile.write(format_sse_event("tick", ev, event_id=next_ver))
            handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
        pass
    finally:
        hub.client_exit(cid)


def handle_crosstalk_threads(ctrl: Any, query: Dict[str, List[str]]) -> Tuple[int, Dict[str, Any]]:
    """Discover live Desktop/CLI Antigravity conversation threads using sidecar LS credentials."""
    q_text = (query.get("query") or [""])[0].strip() or None
    try:
        limit = max(1, min(100, int((query.get("limit") or ["25"])[0].strip())))
    except ValueError:
        limit = 25
    raw_surface = (query.get("surface") or ["all"])[0].strip().lower() or "all"
    if raw_surface not in {"all", "desktop", "cli"}:
        return 400, {"ok": False, "error": f"Invalid surface {raw_surface!r}; expected all, desktop, or cli"}
    include_archived = (query.get("include_archived") or [""])[0].strip().lower() in {"1", "true", "yes"}
    try:
        res = ctrl._threads_handler(query=q_text, limit=limit, surface=raw_surface, include_archived=include_archived) if ctrl._threads_handler is not None else discover_conversations(query=q_text, limit=limit, surface=None if raw_surface == "all" else raw_surface, include_archived=include_archived)
    except Exception as exc:  # noqa: BLE001 — return structured JSON error
        return 500, {"ok": False, "error": f"Crosstalk thread discovery failed: {exc}"}
    if not isinstance(res, dict):
        return 500, {"ok": False, "error": "Unexpected crosstalk thread discovery result"}
    if res.get("success") is False or res.get("ok") is False:
        return 422, {"ok": False, "error": str(res.get("error") or "Crosstalk thread discovery failed"), "result": res}
    raw_threads = res.get("threads") if isinstance(res.get("threads"), list) else res.get("conversations")
    threads = list(raw_threads) if isinstance(raw_threads, list) else []
    sources = res.get("sources") if isinstance(res.get("sources"), dict) else {"sqlite_counts": res.get("sqlite_counts") or {}, "rpc": res.get("rpc") or {}, "surfaces_queried": res.get("surfaces_queried") or []}
    return 200, {"ok": True, "count": len(threads), "threads": threads, "sources": sources}


def handle_crosstalk_swarms(ctrl: Any, query: Dict[str, List[str]]) -> Tuple[int, Dict[str, Any]]:
    """Serve `GET /api/crosstalk/swarms` (operator_token-only) returning Desktop + CLI sub-swarms."""
    cid = (query.get("cid") or [""])[0].strip()
    active_only = (query.get("active_only") or [""])[0].strip().lower() in {"1", "true", "yes"}
    try:
        limit = max(1, min(64, int((query.get("limit") or ["16"])[0].strip())))
    except ValueError:
        limit = 16
    try:
        if ctrl._swarms_handler is not None:
            res = ctrl._swarms_handler(cid=cid, active_only=active_only, limit=limit)
            if isinstance(res, dict):
                if res.get("ok") is False:
                    return 422, {"ok": False, "error": str(res.get("error") or "Sub-swarm query failed"), "result": res}
                swarms = list(res.get("swarms") or []) if isinstance(res.get("swarms"), list) else []
            elif isinstance(res, list):
                swarms = list(res)
            else:
                return 500, {"ok": False, "error": "Unexpected sub-swarm handler result"}
        elif cid:
            item = read_subswarm_for_cid(cid, app_data_roots=ctrl._app_data_roots)
            swarms = [item] if (item is not None and (not active_only or int(item.get("active_count") or 0) > 0)) else []
        else:
            swarms = list_local_subswarms(app_data_roots=ctrl._app_data_roots, limit=limit, active_only=active_only)
    except Exception as exc:  # noqa: BLE001 — structured JSON failure
        return 500, {"ok": False, "error": f"Sub-swarm scan failed: {exc}"}
    return 200, {"ok": True, "count": len(swarms), "swarms": swarms}


def _extract_cid_from_agentapi_stdout(stdout: str) -> Tuple[str, Any]:
    text = (stdout or "").strip()
    if not text:
        return "", ""
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict):
        conv = parsed.get("conversation") if isinstance(parsed.get("conversation"), dict) else {}
        return str(parsed.get("conversation_id") or parsed.get("conversationId") or parsed.get("id") or conv.get("id") or "").strip(), parsed
    match = _UUID_RE.search(text)
    return (match.group(0) if match else text.splitlines()[0].strip()), text


def _create_via_ls_or_agentapi(prompt: str, *, title: str, project_id: str, model: str, tags: List[str]) -> Tuple[int, Dict[str, Any]]:
    addr, csrf = resolve_ls_credentials()
    ls_err = ""
    if addr and csrf:
        payload: Dict[str, Any] = {"title": title, "prompt": [{"text": prompt}], **({"projectId": project_id} if project_id else {}), **({"model": model} if model else {}), **({"tags": tags} if tags else {})}
        rpc_res = call_conversation_service("CreateConversation", payload, ls_address=addr, csrf_token=csrf, timeout=10.0)
        if rpc_res.get("ok") and isinstance(rpc_res.get("data"), dict):
            data = rpc_res["data"]
            conv = data.get("conversation") if isinstance(data.get("conversation"), dict) else data
            if cid := str((conv or {}).get("id") or data.get("conversationId") or "").strip():
                return 200, {"ok": True, "conversation_id": cid, "transport_used": "ls_connect", "result": data}
        ls_err = str(rpc_res.get("error") or "CreateConversation RPC failed")
    from harness.runtime.surface_checks import find_agentapi_binary
    exe = find_agentapi_binary()
    if exe:
        is_ls = Path(exe).stem.lower().startswith("language_server") or "language_server" in Path(exe).name.lower()
        cmd = [exe, *(("agentapi", "new-conversation") if is_ls else ("new-conversation",)), "--", prompt]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15.0, check=False)
            if proc.returncode == 0:
                cid, parsed = _extract_cid_from_agentapi_stdout(proc.stdout or "")
                if cid:
                    return 200, {"ok": True, "conversation_id": cid, "transport_used": "agentapi", "result": parsed}
            err_msg = (proc.stderr or proc.stdout or f"agentapi exited with code {proc.returncode}").strip()
            return (503 if "connection refused" in err_msg.lower() or "not set" in err_msg.lower() else 422), {"ok": False, "transport_used": "agentapi", "error": err_msg}
        except (OSError, subprocess.SubprocessError) as exc:
            return 503, {"ok": False, "transport_used": "agentapi", "error": str(exc)}
    return 503, {"ok": False, "code": "NO_ACTIVE_LS", "error": ls_err or "No active Desktop LS credentials or agentapi binary available"}


def handle_crosstalk_create(ctrl: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """Serve `POST /api/crosstalk/create` (operator_token-only) creating a visible conversation."""
    prompt = str(body.get("prompt")) if body.get("prompt") is not None else ""
    if not prompt.strip():
        return 400, {"ok": False, "error": "Field 'prompt' must not be empty"}
    raw_tags = body.get("tags")
    if raw_tags is not None and not isinstance(raw_tags, list):
        return 400, {"ok": False, "error": "Field 'tags' must be a list of strings"}
    tags = [str(t).strip() for t in (raw_tags or []) if str(t).strip()]
    title, project_id, model = str(body.get("title") or "Fleet Dispatch").strip() or "Fleet Dispatch", str(body.get("project_id") or "").strip(), str(body.get("model") or "").strip()
    allowed, reason, guard_err = validate_crosstalk_guards(hop=1, max_hops=MAX_CROSSTALK_HOPS, raw_text=f"{title}\n{prompt}")
    if not allowed:
        return 422, {"ok": False, "blocked": True, "reason": reason or "guard_blocked", "error": guard_err or "Crosstalk create blocked"}
    sanitized_prompt, redaction = sanitize_crosstalk_payload(prompt)
    sanitized_title, title_redaction = sanitize_crosstalk_payload(title)
    if redaction.get("dirtyroom_detected") or title_redaction.get("dirtyroom_detected"):
        return 422, {"ok": False, "blocked": True, "reason": "dirtyroom_leakage", "redaction": redaction, "error": "Outbound prompt referenced `.dirtyroom/` and was blocked cleanly."}
    title = sanitized_title.strip() or "Fleet Dispatch"
    if ctrl._create_handler is not None:
        try:
            res = ctrl._create_handler(prompt=sanitized_prompt, title=title, project_id=project_id, model=model, tags=tags)
        except Exception as exc:  # noqa: BLE001 — return structured JSON error
            return 500, {"ok": False, "redaction": redaction, "error": f"Crosstalk create failed: {exc}"}
        if not isinstance(res, dict):
            return 422, {"ok": False, "redaction": redaction, "error": "Unexpected crosstalk create result"}
        conv = res.get("conversation") if isinstance(res.get("conversation"), dict) else {}
        cid, transport = str(res.get("conversation_id") or res.get("conversationId") or res.get("id") or conv.get("id") or "").strip(), str(res.get("transport_used") or "ls_connect").strip()
        if bool(res.get("ok") or res.get("success")) and cid:
            return 200, {"ok": True, "conversation_id": cid, "transport_used": transport, "redaction": redaction, "result": res}
        return int(res.get("http_status") or 422), {"ok": False, "conversation_id": cid, "transport_used": transport, "redaction": redaction, "result": res, "error": str(res.get("error") or "Crosstalk create failed")}
    status, res = _create_via_ls_or_agentapi(sanitized_prompt, title=title, project_id=project_id, model=model, tags=tags)
    res["redaction"] = redaction
    return status, res


def handle_crosstalk_send(ctrl: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """Run D6 guards + secret redaction and steer a target Antigravity thread via sidecar LS/agentapi."""
    target_cid, message = str(body.get("target_cid") or "").strip(), (str(body.get("message")) if body.get("message") is not None else "")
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
    title, caller_cid = str(body.get("title") or "").strip() or None, str(body.get("caller_cid") or "").strip() or None
    intent, from_project, dry_run = str(body.get("intent") or "fleet_send").strip() or "fleet_send", str(body.get("from_project") or "").strip() or None, bool(body.get("dry_run", False))
    allowed, reason, guard_err = validate_crosstalk_guards(hop=hop, max_hops=max_hops, caller_cid=caller_cid, target_cid=target_cid, from_project=from_project, artifacts=artifacts, raw_text=message)
    if not allowed:
        return 422, {"ok": False, "blocked": True, "reason": reason or "guard_blocked", "target_cid": target_cid, "error": guard_err or "Crosstalk send blocked"}
    sanitized_msg, redaction = sanitize_crosstalk_payload(message)
    if redaction.get("dirtyroom_detected"):
        return 422, {"ok": False, "blocked": True, "reason": "dirtyroom_leakage", "target_cid": target_cid, "redaction": redaction, "error": "Outbound message referenced `.dirtyroom/` and was blocked cleanly."}
    steer_fn = ctrl._steer_handler if ctrl._steer_handler is not None else steer_conversation
    try:
        res = steer_fn(target_cid, sanitized_msg, title=title, caller_cid=caller_cid, intent=intent, hop=hop, max_hops=max_hops, transport="auto", dry_run=dry_run)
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


def _find_subswarm_worker_target(members: Sequence[Mapping[str, Any]], fleet: Optional[Mapping[str, Any]], member_name: str, app_data_roots: Optional[Sequence[Union[str, Path]]]) -> Tuple[str, str, bool]:
    sub_map, _ = collect_member_subswarms(members, fleet, app_data_roots=app_data_roots)
    for parent_mem in members:
        sub = sub_map.get(str(parent_mem.get("name") or ""))
        for worker in (sub.get("workers") if isinstance(sub, Mapping) else None) or ():
            if isinstance(worker, Mapping) and str(worker.get("name") or "") == member_name:
                is_local = bool(parent_mem.get("local"))
                return str(parent_mem.get("node_alias") or ("local" if is_local else "")).strip(), str(worker.get("conversation_id") or "").strip(), is_local
    return "", "", False


def _is_node_alias_local(ctrl: Any, node_alias: str) -> bool:
    if node_alias.lower() in LOCAL_NODE_ALIASES:
        return True
    nodes_snap = ctrl._read_nodes_snapshot()[0]
    anchor = str(nodes_snap.get("anchor") or "").strip()
    if anchor and node_alias == anchor:
        return True
    for nd in nodes_snap.get("nodes") or ():
        if isinstance(nd, Mapping) and str(nd.get("alias") or "") == node_alias and bool(nd.get("is_local")):
            return True
    return False


def _resolve_steer_target(ctrl: Any, eff_id: Optional[str], body: Dict[str, Any]) -> Tuple[str, str, str, bool]:
    node_alias, target_cid = str(body.get("node_alias") or "").strip(), str(body.get("target_cid") or "").strip()
    member_name, is_local = str(body.get("member_name") or body.get("member") or body.get("name") or "").strip(), False
    if eff_id and member_name and (not target_cid or not node_alias):
        fleet, members = ctrl.board_db.get_fleet(eff_id), ctrl.board_db.list_members(eff_id)
        mem = next((m for m in members if str(m.get("name") or "") == member_name), None)
        if mem is not None:
            is_local = bool(mem.get("local"))
            node_alias = node_alias or str(mem.get("node_alias") or ("local" if is_local else "")).strip()
            target_cid = target_cid or str(mem.get("conversation_id") or "").strip()
        else:
            sub_alias, sub_cid, sub_local = _find_subswarm_worker_target(members, fleet, member_name, ctrl._app_data_roots)
            node_alias, target_cid, is_local = node_alias or sub_alias, target_cid or sub_cid, is_local or sub_local
        if not target_cid and member_name == "coordinator" and isinstance(fleet, Mapping):
            target_cid, is_local = str(fleet.get("coordinator_cid") or "").strip(), True
    return node_alias, target_cid, member_name, (is_local or _is_node_alias_local(ctrl, node_alias))


def _touch_wake_sentinel_safe(board_db: Any, fleet_id: str, seq: int) -> bool:
    db_path = getattr(board_db, "db_path", None)
    raw = str(db_path).strip() if isinstance(db_path, (str, Path)) else ""
    if not raw or raw == ":memory:" or raw.startswith("file::memory:"):
        return False
    sentinel = Path(raw).parent / "board_wake.seq"
    try:
        if sentinel.parent.is_dir() and not sentinel.is_symlink():
            atomic_write_text(sentinel, f"{fleet_id}:{int(seq)}\n", mode=0o600, fsync=False, reject_symlink=True)  # agyis: no-mutant fsync hint is durability-equivalent
            return True
    except OSError:
        pass
    return False


def _handle_action_steer_board_post(ctrl: Any, eff_id: str, member_name: str, node_alias: str, message: str, *, dry_run: bool, channel: str, t0: float) -> Tuple[int, Dict[str, Any]]:
    lat = lambda: round((time.monotonic() - t0) * 1000.0, 1)  # noqa: E731
    allowed, reason, guard_err = validate_crosstalk_guards(hop=1, max_hops=MAX_CROSSTALK_HOPS, target_cid=f"member:{member_name}", raw_text=message)
    if not allowed:
        return 422, {"ok": False, "action": "steer", "route": "board_post", "blocked": True, "reason": reason or "guard_blocked", "node_alias": node_alias, "member_name": member_name, "latency_ms": lat(), "error": guard_err or "Steer blocked"}
    sanitized_msg, redaction = sanitize_crosstalk_payload(message)
    if redaction.get("dirtyroom_detected"):
        return 422, {"ok": False, "action": "steer", "route": "board_post", "blocked": True, "reason": "dirtyroom_leakage", "node_alias": node_alias, "member_name": member_name, "latency_ms": lat(), "redaction": redaction, "error": "Outbound steer message referenced `.dirtyroom/` and was blocked cleanly."}
    mention_re = re.compile(rf"^@{re.escape(member_name)}(?:\b|$)", re.IGNORECASE)
    post_text = sanitized_msg if mention_re.match(sanitized_msg.strip()) else f"@{member_name} {sanitized_msg}"
    if dry_run:
        return 200, {"ok": True, "action": "steer", "route": "board_post", "transport_used": "dry_run", "dry_run": True, "fleet_id": eff_id, "node_alias": node_alias, "target_cid": "", "member_name": member_name, "preview_text": post_text, "redaction": redaction, "latency_ms": lat()}
    try:
        msg = ctrl.board_db.post_message(eff_id, "operator", post_text, channel=channel, kind="post")
    except ValueError as exc:
        return 400, {"ok": False, "action": "steer", "route": "board_post", "error": str(exc)}
    seq = int(msg.get("seq") or 0)
    _touch_wake_sentinel_safe(ctrl.board_db, eff_id, seq)
    ctrl.publish_tick(eff_id, head_seq=seq, kind="action:steer")
    return 200, {"ok": True, "action": "steer", "route": "board_post", "transport_used": "board_post", "fleet_id": eff_id, "node_alias": node_alias, "target_cid": "", "member_name": member_name, "seq": seq, "message": msg, "redaction": redaction, "latency_ms": lat()}


def _handle_action_steer(ctrl: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    t0 = time.monotonic()
    message = str(body.get("message")) if body.get("message") is not None else ""
    if not message.strip():
        return 400, {"ok": False, "action": "steer", "error": "Field 'message' must not be empty for steer"}
    eff_id = _resolve_existing_fleet(ctrl.board_db, str(body.get("fleet_id") or "").strip() or None)
    node_alias, target_cid, member_name, is_local = _resolve_steer_target(ctrl, eff_id, body)
    dry_run = bool(body.get("dry_run", False))
    if not target_cid:
        if eff_id and member_name and ctrl.board_db.get_member(eff_id, member_name) is not None:
            return _handle_action_steer_board_post(ctrl, eff_id, member_name, node_alias, message, dry_run=dry_run, channel=str(body.get("channel") or "main").strip() or "main", t0=t0)
        return 400, {"ok": False, "action": "steer", "error": "Unable to resolve 'target_cid' for steer"}
    if is_local:
        status, res = handle_crosstalk_send(ctrl, {"target_cid": target_cid, "message": message, "dry_run": dry_run, "intent": "ui_steer", "title": str(body.get("title") or "").strip()})
        out = {**res, "action": "steer", "route": "local", "node_alias": node_alias or "local", "member_name": member_name, "latency_ms": round((time.monotonic() - t0) * 1000.0, 1)}
        if status == 200 and out.get("ok"):
            ctrl.publish_tick(eff_id or "", kind="action:steer")
        return status, out
    allowed, reason, guard_err = validate_crosstalk_guards(hop=1, max_hops=MAX_CROSSTALK_HOPS, target_cid=target_cid, raw_text=message)
    if not allowed:
        return 422, {"ok": False, "action": "steer", "blocked": True, "reason": reason or "guard_blocked", "node_alias": node_alias, "target_cid": target_cid, "latency_ms": round((time.monotonic() - t0) * 1000.0, 1), "error": guard_err or "Steer blocked"}
    sanitized_msg, redaction = sanitize_crosstalk_payload(message)
    if redaction.get("dirtyroom_detected"):
        return 422, {"ok": False, "action": "steer", "blocked": True, "reason": "dirtyroom_leakage", "node_alias": node_alias, "target_cid": target_cid, "latency_ms": round((time.monotonic() - t0) * 1000.0, 1), "redaction": redaction, "error": "Outbound steer message referenced `.dirtyroom/` and was blocked cleanly."}
    try:
        res = ctrl._remote_steer_handler(node_alias, target_cid, sanitized_msg, dry_run=dry_run, member_name=member_name, fleet_id=eff_id or "") if ctrl._remote_steer_handler is not None else send_to_remote_conversation(node_alias, target_cid, sanitized_msg, intent="ui_steer", dry_run=dry_run)
    except Exception as exc:  # noqa: BLE001 — return structured JSON error
        return 500, {"ok": False, "action": "steer", "route": "remote", "node_alias": node_alias, "target_cid": target_cid, "latency_ms": round((time.monotonic() - t0) * 1000.0, 1), "error": f"Remote steer failed: {exc}"}
    ok = bool(isinstance(res, dict) and (res.get("ok") or res.get("success")))
    out = {"ok": ok, "action": "steer", "route": "remote", "node_alias": node_alias, "target_cid": target_cid, "member_name": member_name, "transport_used": str((res.get("transport_used") if isinstance(res, dict) else "") or ""), "latency_ms": round((time.monotonic() - t0) * 1000.0, 1), "redaction": redaction, "result": res}
    if ok:
        ctrl.publish_tick(eff_id or "", kind="action:steer")
    else:
        out["error"] = str((res.get("error") if isinstance(res, dict) else "") or "Remote steer failed")
    return (200 if ok else 422), out


def _handle_action_kill(ctrl: Any, eff_id: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    member_name = str(body.get("member_name") or body.get("member") or body.get("name") or "").strip()
    if not member_name:
        return 400, {"ok": False, "error": "Field 'member_name' is required for kill"}
    reason, force = str(body.get("reason") or "killed via Fleet Board").strip(), bool(body.get("force", False))
    if ctrl._kill_handler is not None:
        res = ctrl._kill_handler(eff_id, member_name, reason=reason)
        if res is None:
            return 404, {"ok": False, "error": f"Member {member_name!r} not found"}
        ctrl.publish_tick(eff_id, kind="action:kill")
        return 200, {"ok": True, "action": "kill", "fleet_id": eff_id, "member": res}
    existing = ctrl.board_db.get_member(eff_id, member_name)
    if existing is None:
        return 404, {"ok": False, "error": f"Member {member_name!r} not found"}
    unlanded_warning = ""
    if str(existing.get("workspace_mode") or "").strip().lower() == "share" and not force:
        is_landed = any(str(h.get("worker_name") or "").strip().lower() == member_name.lower() and str(h.get("status") or "").strip().lower() in {"landed", "merged"} for h in ctrl.board_db.list_harvests(eff_id))
        if not is_landed:
            unlanded_warning = f"Worker {member_name!r} uses workspace='share' ({str(existing.get('branch_name') or 'unlanded').strip()}) and has not been landed yet."
    kill_requested_at = utc_now_iso(strip_microseconds=True)
    res = ctrl.board_db.mark_member_killed(eff_id, member_name, reason=reason)
    if res is None:
        return 404, {"ok": False, "error": f"Member {member_name!r} not found"}
    meta_patch: Dict[str, Any] = {"kill_requested_at": kill_requested_at, "kill_reason": reason, "kill_force": force, **({"unlanded_share_warning": unlanded_warning} if unlanded_warning else {})}
    if (updated := ctrl.board_db.update_member_activity(eff_id, member_name, metadata_patch=meta_patch)) is not None:
        res = updated
    control_msg = ctrl.board_db.post_message(eff_id, "operator", f"[control:kill] @{member_name} ({reason})", channel="main", kind="control")
    seq = int(control_msg.get("seq") or 0)
    _touch_wake_sentinel_safe(ctrl.board_db, eff_id, seq)
    ctrl.publish_tick(eff_id, head_seq=seq, kind="action:kill")
    return 200, {"ok": True, "action": "kill", "fleet_id": eff_id, "member": res, "kill_requested_at": kill_requested_at, "control_message": control_msg, **({"warning": unlanded_warning, "unlanded_share_warning": True} if unlanded_warning else {})}


def _handle_action_model(ctrl: Any, eff_id: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    member_name = str(body.get("member_name") or body.get("member") or body.get("name") or "").strip()
    if not member_name:
        return 400, {"ok": False, "action": "model", "error": "Field 'member_name' is required for model"}
    model = str(body.get("model") or "").strip()
    if not model or len(model) > 120 or any(ch in model for ch in ("\r", "\n", "\x00")):
        return 400, {"ok": False, "action": "model", "error": "Field 'model' must be a non-empty single-line string (<=120 chars)"}
    effort, reason, force = str(body.get("effort") or "").strip(), str(body.get("reason") or "").strip(), bool(body.get("force", False))
    existing = ctrl.board_db.get_member(eff_id, member_name)
    if existing is None:
        return 404, {"ok": False, "action": "model", "error": f"Member {member_name!r} not found"}
    if str(existing.get("state") or "").strip().lower() == "killed":
        return 409, {"ok": False, "action": "model", "fleet_id": eff_id, "member_name": member_name, "error": f"Member {member_name!r} is killed and cannot switch models"}
    if (model_handler := getattr(ctrl, "_model_handler", None)) is not None:
        res = model_handler(eff_id, member_name, model=model, effort=effort, reason=reason, force=force)
        if res is None:
            return 404, {"ok": False, "action": "model", "error": f"Member {member_name!r} not found"}
        if isinstance(res, dict) and res.get("ok") is False:
            return int(res.get("http_status") or 422), {**res, "ok": False, "action": "model"}
        ctrl.publish_tick(eff_id, kind="action:model")
        return 200, {"ok": True, "action": "model", "fleet_id": eff_id, "member_name": member_name, "model": model, "effort": effort, "member": res}
    switched_at = utc_now_iso(strip_microseconds=True)
    meta_patch: Dict[str, Any] = {"model_switched_at": switched_at, "previous_model": str(existing.get("model") or ""), "model_switch_force": force, **({"effort": effort} if effort else {}), **({"model_switch_reason": reason} if reason else {})}
    updated = ctrl.board_db.update_member_activity(eff_id, member_name, requested_model=model, metadata_patch=meta_patch) or existing
    detail = f"{model}{f' effort={effort}' if effort else ''}{f' ({reason})' if reason else ''}"
    control_msg = ctrl.board_db.post_message(eff_id, "operator", f"[control:model] @{member_name} -> {detail}", channel="main", kind="control")
    seq = int(control_msg.get("seq") or 0)
    _touch_wake_sentinel_safe(ctrl.board_db, eff_id, seq)
    ctrl.publish_tick(eff_id, head_seq=seq, kind="action:model")
    return 200, {"ok": True, "action": "model", "fleet_id": eff_id, "member_name": member_name, "model": model, "effort": effort, "member": updated, "model_switched_at": switched_at, "control_message": control_msg}


def _handle_action_suspend(ctrl: Any, eff_id: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    member_name = str(body.get("member_name") or body.get("member") or body.get("name") or "").strip()
    if not member_name:
        return 400, {"ok": False, "action": "suspend", "error": "Field 'member_name' is required for suspend"}
    reason, existing = str(body.get("reason") or "suspended via Fleet Board").strip(), ctrl.board_db.get_member(eff_id, member_name)
    if existing is None:
        return 404, {"ok": False, "action": "suspend", "error": f"Member {member_name!r} not found"}
    if str(existing.get("state") or "").strip().lower() == "killed":
        return 409, {"ok": False, "action": "suspend", "fleet_id": eff_id, "member_name": member_name, "error": f"Member {member_name!r} is killed and cannot be suspended"}
    if (suspend_handler := getattr(ctrl, "_suspend_handler", None)) is not None:
        res = suspend_handler(eff_id, member_name, reason=reason)
        if res is None:
            return 404, {"ok": False, "action": "suspend", "error": f"Member {member_name!r} not found"}
        if isinstance(res, dict) and res.get("ok") is False:
            return int(res.get("http_status") or 422), {**res, "ok": False, "action": "suspend"}
        ctrl.publish_tick(eff_id, kind="action:suspend")
        return 200, {"ok": True, "action": "suspend", "fleet_id": eff_id, "member_name": member_name, "member": res}
    suspend_requested_at = utc_now_iso(strip_microseconds=True)
    updated = ctrl.board_db.update_member_activity(eff_id, member_name, state="stopped", activity=f"suspended: {reason}" if reason else "suspended", metadata_patch={"suspend_requested_at": suspend_requested_at, "suspend_reason": reason}) or existing
    control_msg = ctrl.board_db.post_message(eff_id, "operator", f"[control:suspend] @{member_name} ({reason})", channel="main", kind="control")
    seq = int(control_msg.get("seq") or 0)
    _touch_wake_sentinel_safe(ctrl.board_db, eff_id, seq)
    ctrl.publish_tick(eff_id, head_seq=seq, kind="action:suspend")
    return 200, {"ok": True, "action": "suspend", "fleet_id": eff_id, "member_name": member_name, "member": updated, "suspend_requested_at": suspend_requested_at, "control_message": control_msg}


def _handle_action_revive(ctrl: Any, eff_id: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    member_name = str(body.get("member_name") or body.get("member") or body.get("name") or "").strip()
    if not member_name:
        return 400, {"ok": False, "action": "revive", "error": "Field 'member_name' is required for revive"}
    raw_msg, model = str(body.get("message") or "").strip(), str(body.get("model") or "").strip()
    if model and (len(model) > 120 or any(ch in model for ch in ("\r", "\n", "\x00"))):
        return 400, {"ok": False, "action": "revive", "error": "Field 'model' must be a single-line string (<=120 chars)"}
    existing = ctrl.board_db.get_member(eff_id, member_name)
    if existing is None:
        return 404, {"ok": False, "action": "revive", "error": f"Member {member_name!r} not found"}
    if str(existing.get("state") or "").strip().lower() == "killed":
        return 409, {"ok": False, "action": "revive", "fleet_id": eff_id, "member_name": member_name, "error": f"Member {member_name!r} is killed and cannot be revived"}
    sanitized_msg, redaction = "", {}
    if raw_msg:
        allowed, reason, guard_err = validate_crosstalk_guards(hop=1, max_hops=MAX_CROSSTALK_HOPS, target_cid=f"member:{member_name}", raw_text=raw_msg)
        if not allowed:
            return 422, {"ok": False, "action": "revive", "blocked": True, "reason": reason or "guard_blocked", "fleet_id": eff_id, "member_name": member_name, "error": guard_err or "Revive blocked"}
        sanitized_msg, redaction = sanitize_crosstalk_payload(raw_msg)
        if redaction.get("dirtyroom_detected"):
            return 422, {"ok": False, "action": "revive", "blocked": True, "reason": "dirtyroom_leakage", "fleet_id": eff_id, "member_name": member_name, "redaction": redaction, "error": "Outbound revive message referenced `.dirtyroom/` and was blocked cleanly."}
    if (revive_handler := getattr(ctrl, "_revive_handler", None)) is not None:
        res = revive_handler(eff_id, member_name, message=sanitized_msg, model=model)
        if res is None:
            return 404, {"ok": False, "action": "revive", "error": f"Member {member_name!r} not found"}
        if isinstance(res, dict) and res.get("ok") is False:
            return int(res.get("http_status") or 422), {**res, "ok": False, "action": "revive"}
        ctrl.publish_tick(eff_id, kind="action:revive")
        return 200, {"ok": True, "action": "revive", "fleet_id": eff_id, "member_name": member_name, "member": res, "redaction": redaction}
    revive_requested_at = utc_now_iso(strip_microseconds=True)
    next_state = "working" if str(existing.get("state") or "").strip().lower() == "working" else "waiting"
    rev_meta: Dict[str, Any] = {"revive_requested_at": revive_requested_at, "cursor_halted_at": "", "cursor_halted_read_seq": -1, "steps_at_last_read": int(existing.get("steps") or 0), "tokens_at_last_read": int(existing.get("tokens_used") or 0), **({"revive_model": model} if model else {})}
    updated = ctrl.board_db.update_member_activity(eff_id, member_name, state=next_state, activity="revive requested", requested_model=model or None, metadata_patch=rev_meta) or existing
    mention_re = re.compile(rf"^@{re.escape(member_name)}(?:\b|$)", re.IGNORECASE)
    body_text = sanitized_msg if (sanitized_msg and mention_re.match(sanitized_msg)) else f"@{member_name} {sanitized_msg or 'revive requested'}"
    revive_msg = ctrl.board_db.post_message(eff_id, "operator", f"[control:revive] {body_text}", channel="main", kind="post")
    seq = int(revive_msg.get("seq") or 0)
    _touch_wake_sentinel_safe(ctrl.board_db, eff_id, seq)
    ctrl.publish_tick(eff_id, head_seq=seq, kind="action:revive")
    return 200, {"ok": True, "action": "revive", "fleet_id": eff_id, "member_name": member_name, "member": updated, "revive_requested_at": revive_requested_at, "seq": seq, "message": revive_msg, "redaction": redaction}


def _collect_member_log_data(mem: Mapping[str, Any], messages: Sequence[Mapping[str, Any]], member_name: str) -> Tuple[str, Dict[str, Any], List[Dict[str, Any]], List[str]]:
    def _scrub(raw: Any, cap: int = 320) -> str:
        txt = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str("" if raw is None else raw))
        return sanitize_crosstalk_payload(txt)[0].strip()[:cap]

    meta = mem.get("metadata") if isinstance(mem.get("metadata"), Mapping) else {}
    excerpts: Dict[str, Any] = {}
    lines: List[str] = []
    clean_act = _scrub(sanitize_activity(mem.get("activity", "")), 200)
    if clean_act:
        lines.append(f"[activity] {clean_act}")
    for key in _MEMBER_LOG_META_KEYS:
        val = meta.get(key)
        if not val and val is not False:
            continue
        if isinstance(val, list):
            items = [_scrub(x, 240) for x in val[-40:]]
            items = [x for x in items if x]
            if items:
                excerpts[key] = items
                lines.extend(f"[{key}] {x}" for x in items)
        elif isinstance(val, (str, int, float, bool)):
            cv = _scrub(val, 400)
            if cv:
                excerpts[key] = cv
                lines.extend(f"[{key}] {ln.strip()[:240]}" for ln in cv.splitlines()[:20] if ln.strip())
    low_m, events = member_name.lower(), []
    for msg in messages:
        ag = str(msg.get("agent", ""))
        mentions = {str(x).lower() for x in msg.get("mentions", ())}
        raw_txt = str(msg.get("text", ""))
        if ag.lower() == low_m or low_m in mentions or f"@{low_m}" in raw_txt.lower():
            ct = _scrub(raw_txt, 240)
            ev = {"seq": int(msg.get("seq", 0)), "ts": str(msg.get("created_at", "")), "agent": ag, "kind": str(msg.get("kind", "post")), "channel": str(msg.get("channel", "main")), "text": ct}
            events.append(ev)
            lines.append(f"[#{ev['seq']} {ag} {ev['kind']}] {ct}")
    return clean_act, excerpts, events, lines


def handle_member_logs(ctrl: Any, query: Dict[str, List[str]]) -> Tuple[int, Dict[str, Any]]:
    """Serve read-only UI-authenticated `GET /api/member/logs` (<=200 lines, <=16 KiB, sanitized)."""
    member_name = next((query[k][0].strip() for k in ("member", "member_name", "name") if query.get(k)), "")
    if not member_name or ".." in member_name or not _SAFE_MEMBER_NAME_RE.match(member_name):
        return 400, {"ok": False, "error": "Invalid or missing 'member' query parameter"}
    req_fleet = (query.get("fleet_id", [""])[0]).strip() or None
    eff_id = _resolve_existing_fleet(ctrl.board_db, req_fleet)
    if not eff_id:
        return 404, {"ok": False, "error": f"Unknown fleet_id: {req_fleet!r}"}
    mem = ctrl.board_db.get_member(eff_id, member_name)
    if mem is None:
        return 404, {"ok": False, "error": f"Member {member_name!r} not found"}
    try:
        max_lines = max(1, min(MAX_MEMBER_LOGS_LINES, int(query.get("lines", ["80"])[0].strip())))
    except ValueError:
        max_lines = 80
    clean_act, excerpts, events, lines = _collect_member_log_data(mem, ctrl.board_db.read_messages(eff_id, limit=MAX_MEMBER_LOGS_LINES), member_name)
    truncated = len(lines) > max_lines or len(events) > max_lines
    lines, events = lines[-max_lines:], events[-max_lines:]
    payload: Dict[str, Any] = {
        "ok": True, "fleet_id": eff_id, "member": member_name, "state": str(mem.get("state", "")),
        "model": str(mem.get("model", "")), "activity": clean_act, "last_seen": str(mem.get("last_seen", "")),
        "metadata_excerpts": excerpts, "events": events, "lines": lines,
        "line_count": len(lines), "max_lines": max_lines, "truncated": truncated,
    }
    while len(json.dumps(payload, separators=(",", ":")).encode("utf-8")) > MAX_MEMBER_LOGS_BYTES:
        payload["truncated"] = True
        if len(payload["events"]) > 1:
            payload["events"] = payload["events"][max(1, len(payload["events"]) // 2):]
        elif len(payload["lines"]) > 1:
            payload["lines"] = payload["lines"][max(1, len(payload["lines"]) // 2):]
            payload["line_count"] = len(payload["lines"])
        elif payload["metadata_excerpts"]:
            payload["metadata_excerpts"].pop(next(iter(payload["metadata_excerpts"])))
        else:
            payload["events"], payload["lines"] = [], ([payload["lines"][-1][:256]] if payload["lines"] else [])
            payload["line_count"] = len(payload["lines"])
            break
    return 200, payload


def handle_action(ctrl: Any, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """Dispatch UI-authenticated `/api/action` mutations (`kill`, `land`, `recover`, `steer`, `model`, `suspend`, `revive`)."""
    action = str(body.get("action") or "").strip().lower()
    if action not in {"kill", "land", "recover", "steer", "model", "suspend", "revive"}:
        return 400, {"ok": False, "error": f"Unsupported action {action!r}; expected kill, land, recover, steer, model, suspend, or revive"}
    if action == "steer":
        return _handle_action_steer(ctrl, body)
    if action == "recover":
        node_alias = str(body.get("node_alias") or body.get("node") or "").strip()
        if not node_alias:
            return 400, {"ok": False, "error": "Field 'node_alias' (or 'node') is required for recover"}
        res = ctrl._recover_handler(node_alias) if ctrl._recover_handler is not None else recover_node(node_alias)
        ok = bool(isinstance(res, dict) and res.get("ok"))
        if ok:
            ctrl.publish_tick("", kind="action:recover")
        return (200 if ok else 422), {"ok": ok, "action": "recover", "node_alias": node_alias, "result": res, **({} if ok else {"error": str((res.get("error") if isinstance(res, dict) else "") or "recover failed")})}
    req_fleet = str(body.get("fleet_id") or "").strip() or None
    eff_id = _resolve_existing_fleet(ctrl.board_db, req_fleet)
    if not eff_id:
        return 404, {"ok": False, "error": f"Unknown fleet_id: {req_fleet!r}"}
    dispatch = {"kill": _handle_action_kill, "model": _handle_action_model, "suspend": _handle_action_suspend, "revive": _handle_action_revive}
    if action in dispatch:
        return dispatch[action](ctrl, eff_id, body)
    worker_name = str(body.get("worker_name") or body.get("member_name") or body.get("name") or "").strip()
    if not worker_name:
        return 400, {"ok": False, "error": "Field 'worker_name' is required for land"}
    run_certify, repo_root = bool(body.get("run_certify", False)), body.get("repo_root")
    res = ctrl._land_handler(eff_id, worker_name, run_certify=run_certify, repo_root=repo_root) if ctrl._land_handler is not None else land_fleet_worker(ctrl.board_db, eff_id, worker_name, repo_root=repo_root, run_certify=run_certify)
    ok = bool(isinstance(res, dict) and res.get("ok"))
    if ok:
        ctrl.publish_tick(eff_id, kind="action:land")
    return (200 if ok else 422), {"ok": ok, "action": "land", "fleet_id": eff_id, "worker_name": worker_name, "result": res, **({} if ok else {"error": str((res.get("error") if isinstance(res, dict) else "") or "land failed")})}


__all__ = [
    "LOCAL_NODE_ALIASES", "MAX_MEMBER_LOGS_BYTES", "MAX_MEMBER_LOGS_LINES", "_enrich_fleet_snapshot",
    "attach_subswarms_to_snapshot", "collect_member_subswarms", "handle_action", "handle_crosstalk_create",
    "handle_crosstalk_send", "handle_crosstalk_swarms", "handle_crosstalk_threads", "handle_member_logs", "handle_sse_events",
]
