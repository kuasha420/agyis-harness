# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Pure-Stdlib Connect HTTP+JSON Transport for Antigravity Language Server & ConversationService.

Zero external dependencies; fail-open on missing credentials, sandbox refusals, or offline sockets.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Tuple
import urllib.error
import urllib.request


def resolve_ls_credentials(
    ls_address: Optional[str] = None,
    csrf_token: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Resolves (host:port, csrf_token) from explicit args or ANTIGRAVITY_LS_ADDRESS / ANTIGRAVITY_CSRF_TOKEN."""
    addr = (ls_address if ls_address is not None else os.environ.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    token = (csrf_token if csrf_token is not None else os.environ.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    for prefix in ("http://", "https://"):
        if addr.startswith(prefix):
            addr = addr[len(prefix):]
    return (addr.rstrip("/") or None), (token or None)


def is_sandbox_refusal(status_code: Optional[int], detail: str) -> bool:
    """Detects terminal HTTP sandbox refusal (`403` / `Port ... not allowed for HTTP` / EPERM)."""
    low = (detail or "").lower()
    return status_code == 403 or "not allowed for http" in low or "operation not permitted" in low or (
        "sandbox" in low and "refused" in low
    )


def _call_connect_rpc(
    service_fqn: str,
    method: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    ls_address: Optional[str] = None,
    csrf_token: Optional[str] = None,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """Executes a single Connect HTTP+JSON POST against Antigravity LS without blind retries."""
    addr, token = resolve_ls_credentials(ls_address, csrf_token)
    base = {
        "ok": False,
        "status_code": None,
        "sandbox_blocked": False,
        "missing_env": False,
        "connection_refused": False,
        "data": None,
        "error": None,
    }
    if not addr or not token:
        return {**base, "missing_env": True, "error": "ANTIGRAVITY_LS_ADDRESS and ANTIGRAVITY_CSRF_TOKEN are required."}

    headers = {
        "Content-Type": "application/json",
        "Connect-Protocol-Version": "1",
        "x-antigravity-csrf-token": token,
    }
    if service_fqn == "exa.language_server_pb.LanguageServerService":
        headers["x-codeium-csrf-token"] = token
    req = urllib.request.Request(
        f"http://{addr}/{service_fqn}/{method}",
        data=json.dumps(payload if payload is not None else {}).encode("utf-8"),
        method="POST",
        headers=headers,
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=float(timeout)) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return {
                **base,
                "ok": True,
                "status_code": getattr(resp, "status", 200),
                "data": json.loads(raw) if raw.strip() else {},
            }
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", errors="replace").strip() or str(exc)
        except OSError:
            detail = str(exc)
        finally:
            try:
                exc.close()
            except OSError:
                pass
        sb = is_sandbox_refusal(exc.code, detail)
        msg = (
            f"Terminal sandbox blocked loopback HTTP ({exc.code}: {detail}). Rerun outside sandbox or use CLI fallback."
            if sb
            else f"HTTP {exc.code} from {method}: {detail}"
        )
        return {**base, "status_code": exc.code, "sandbox_blocked": sb, "error": msg}
    except urllib.error.URLError as exc:
        reason = exc.reason
        detail = str(reason or exc)
        return {
            **base,
            "sandbox_blocked": bool(isinstance(reason, PermissionError) or is_sandbox_refusal(None, detail)),
            "connection_refused": bool(isinstance(reason, ConnectionRefusedError) or "connection refused" in detail.lower()),
            "error": detail,
        }
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        detail = str(exc)
        return {**base, "sandbox_blocked": is_sandbox_refusal(None, detail), "error": detail}


def call_conversation_service(
    method: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    ls_address: Optional[str] = None,
    csrf_token: Optional[str] = None,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """Calls `product.v1.ConversationService/<method>` over Connect HTTP+JSON."""
    return _call_connect_rpc(
        "product.v1.ConversationService",
        method,
        payload,
        ls_address=ls_address,
        csrf_token=csrf_token,
        timeout=timeout,
    )


def call_ls_service(
    method: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    ls_address: Optional[str] = None,
    csrf_token: Optional[str] = None,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """Calls `exa.language_server_pb.LanguageServerService/<method>` over Connect HTTP+JSON."""
    return _call_connect_rpc(
        "exa.language_server_pb.LanguageServerService",
        method,
        payload,
        ls_address=ls_address,
        csrf_token=csrf_token,
        timeout=timeout,
    )


def get_live_conversation_metadata(
    cid: str,
    *,
    ls_address: Optional[str] = None,
    csrf_token: Optional[str] = None,
    timeout: float = 1.5,
) -> Optional[Dict[str, Any]]:
    """
    Fetches live conversation metadata via `ConversationService/GetConversation`.
    Fails open (returns None) when credentials are absent, offline, or sandbox-blocked.
    """
    clean_cid = (cid or "").strip()
    if not clean_cid:
        return None
    addr, token = resolve_ls_credentials(ls_address, csrf_token)
    if not addr or not token:
        return None
    res = call_conversation_service(
        "GetConversation",
        {"conversationId": clean_cid},
        ls_address=addr,
        csrf_token=token,
        timeout=timeout,
    )
    if not res.get("ok") or not isinstance(res.get("data"), dict):
        return None
    data = res["data"]
    conv = data.get("conversation") if isinstance(data.get("conversation"), dict) else data
    if not isinstance(conv, dict):
        return None
    raw_tags = conv.get("tags")
    tags: List[str] = [str(t).strip() for t in raw_tags if str(t).strip()] if isinstance(raw_tags, list) else []
    title = str(conv.get("title") or conv.get("summary") or "").strip()
    run_state = str(conv.get("runState") or conv.get("run_state") or conv.get("status") or "").strip()
    parent_cid = str(conv.get("parentConversationId") or conv.get("parent_conversation_id") or "").strip()
    return {
        "title": title,
        "run_state": run_state,
        "tags": tags,
        "parent_conversation_id": parent_cid,
    }


__all__ = [
    "_call_connect_rpc",
    "call_conversation_service",
    "call_ls_service",
    "get_live_conversation_metadata",
    "is_sandbox_refusal",
    "resolve_ls_credentials",
]
