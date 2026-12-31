# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Cross-Host Fleet Conversation Discovery & Steering (`harness/fleet/remote_steer.py`).

Steers live Desktop/CLI Antigravity conversations on local or remote Ring 3 nodes
through each host's loopback `fleet_board` sidecar:
- Local anchor nodes call `discover_active_broker(..., include_operator_token=True)`
  and loopback `remote_crosstalk_{threads,send}` directly.
- Remote SSH nodes stream a JSON request over ControlMaster SSH `stdin` to the
  externalized stdlib `sidecar_crosstalk_bridge.py` (`python3 -s -c`), reading
  `operator_token` strictly on the target host from `0600 broker.json`.
"""

from __future__ import annotations

import http.client
import importlib.resources
import json
import math
from pathlib import Path
import shlex
import subprocess
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union
from urllib.parse import urlencode, urlparse

from harness.crosstalk.crosstalk_baton import (
    MAX_CROSSTALK_HOPS,
    load_checkpoint_attachment,
    resolve_origin_model_tier,
    serialize_crosstalk_envelope,
    validate_crosstalk_guards,
)
from harness.delivery.git_hygiene import configure_git_exclude
from harness.fleet.board_client import (
    LOOPBACK_HOST,
    MAX_RESPONSE_BYTES,
    discover_active_broker,
    remote_crosstalk_send,
    remote_crosstalk_threads,
)
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode, load_manifest
from harness.fleet.win_probes import (
    build_win_python_stdin_runner_command,
    is_windows_node,
    run_local_shell,
)
from harness.remote.runner import RemoteRunner
from harness.telemetry.redaction import sanitize_crosstalk_payload
from harness.utils.git import find_git_root
from harness.utils.paths import safe_cwd
from harness.utils.state import atomic_write_text, utc_now_iso

SIDECAR_NOT_RUNNING_CODE = "SIDECAR_NOT_RUNNING"
REMOTE_PATH_EXPORT = 'export PATH="$HOME/.local/bin:$HOME/.gemini/antigravity/bin:$HOME/.gemini/antigravity-cli/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"'
FLEET_LEDGER_SUBDIR = ".agents/artifacts/fleet"
VALID_SURFACES = frozenset({"all", "desktop", "cli"})
LocalExecRunner = Callable[[str, Optional[str], float], subprocess.CompletedProcess[str]]


def _with_remote_path(cmd: str) -> str:
    stripped = cmd.lstrip()
    if not stripped or stripped.startswith(REMOTE_PATH_EXPORT):
        return cmd
    return f"{REMOTE_PATH_EXPORT}; {cmd}"


def _load_bridge_script() -> str:
    return (
        importlib.resources.files("harness.fleet.assets")
        .joinpath("sidecar_crosstalk_bridge.py")
        .read_text(encoding="utf-8")
    )


def _build_bridge_command() -> str:
    return f"python3 -s -c {shlex.quote(_load_bridge_script())}"


def _resolve_node(
    node_alias: str, *, manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None, workspace_root: Optional[Union[str, Path]] = None,
) -> Tuple[Optional[FleetNode], Optional[Dict[str, Any]]]:
    alias = (node_alias or "").strip()
    if not alias:
        return None, {"ok": False, "node": "", "code": "UNKNOWN_NODE", "error": "Target node alias must not be empty."}
    eff_manifest = manifest or load_manifest(manifest_path, workspace_root=workspace_root)
    node = eff_manifest.get_node(alias)
    if node is None:
        return None, {"ok": False, "node": alias, "code": "UNKNOWN_NODE", "error": f"Unknown fleet node: {alias!r}"}
    if not node.enabled:
        return None, {"ok": False, "node": node.alias, "code": "NODE_DISABLED", "error": f"Fleet node {node.alias!r} is disabled."}
    return node, None


def _parse_bridge_json(raw_stdout: str) -> Optional[Dict[str, Any]]:
    text = (raw_stdout or "").strip()
    if not text:
        return None
    for candidate in (text, *reversed(text.splitlines())):
        cand = candidate.strip()
        if cand.startswith("{") and cand.endswith("}"):
            try:
                parsed = json.loads(cand)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
    return None


def _clamp_timeout(raw: Any, *, default: float = 15.0, low: float = 1.0, high: float = 300.0) -> float:
    if raw is None or isinstance(raw, bool):
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(low, min(high, val)) if math.isfinite(val) else default


def _invoke_bridge(
    node: FleetNode, request_obj: Dict[str, Any], *,
    runner: Optional[RemoteRunner] = None, local_runner: Optional[LocalExecRunner] = None, timeout: float = 15.0,
) -> Tuple[int, Dict[str, Any]]:
    win_node = is_windows_node(node)
    cmd = (
        build_win_python_stdin_runner_command(_load_bridge_script(), script_name="<bridge>")
        if win_node
        else _build_bridge_command()
    )
    stdin_json = json.dumps(request_obj, separators=(",", ":"))
    eff_timeout = _clamp_timeout(timeout, default=15.0)
    ssh_timeout = max(5, int(round(eff_timeout)) + 5)
    if node.is_local:
        proc = (
            local_runner(cmd, stdin_json, eff_timeout)
            if local_runner is not None
            else run_local_shell(cmd, is_windows=win_node, input_text=stdin_json, timeout=eff_timeout)
        )
    else:
        eff_runner = runner or RemoteRunner(default_timeout=ssh_timeout)
        remote_cmd = cmd if win_node else _with_remote_path(cmd)
        proc = eff_runner.run(
            target=node.ssh_host, remote_cmd=remote_cmd, input=stdin_json,
            port=node.ssh_port, timeout=ssh_timeout, login_shell=False, capture_output=True, text=True,
        )
    parsed = _parse_bridge_json(proc.stdout or "")
    if parsed is not None:
        if proc.returncode == 42:
            parsed["ok"] = False
            parsed.setdefault("code", SIDECAR_NOT_RUNNING_CODE)
        return proc.returncode, parsed
    err_txt = (proc.stderr or proc.stdout or f"Sidecar bridge exited with code {proc.returncode}").strip()[:400]
    if proc.returncode == 42:
        return 42, {"ok": False, "code": SIDECAR_NOT_RUNNING_CODE, "error": err_txt or f"No live sidecar on {node.alias!r}."}
    return proc.returncode, {"ok": False, "code": "SSH_UNREACHABLE" if proc.returncode == 255 else "BRIDGE_FAILED", "error": err_txt}


def _not_running_response(node: FleetNode, transport: str) -> Dict[str, Any]:
    return {
        "ok": False, "node": node.alias, "ssh_host": node.ssh_host, "transport": transport,
        "code": SIDECAR_NOT_RUNNING_CODE,
        "error": f"No live fleet_board sidecar with operator_token found on target host ({node.alias}).",
    }


def _local_sidecar_http(
    broker_url: str,
    operator_token: str,
    method: str,
    path: str,
    *,
    body: Optional[Dict[str, Any]] = None,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """Issue a strictly `127.0.0.1` loopback HTTP request without leaking `operator_token`."""
    raw_url = str(broker_url or "").strip()
    if not raw_url or any(ch.isspace() or ord(ch) < 32 for ch in raw_url):
        return {"ok": False, "code": "INVALID_BROKER_URL", "error": "Invalid local sidecar URL."}
    try:
        parsed_url = urlparse(raw_url)
        port = parsed_url.port
    except ValueError:
        return {"ok": False, "code": "INVALID_BROKER_URL", "error": "Invalid local sidecar URL."}
    if (
        parsed_url.scheme != "http"
        or (parsed_url.hostname or "").strip().lower() != LOOPBACK_HOST
        or parsed_url.username is not None
        or parsed_url.password is not None
        or parsed_url.query
        or parsed_url.fragment
        or parsed_url.params
        or port is None
        or not (1 <= int(port) <= 65535)
    ):
        return {"ok": False, "code": "INVALID_BROKER_URL", "error": "Local sidecar URL must be credential-free http://127.0.0.1:<port>."}
    tok = str(operator_token or "")
    if not tok or any(ord(ch) <= 32 or ord(ch) >= 127 for ch in tok):
        return {"ok": False, "code": SIDECAR_NOT_RUNNING_CODE, "error": "Missing or invalid local sidecar operator_token."}
    norm_method = str(method or "").strip().upper()
    if norm_method not in {"GET", "POST"} or not path.startswith("/") or any(ord(ch) <= 32 or ord(ch) == 127 for ch in path):
        return {"ok": False, "code": "INVALID_REQUEST", "error": "Invalid local sidecar HTTP method or path."}

    eff_timeout = _clamp_timeout(timeout, default=15.0, low=0.2, high=300.0)
    headers: Dict[str, str] = {"Authorization": f"Bearer {tok}", "Accept": "application/json"}
    body_bytes: Optional[bytes] = None
    if body is not None:
        body_bytes = json.dumps(body, separators=(",", ":")).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
        headers["Content-Length"] = str(len(body_bytes))

    conn: Optional[http.client.HTTPConnection] = None
    try:
        conn = http.client.HTTPConnection(LOOPBACK_HOST, int(port), timeout=eff_timeout)
        conn.request(norm_method, path, body=body_bytes, headers=headers)
        resp = conn.getresponse()
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
    except ConnectionRefusedError:
        return {"ok": False, "code": SIDECAR_NOT_RUNNING_CODE, "error": "Connection refused on local loopback sidecar."}
    except ValueError:
        return {"ok": False, "code": "SIDECAR_HTTP_ERROR", "error": "Local sidecar HTTP request rejected."}
    except (OSError, OverflowError, http.client.HTTPException) as exc:
        return {"ok": False, "code": "SIDECAR_HTTP_ERROR", "error": f"Local sidecar HTTP error: {type(exc).__name__}"}
    finally:
        if conn is not None:
            conn.close()

    if len(raw) > MAX_RESPONSE_BYTES:
        return {"ok": False, "code": "RESPONSE_TOO_LARGE", "http_status": resp.status, "error": "Response exceeded size limit."}
    raw_text = raw.decode("utf-8", errors="replace").strip()
    if not raw_text:
        return {"ok": False, "code": "INVALID_RESPONSE", "http_status": resp.status, "error": f"Empty response body (HTTP {resp.status})."}
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        return {"ok": False, "code": "INVALID_RESPONSE", "http_status": resp.status, "error": f"Non-JSON response (HTTP {resp.status})."}
    if not isinstance(parsed, dict):
        return {"ok": False, "code": "INVALID_RESPONSE", "http_status": resp.status, "error": "Unexpected non-object JSON response."}
    if resp.status >= 400:
        parsed["ok"] = False
        parsed["http_status"] = resp.status
        parsed.setdefault("error", f"HTTP {resp.status}")
        return parsed
    if not (200 <= resp.status < 300):
        parsed["ok"] = False
        parsed["http_status"] = resp.status
    return parsed


def _extract_conversation_id(raw_res: Dict[str, Any]) -> str:
    res_obj = raw_res.get("result") if isinstance(raw_res.get("result"), dict) else {}
    conv_obj = raw_res.get("conversation") if isinstance(raw_res.get("conversation"), dict) else {}
    res_conv = res_obj.get("conversation") if isinstance(res_obj.get("conversation"), dict) else {}
    for cand in (raw_res.get("conversation_id"), raw_res.get("id"), conv_obj.get("id"), res_obj.get("conversation_id"), res_conv.get("id")):
        val = str(cand or "").strip()
        if val:
            return val
    return ""


def list_remote_subswarms(
    node_alias: str,
    *,
    cid: str = "",
    active_only: bool = False,
    limit: int = 16,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalExecRunner] = None,
    broker_file: Optional[Union[str, Path]] = None,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """List live native sub-swarms on a local or remote Ring 3 node via its `fleet_board` sidecar."""
    if isinstance(limit, bool):
        eff_limit = 16
    else:
        try:
            eff_limit = max(1, min(64, int(limit)))
        except (TypeError, ValueError, OverflowError):
            eff_limit = 16
    clean_cid = str(cid or "").strip()
    eff_active = bool(active_only)
    eff_timeout = _clamp_timeout(timeout, default=15.0)
    node, err = _resolve_node(node_alias, manifest=manifest, manifest_path=manifest_path)
    if err is not None or node is None:
        return {**(err or {"ok": False, "error": "Unknown node"}), "count": 0, "swarms": []}

    if node.is_local and local_runner is None:
        broker = discover_active_broker(
            broker_file, verify_health=True, timeout=min(2.0, max(0.2, eff_timeout)), include_operator_token=True,
        )
        op_tok = str((broker or {}).get("operator_token") or "").strip()
        if broker is None or not op_tok:
            return {**_not_running_response(node, "local_sidecar"), "count": 0, "swarms": []}
        q: Dict[str, str] = {"limit": str(eff_limit), "active_only": "1" if eff_active else "0"}
        if clean_cid:
            q["cid"] = clean_cid
        raw_res = _local_sidecar_http(
            str(broker["url"]), op_tok, "GET", f"/api/crosstalk/swarms?{urlencode(q)}", timeout=eff_timeout,
        )
        transport, ok = "local_sidecar", raw_res.get("ok") is True
    else:
        swarms_payload: Dict[str, Any] = {"limit": eff_limit, "active_only": eff_active}
        if clean_cid:
            swarms_payload["cid"] = clean_cid
        bridge_req: Dict[str, Any] = {"action": "swarms", "timeout": eff_timeout, "payload": swarms_payload}
        if broker_file is not None and str(broker_file).strip():
            bridge_req["broker_file"] = str(broker_file).strip()
        rc, raw_res = _invoke_bridge(node, bridge_req, runner=runner, local_runner=local_runner, timeout=eff_timeout)
        transport, ok = "ssh_sidecar_bridge", (raw_res.get("ok") is True) and rc == 0

    swarms = list(raw_res.get("swarms") or []) if isinstance(raw_res.get("swarms"), list) else []
    raw_count = raw_res.get("count")
    count = int(raw_count) if isinstance(raw_count, int) and not isinstance(raw_count, bool) else len(swarms)
    out: Dict[str, Any] = {
        "ok": ok, "node": node.alias, "ssh_host": node.ssh_host, "transport": transport,
        "count": count, "swarms": swarms,
    }
    if not ok:
        for k in ("code", "http_status"):
            if raw_res.get(k):
                out[k] = raw_res[k]
        out["error"] = str(raw_res.get("error") or f"Failed to list sub-swarms on {node.alias!r}.")
    return out


def create_remote_visible_conversation(
    node_alias: str,
    prompt: str,
    *,
    title: str = "Fleet Dispatch",
    project_id: str = "",
    model: str = "",
    tags: Optional[Sequence[str]] = None,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalExecRunner] = None,
    broker_file: Optional[Union[str, Path]] = None,
    timeout: float = 20.0,
) -> Dict[str, Any]:
    """Create a visible Desktop/CLI conversation on a Ring 3 node via its live `fleet_board` sidecar."""
    clean_prompt = str(prompt or "").strip()
    if not clean_prompt:
        return {"ok": False, "node": (node_alias or "").strip(), "code": "EMPTY_PROMPT", "error": "prompt must not be empty."}
    src_ws = Path(workspace_root).resolve() if workspace_root is not None else safe_cwd().resolve()
    node, node_err = _resolve_node(node_alias, manifest=manifest, manifest_path=manifest_path, workspace_root=src_ws)
    if node_err is not None or node is None:
        return node_err or {"ok": False, "node": node_alias, "code": "UNKNOWN_NODE", "error": "Unknown node"}

    clean_title = str(title or "").strip() or "Fleet Dispatch"
    clean_tags = [str(t).strip() for t in (tags or ()) if str(t).strip()]
    ok_guards, guard_code, guard_err = validate_crosstalk_guards(
        hop=1, max_hops=MAX_CROSSTALK_HOPS, raw_text="\n".join([clean_title, clean_prompt, *clean_tags]),
    )
    if not ok_guards:
        return {
            "ok": False, "blocked": True, "status": guard_code or "guard_blocked",
            "code": guard_code or "guard_blocked", "node": node.alias,
            "error": guard_err or "Crosstalk baton guard rejected visible conversation payload.",
        }
    sanitized_prompt, local_redaction = sanitize_crosstalk_payload(clean_prompt, source_ws=src_ws)
    sanitized_title, title_redaction = sanitize_crosstalk_payload(clean_title, source_ws=src_ws)
    if local_redaction.get("dirtyroom_detected") or title_redaction.get("dirtyroom_detected"):
        return {
            "ok": False, "blocked": True, "status": "dirtyroom_leakage", "code": "dirtyroom_leakage",
            "node": node.alias, "redaction": local_redaction,
            "error": "Outbound payload references `.dirtyroom/` and was blocked cleanly.",
        }

    create_payload: Dict[str, Any] = {
        "prompt": sanitized_prompt,
        "title": sanitized_title or "Fleet Dispatch",
        "project_id": str(project_id or "").strip(),
        "model": str(model or "").strip(),
        "tags": clean_tags,
    }
    eff_timeout = _clamp_timeout(timeout, default=20.0)
    if node.is_local and local_runner is None:
        broker = discover_active_broker(
            broker_file, verify_health=True, timeout=min(2.0, max(0.2, eff_timeout)), include_operator_token=True,
        )
        op_tok = str((broker or {}).get("operator_token") or "").strip()
        if broker is None or not op_tok:
            return _not_running_response(node, "local_sidecar")
        raw_res = _local_sidecar_http(
            str(broker["url"]), op_tok, "POST", "/api/crosstalk/create", body=create_payload, timeout=eff_timeout,
        )
        transport, ok = "local_sidecar", raw_res.get("ok") is True
    else:
        bridge_req: Dict[str, Any] = {"action": "create", "timeout": eff_timeout, "payload": create_payload}
        if broker_file is not None and str(broker_file).strip():
            bridge_req["broker_file"] = str(broker_file).strip()
        rc, raw_res = _invoke_bridge(node, bridge_req, runner=runner, local_runner=local_runner, timeout=eff_timeout)
        transport, ok = "ssh_sidecar_bridge", (raw_res.get("ok") is True) and rc == 0

    conv_id = _extract_conversation_id(raw_res)
    transport_used = str(raw_res.get("transport_used") or "").strip() or (transport if ok else "")
    if ok:
        return {
            "ok": True, "node": node.alias, "ssh_host": node.ssh_host,
            "conversation_id": conv_id, "transport": transport, "transport_used": transport_used,
            "redaction": local_redaction, "result": raw_res.get("result") if "result" in raw_res else raw_res,
        }
    out: Dict[str, Any] = {
        "ok": False, "node": node.alias, "ssh_host": node.ssh_host, "transport": transport,
        "error": str(raw_res.get("error") or f"Failed to create visible conversation on {node.alias!r}."),
    }
    for k in ("code", "blocked", "http_status", "reason"):
        if raw_res.get(k):
            out[k] = raw_res[k]
    return out


def list_remote_threads(
    node_alias: str,
    *,
    query: str = "",
    limit: int = 25,
    surface: str = "all",
    include_archived: bool = False,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalExecRunner] = None,
    broker_file: Optional[Union[str, Path]] = None,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """List live Desktop/CLI Antigravity conversation threads on a local or remote Ring 3 node."""
    norm_surface = (surface or "all").strip().lower() or "all"
    if norm_surface not in VALID_SURFACES:
        return {"ok": False, "node": node_alias, "code": "INVALID_SURFACE", "count": 0, "threads": [], "error": f"Invalid surface {surface!r}; expected all, desktop, or cli."}
    eff_limit = max(1, min(100, int(limit)))
    eff_timeout = _clamp_timeout(timeout, default=15.0)
    node, err = _resolve_node(node_alias, manifest=manifest, manifest_path=manifest_path)
    if err is not None or node is None:
        return {**(err or {"ok": False, "error": "Unknown node"}), "count": 0, "threads": []}

    if node.is_local and local_runner is None:
        broker = discover_active_broker(broker_file, verify_health=True, timeout=min(2.0, max(0.2, eff_timeout)), include_operator_token=True)
        op_tok = str((broker or {}).get("operator_token") or "").strip()
        if broker is None or not op_tok:
            return {**_not_running_response(node, "local_sidecar"), "count": 0, "threads": []}
        raw_res = remote_crosstalk_threads(
            str(broker["url"]), op_tok, query=query, limit=eff_limit,
            surface=norm_surface, include_archived=include_archived, timeout=eff_timeout,
        )
        transport, ok = "local_sidecar", bool(raw_res.get("ok"))
    else:
        bridge_req: Dict[str, Any] = {
            "action": "threads", "timeout": eff_timeout,
            "payload": {"query": (query or "").strip(), "limit": eff_limit, "surface": norm_surface, "include_archived": bool(include_archived)},
        }
        if broker_file is not None and str(broker_file).strip():
            bridge_req["broker_file"] = str(broker_file).strip()
        rc, raw_res = _invoke_bridge(node, bridge_req, runner=runner, local_runner=local_runner, timeout=eff_timeout)
        transport, ok = "ssh_sidecar_bridge", bool(raw_res.get("ok")) and rc == 0

    threads = list(raw_res.get("threads") or []) if isinstance(raw_res.get("threads"), list) else []
    out: Dict[str, Any] = {
        "ok": ok, "node": node.alias, "ssh_host": node.ssh_host, "transport": transport,
        "count": int(raw_res.get("count", len(threads))), "threads": threads,
        "sources": raw_res.get("sources") if isinstance(raw_res.get("sources"), dict) else {},
    }
    if not ok:
        for k in ("code", "http_status"):
            if raw_res.get(k):
                out[k] = raw_res[k]
        out["error"] = str(raw_res.get("error") or f"Failed to list threads on {node.alias!r}.")
    return out


def _prepare_steer_payload(
    *, node_alias: str, target_cid: str, message: str, caller_cid: Optional[str], from_project: Optional[str],
    to_project: Optional[str], role_hint: Optional[str], intent: str, hop: int, max_hops: int,
    artifacts: Optional[Sequence[str]], include_checkpoint: bool, checkpoint_path: Optional[Union[str, Path]], src_ws: Path,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    clean_cid = str(target_cid or "").strip()
    if not clean_cid:
        return None, {"ok": False, "node": node_alias, "code": "INVALID_TARGET_CID", "error": "target_cid must not be empty."}
    clean_caller = (caller_cid or "").strip() or None
    eff_from = (from_project or "").strip() or src_ws.name
    eff_to = (to_project or "").strip() or node_alias
    eff_intent = (intent or "fleet_send").strip() or "fleet_send"
    art_list: List[str] = [str(a).strip() for a in (artifacts or ()) if str(a).strip()]
    body = (message or "").strip()
    if include_checkpoint or (not body and clean_caller is not None) or checkpoint_path is not None:
        cp_ref, cp_excerpt = load_checkpoint_attachment(src_ws, clean_caller, checkpoint_path)
        if cp_ref and cp_ref not in art_list:
            art_list.append(cp_ref)
        if not body and (cp_excerpt or clean_caller):
            body = f"Continue session from caller conversation {clean_caller}." if clean_caller else f"Continue fleet session from workspace {src_ws.name}."
        if cp_excerpt:
            body = f"{body}\n\n## Attached Checkpoint\n{cp_excerpt}".strip()
    if not body:
        return None, {"ok": False, "node": node_alias, "target_cid": clean_cid, "code": "EMPTY_MESSAGE", "error": "message must not be empty (or supply --cid with a checkpoint)."}

    ok_guards, guard_code, guard_err = validate_crosstalk_guards(
        hop=hop, max_hops=max_hops, caller_cid=clean_caller, target_cid=clean_cid,
        from_project=eff_from, to_project=eff_to, artifacts=art_list, raw_text=body,
    )
    if not ok_guards:
        return None, {
            "ok": False, "blocked": True, "status": guard_code or "guard_blocked", "code": guard_code or "guard_blocked",
            "node": node_alias, "target_cid": clean_cid, "error": guard_err or "Crosstalk baton guard rejected outbound steering message.",
        }

    sanitized_body, local_redaction = sanitize_crosstalk_payload(body, source_ws=src_ws)
    if local_redaction.get("dirtyroom_detected"):
        return None, {
            "ok": False, "blocked": True, "status": "dirtyroom_leakage", "code": "dirtyroom_leakage",
            "node": node_alias, "target_cid": clean_cid, "redaction": local_redaction,
            "error": "Outbound payload references `.dirtyroom/` and was blocked cleanly.",
        }

    envelope: Dict[str, Any] = {
        "from_cid": clean_caller or "none", "from_project": eff_from, "to_project": eff_to,
        "intent": eff_intent, "hop": int(hop), "max_hops": int(max_hops), "role_hint": role_hint,
        "lineage": [clean_caller] if clean_caller else [], "project_lineage": [eff_from],
        "artifacts": art_list, "origin_model": resolve_origin_model_tier(None, clean_caller),
    }
    redaction_count = sum(int(local_redaction.get(k) or 0) for k in ("secrets_redacted", "paths_anonymized", "blocked_refs"))
    return {
        "target_cid": clean_cid, "caller_cid": clean_caller, "from_project": eff_from, "intent": eff_intent,
        "artifacts": art_list, "sanitized_body": sanitized_body, "redaction": local_redaction,
        "redaction_count": redaction_count, "envelope": envelope,
        "baton_prompt": f"{serialize_crosstalk_envelope(envelope)}\n\n{sanitized_body}".strip(),
    }, None


def _deliver_send_request(
    node: FleetNode, prepared: Dict[str, Any], *, title: Optional[str], hop: int, max_hops: int,
    runner: Optional[RemoteRunner], local_runner: Optional[LocalExecRunner],
    broker_file: Optional[Union[str, Path]], timeout: float,
) -> Tuple[bool, str, Dict[str, Any]]:
    eff_timeout = _clamp_timeout(timeout, default=20.0)
    if node.is_local and local_runner is None:
        broker = discover_active_broker(broker_file, verify_health=True, timeout=min(2.0, max(0.2, eff_timeout)), include_operator_token=True)
        op_tok = str((broker or {}).get("operator_token") or "").strip()
        if broker is None or not op_tok:
            return False, "local_sidecar", _not_running_response(node, "local_sidecar")
        res = remote_crosstalk_send(
            str(broker["url"]), op_tok, target_cid=prepared["target_cid"], message=prepared["baton_prompt"],
            title=str(title or "").strip(), caller_cid=prepared["caller_cid"] or "", intent=prepared["intent"],
            hop=int(hop), max_hops=int(max_hops), from_project=prepared["from_project"],
            artifacts=prepared["artifacts"], dry_run=False, timeout=eff_timeout,
        )
        return bool(res.get("ok")), "local_sidecar", res

    send_payload: Dict[str, Any] = {
        "target_cid": prepared["target_cid"], "message": prepared["baton_prompt"], "intent": prepared["intent"],
        "hop": int(hop), "max_hops": int(max_hops), "from_project": prepared["from_project"],
        "artifacts": prepared["artifacts"], "dry_run": False,
    }
    if title and str(title).strip():
        send_payload["title"] = str(title).strip()
    if prepared["caller_cid"]:
        send_payload["caller_cid"] = prepared["caller_cid"]
    bridge_req: Dict[str, Any] = {"action": "send", "timeout": eff_timeout, "payload": send_payload}
    if broker_file is not None and str(broker_file).strip():
        bridge_req["broker_file"] = str(broker_file).strip()
    rc, res = _invoke_bridge(node, bridge_req, runner=runner, local_runner=local_runner, timeout=eff_timeout)
    return bool(res.get("ok")) and rc == 0, "ssh_sidecar_bridge", res


def _record_send_job_and_ledger(
    node: FleetNode, prepared: Dict[str, Any], *, ok: bool, hop: int, max_hops: int, transport_used: str,
    delivery_transport: str, send_res: Dict[str, Any], err_msg: Optional[str], src_ws: Path,
    db: Optional[FleetJobsDB], ledger_out: Optional[Union[str, Path]],
) -> Tuple[Dict[str, Any], Path, str]:
    eff_db = db if db is not None else FleetJobsDB()
    red = prepared["redaction"]
    job = eff_db.create_job(
        ring="ring3", target=node.alias, mode=prepared["intent"], status="completed" if ok else "failed",
        prompt_summary=prepared["sanitized_body"][:400],
        result={
            "node_alias": node.alias, "remote_cid": prepared["target_cid"], "remote_conversation_id": prepared["target_cid"],
            "status": "succeeded" if ok else "failed", "transport_used": transport_used, "delivery_transport": delivery_transport,
            "redaction_count": prepared["redaction_count"], "redaction": red, "caller_cid": prepared["caller_cid"] or "",
            "hop": int(hop), "max_hops": int(max_hops), "intent": prepared["intent"],
            "code": send_res.get("code"), "error": err_msg[:300] if err_msg else None,
        },
    )
    job_id = str(job.get("job_id") or "send")
    excerpt = prepared["sanitized_body"].strip()
    if len(excerpt) > 600:
        excerpt = excerpt[:600] + "\n...(truncated)"
    lines = [
        f"# Fleet Crosstalk Send Ledger — `{job_id}`", "",
        f"- **Timestamp**: `{utc_now_iso(strip_microseconds=True)}`",
        f"- **Node**: `{node.alias}` | **Target CID**: `{prepared['target_cid']}` | **Caller CID**: `{prepared['caller_cid'] or 'none'}`",
        f"- **Intent / Hop**: `{prepared['intent']}` (`{hop}/{max_hops}`) | **Status**: `{'succeeded' if ok else 'failed'}`",
        f"- **Transport**: `{transport_used or 'none'}` (`{delivery_transport}`)",
        f"- **Redactions**: `secrets={int(red.get('secrets_redacted') or 0)}`, `paths={int(red.get('paths_anonymized') or 0)}`, `blocked_refs={int(red.get('blocked_refs') or 0)}`",
    ]
    if err_msg:
        lines.append(f"- **Error**: `{err_msg[:240]}`")
    lines.extend(["", "## Sanitized Payload Excerpt", "", "```text", excerpt, "```", ""])
    ledger_md = "\n".join(lines)

    git_root = find_git_root(src_ws)
    if git_root is not None:
        try:
            configure_git_exclude(git_root)
        except (OSError, ValueError):
            pass
    ledger_base = git_root if git_root is not None else src_ws
    target = (
        Path(ledger_out).expanduser().resolve()
        if ledger_out is not None and str(ledger_out).strip()
        else (ledger_base / FLEET_LEDGER_SUBDIR / f"crosstalk_send_{job_id}.md").resolve()
    )
    atomic_write_text(target, ledger_md)
    return job, target, ledger_md


def send_to_remote_conversation(
    node_alias: str,
    target_cid: str,
    message: str = "",
    *,
    title: Optional[str] = None,
    caller_cid: Optional[str] = None,
    from_project: Optional[str] = None,
    to_project: Optional[str] = None,
    role_hint: Optional[str] = None,
    intent: str = "fleet_send",
    hop: int = 1,
    max_hops: int = MAX_CROSSTALK_HOPS,
    artifacts: Optional[Sequence[str]] = None,
    include_checkpoint: bool = False,
    checkpoint_path: Optional[Union[str, Path]] = None,
    dry_run: bool = False,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    db: Optional[FleetJobsDB] = None,
    runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalExecRunner] = None,
    broker_file: Optional[Union[str, Path]] = None,
    ledger_out: Optional[Union[str, Path]] = None,
    timeout: float = 20.0,
) -> Dict[str, Any]:
    """Sanitize, wrap in `[CROSSTALK-V1]`, and deliver a steering message to a node's conversation."""
    src_ws = Path(workspace_root).resolve() if workspace_root is not None else safe_cwd().resolve()
    prepared, prep_err = _prepare_steer_payload(
        node_alias=node_alias, target_cid=target_cid, message=message, caller_cid=caller_cid,
        from_project=from_project, to_project=to_project, role_hint=role_hint, intent=intent,
        hop=hop, max_hops=max_hops, artifacts=artifacts, include_checkpoint=include_checkpoint,
        checkpoint_path=checkpoint_path, src_ws=src_ws,
    )
    if prep_err is not None or prepared is None:
        return prep_err or {"ok": False, "error": "Failed to prepare crosstalk steering payload."}

    node, node_err = _resolve_node(node_alias, manifest=manifest, manifest_path=manifest_path, workspace_root=src_ws)
    if node_err is not None or node is None:
        return {**(node_err or {"ok": False, "error": "Unknown node"}), "target_cid": prepared["target_cid"]}

    delivery_transport = "local_sidecar" if (node.is_local and local_runner is None) else "ssh_sidecar_bridge"
    if dry_run:
        return {
            "ok": True, "dry_run": True, "node": node.alias, "ssh_host": node.ssh_host,
            "target_cid": prepared["target_cid"], "remote_cid": prepared["target_cid"],
            "remote_conversation_id": prepared["target_cid"], "intent": prepared["intent"],
            "transport_used": "dry_run", "delivery_transport": delivery_transport,
            "baton_prompt": prepared["baton_prompt"], "envelope": prepared["envelope"],
            "redaction": prepared["redaction"], "redaction_count": prepared["redaction_count"],
            "job": None, "ledger_path": None,
        }

    ok, delivery_transport, send_res = _deliver_send_request(
        node, prepared, title=title, hop=hop, max_hops=max_hops,
        runner=runner, local_runner=local_runner, broker_file=broker_file, timeout=timeout,
    )
    transport_used = str(send_res.get("transport_used") or "").strip() or (delivery_transport if ok else "")
    err_msg = None if ok else str(send_res.get("error") or f"Remote crosstalk send to {node.alias!r} failed.")
    job, ledger_path, ledger_md = _record_send_job_and_ledger(
        node, prepared, ok=ok, hop=hop, max_hops=max_hops, transport_used=transport_used,
        delivery_transport=delivery_transport, send_res=send_res, err_msg=err_msg,
        src_ws=src_ws, db=db, ledger_out=ledger_out,
    )
    out: Dict[str, Any] = {
        "ok": ok, "node": node.alias, "ssh_host": node.ssh_host, "target_cid": prepared["target_cid"],
        "remote_cid": prepared["target_cid"], "remote_conversation_id": prepared["target_cid"],
        "intent": prepared["intent"], "transport_used": transport_used, "delivery_transport": delivery_transport,
        "baton_prompt": prepared["baton_prompt"], "envelope": prepared["envelope"],
        "redaction": prepared["redaction"], "redaction_count": prepared["redaction_count"],
        "sidecar_response": send_res, "job": job, "ledger_path": str(ledger_path), "ledger_markdown": ledger_md,
    }
    if not ok:
        for k in ("code", "blocked", "http_status"):
            if send_res.get(k):
                out[k] = send_res[k]
        out["error"] = err_msg
    return out


__all__ = [
    "FLEET_LEDGER_SUBDIR", "LocalExecRunner", "REMOTE_PATH_EXPORT",
    "SIDECAR_NOT_RUNNING_CODE", "create_remote_visible_conversation",
    "list_remote_subswarms", "list_remote_threads", "send_to_remote_conversation",
]
