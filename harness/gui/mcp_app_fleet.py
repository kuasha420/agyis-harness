# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Live Self-Polling Fleet Card Snapshot & MCP Tool Handlers (`harness/gui/mcp_app_fleet.py`).

Leaf module keeping `harness/gui/mcp_app.py` lean and strictly acyclic (PSL-INV-008).
Reads persistent WAL `FleetBoardDB` directly in <5ms to power `show_fleet_card`
(model-callable inline `ui://agyis/card.html`) and `app_load_fleet_card`
(app-only $0-token iframe polling).
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from harness.fleet.board_db import FleetBoardDB, resolve_board_db_path
from harness.ux.pills import is_desktop_surface

FLEET_CARD_TYPE = "fleet_live"
OPEN_BOARD_URI = "sidecar://agyis-harness/fleet_board/"
OPEN_BOARD_LINK = f"[Open the Fleet UI]({OPEN_BOARD_URI})"
DEFAULT_POLL_INTERVAL_MS = 2500
MAX_CARD_MEMBERS = 16
MAX_ACTIVITY_CHARS = 72
MAX_POST_PREVIEW_CHARS = 120
MAX_TITLE_CHARS = 96

FLEET_CARD_TOOL_NAMES = frozenset({"show_fleet_card", "app_load_fleet_card"})
FLEET_CARD_APP_ONLY_TOOLS = frozenset({"app_load_fleet_card"})

_ACTIVE_WORKER_STATES = frozenset({"working", "starting"})
_WAITING_STATES = frozenset({"waiting", "stalled"})
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_CTRL_RE = re.compile(r"[\r\n\t\x00-\x1f\x7f]+")
_CLI_SURFACES = frozenset({"cli", "terminal", "tui", "headless"})
_DESKTOP_SURFACES = frozenset({"desktop", "app", "gui", "ide"})

MkToolFn = Callable[..., Dict[str, Any]]
ToolErrorFn = Callable[[str], Dict[str, Any]]


def _sanitize_text(raw: Any, max_len: int) -> str:
    """Strip ANSI/control characters, collapse whitespace, and truncate to `max_len`."""
    if raw is None:
        return ""
    cleaned = _ANSI_RE.sub("", str(raw))
    cleaned = _CTRL_RE.sub(" ", cleaned)
    cleaned = " ".join(cleaned.split())
    if max_len > 0 and len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _format_tokens_compact(tokens: int) -> str:
    val = max(0, int(tokens or 0))
    if val >= 1_000_000:
        return f"{val / 1_000_000:.1f}M"
    if val >= 1_000:
        return f"{val / 1_000:.1f}k"
    return str(val)


def _is_coordinator(member: Mapping[str, Any]) -> bool:
    role = str(member.get("role") or "").strip().lower()
    name = str(member.get("name") or "").strip().lower()
    return role == "coordinator" or name == "coordinator"


def _member_sort_key(member: Mapping[str, Any]) -> Tuple[int, int, str]:
    state = str(member.get("state") or "waiting").strip().lower()
    if state in _ACTIVE_WORKER_STATES:
        bucket = 0
    elif state in _WAITING_STATES:
        bucket = 1
    else:
        bucket = 2
    coord_rank = 1 if _is_coordinator(member) else 0
    return (bucket, coord_rank, str(member.get("name") or "").strip().lower())


def _normalize_member(member: Mapping[str, Any]) -> Dict[str, Any]:
    node = str(member.get("host_label") or member.get("node_alias") or "").strip()
    if not node:
        node = "local" if member.get("local") else "-"
    return {
        "name": _sanitize_text(member.get("name"), 48),
        "node": _sanitize_text(node, 32) or "-",
        "role": str(member.get("role") or "worker").strip().lower() or "worker",
        "state": str(member.get("state") or "waiting").strip().lower() or "waiting",
        "steps": max(0, int(member.get("steps") or 0)),
        "tokens": max(0, int(member.get("tokens_used") or 0)),
        "last_post_seq": max(0, int(member.get("last_post_seq") or 0)),
        "activity": _sanitize_text(member.get("activity"), MAX_ACTIVITY_CHARS),
    }


def _empty_fleet_snapshot(fleet_id: str = "") -> Dict[str, Any]:
    return {
        "card_type": FLEET_CARD_TYPE,
        "fleet_id": fleet_id,
        "title": "No active fleet",
        "status": "done",
        "head_seq": 0,
        "active_workers": 0,
        "total_workers": 0,
        "members": [],
        "latest_post": None,
        "open_board": OPEN_BOARD_URI,
        "poll_interval_ms": DEFAULT_POLL_INTERVAL_MS,
    }


def _resolve_board_db(server: Any) -> Optional[FleetBoardDB]:
    ctx = getattr(server, "_fleet_context", None)
    injected = getattr(ctx, "board_db", None) if ctx is not None else None
    if isinstance(injected, FleetBoardDB):
        return injected
    db_path = resolve_board_db_path()
    if not db_path.is_file():
        return None
    return FleetBoardDB(db_path)


def build_fleet_live_snapshot(
    board_db: Optional[FleetBoardDB],
    *,
    fleet_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a compact, bounded (<5ms) live snapshot from `FleetBoardDB`."""
    requested_id = (fleet_id or "").strip()
    if board_db is None:
        return _empty_fleet_snapshot(requested_id)
    try:
        resolved_id = board_db.resolve_active_fleet_id(requested_id or None)
        if not resolved_id:
            return _empty_fleet_snapshot(requested_id)
        fleet = board_db.get_fleet(resolved_id)
        if fleet is None:
            return _empty_fleet_snapshot(requested_id)
        raw_members = board_db.list_members(resolved_id, include_killed=True)
        latest_msgs = board_db.read_messages(resolved_id, since=None, limit=1)
    except (sqlite3.Error, OSError):
        return _empty_fleet_snapshot(requested_id)

    raw_status = str(fleet.get("status") or "done").strip().lower()
    norm_status = "active" if raw_status == "active" else "done"
    title = _sanitize_text(fleet.get("title"), MAX_TITLE_CHARS) or "Untitled Fleet"

    worker_rows = [m for m in raw_members if not _is_coordinator(m)]
    total_workers = len(worker_rows)
    active_workers = sum(
        1 for m in worker_rows if str(m.get("state") or "").strip().lower() in _ACTIVE_WORKER_STATES
    )

    ordered_members = sorted(raw_members, key=_member_sort_key)
    members = [_normalize_member(m) for m in ordered_members[:MAX_CARD_MEMBERS]]

    latest_post: Optional[Dict[str, Any]] = None
    head_seq = 0
    if latest_msgs:
        msg = latest_msgs[-1]
        head_seq = max(0, int(msg.get("seq") or 0))
        latest_post = {
            "seq": head_seq,
            "agent": _sanitize_text(msg.get("agent"), 48) or "system",
            "kind": str(msg.get("kind") or "post").strip().lower() or "post",
            "text_preview": _sanitize_text(msg.get("text"), MAX_POST_PREVIEW_CHARS),
        }

    return {
        "card_type": FLEET_CARD_TYPE,
        "fleet_id": resolved_id,
        "title": title,
        "status": norm_status,
        "head_seq": head_seq,
        "active_workers": active_workers,
        "total_workers": total_workers,
        "members": members,
        "latest_post": latest_post,
        "open_board": OPEN_BOARD_URI,
        "poll_interval_ms": DEFAULT_POLL_INTERVAL_MS,
    }


def _resolve_surface(server: Any, raw_surface: Any) -> str:
    if isinstance(raw_surface, str) and raw_surface.strip():
        norm = raw_surface.strip().lower()
        if norm in _CLI_SURFACES:
            return "cli"
        if norm in _DESKTOP_SURFACES:
            return "desktop"
    client_ui = getattr(server, "_client_supports_ui", None)
    if client_ui is False:
        return "cli"
    if client_ui is True:
        return "desktop"
    return "desktop" if is_desktop_surface() else "cli"


def format_fleet_card_markdown(snapshot: Mapping[str, Any], *, surface: str = "desktop") -> str:
    """Format concise Markdown summary (Desktop) or clean status table without sidecar links (CLI)."""
    fid = str(snapshot.get("fleet_id") or "").strip()
    title = str(snapshot.get("title") or "No active fleet")
    status = str(snapshot.get("status") or "done").upper()
    active = int(snapshot.get("active_workers") or 0)
    total = int(snapshot.get("total_workers") or 0)
    head_seq = int(snapshot.get("head_seq") or 0)
    members = snapshot.get("members") if isinstance(snapshot.get("members"), list) else []
    latest = snapshot.get("latest_post") if isinstance(snapshot.get("latest_post"), dict) else None

    if not fid:
        return "No active fleet found. Start one with `agyis fleet init` or `fleet_init_session`."

    header = f"**Fleet `{fid}`** — {title} (`{status}` · {active}/{total} active · `#{head_seq}`)"
    lines: List[str] = [header]

    if surface == "cli":
        lines.extend([
            "",
            "| Member | Node | Role | State | Steps | Tokens | Activity |",
            "| :--- | :--- | :--- | :--- | :---: | :---: | :--- |",
        ])
        if members:
            for m in members:
                act = str(m.get("activity") or "-").replace("|", "/")
                lines.append(
                    f"| `{m['name']}` | `{m['node']}` | `{m['role']}` | `{str(m['state']).upper()}` "
                    f"| {m['steps']} | {_format_tokens_compact(m['tokens'])} | {act} |"
                )
        else:
            lines.append("| _(none)_ | - | - | - | 0 | 0 | - |")
        if latest:
            lines.append("")
            lines.append(
                f"Latest (`#{latest['seq']}` `{latest['agent']}` [{latest['kind']}]): {latest['text_preview']}"
            )
        return "\n".join(lines)

    if latest:
        lines.append(
            f"Latest `#{latest['seq']}` **{latest['agent']}** ({latest['kind']}): {latest['text_preview']}"
        )
    lines.append(OPEN_BOARD_LINK)
    return "\n".join(lines)


def build_fleet_card_tool_definitions(
    card_meta: Dict[str, Any],
    app_meta: Dict[str, Any],
    mk_tool: MkToolFn,
) -> List[Dict[str, Any]]:
    """Return the 2 live Fleet Card MCP App tools (`show_fleet_card`, `app_load_fleet_card`)."""
    return [
        mk_tool(
            "show_fleet_card",
            "Render a live self-polling inline Fleet status card (ui://agyis/card.html) or CLI Markdown status table.",
            {
                "fleet_id": {"type": "string", "description": "Optional fleet ID (defaults to latest active or most recent fleet)."},
                "surface": {"type": "string", "enum": ["auto", "desktop", "cli"], "description": "Optional output surface."},
            },
            card_meta,
            read_only=True,
        ),
        mk_tool(
            "app_load_fleet_card",
            "App-only read-only live snapshot loader for ui://agyis/card.html Fleet polling ($0 LLM tokens).",
            {
                "fleet_id": {"type": "string", "description": "Optional fleet ID (defaults to latest active or most recent fleet)."},
            },
            app_meta,
            read_only=True,
        ),
    ]


def dispatch_fleet_card_tool(
    server: Any,
    name: str,
    args: Dict[str, Any],
    *,
    tool_error: ToolErrorFn,
) -> Dict[str, Any]:
    """Dispatch `show_fleet_card` and `app_load_fleet_card` against `FleetBoardDB`."""
    raw_fid = args.get("fleet_id")
    if raw_fid is not None and not isinstance(raw_fid, str):
        return tool_error(f"Invalid fleet_id: {raw_fid!r}")
    fid = raw_fid.strip() if isinstance(raw_fid, str) and raw_fid.strip() else None

    board_db = _resolve_board_db(server)
    snapshot = build_fleet_live_snapshot(board_db, fleet_id=fid)

    if name == "app_load_fleet_card":
        summary = (
            f"Fleet {snapshot['fleet_id'] or 'none'} ({snapshot['status']}): "
            f"{snapshot['active_workers']}/{snapshot['total_workers']} active, #{snapshot['head_seq']}."
        )
        return server._build_result(summary, snapshot)

    if name == "show_fleet_card":
        raw_surface = args.get("surface")
        if raw_surface is not None and not isinstance(raw_surface, str):
            return tool_error(f"Invalid surface: {raw_surface!r}")
        if isinstance(raw_surface, str) and raw_surface.strip():
            norm = raw_surface.strip().lower()
            if norm not in ("auto", *_CLI_SURFACES, *_DESKTOP_SURFACES):
                return tool_error(f"Invalid surface: {raw_surface!r}")
        surface = _resolve_surface(server, raw_surface)
        text = format_fleet_card_markdown(snapshot, surface=surface)
        return server._build_result(text, snapshot)

    return tool_error(f"Unknown fleet card tool: {name!r}")


__all__ = [
    "DEFAULT_POLL_INTERVAL_MS",
    "FLEET_CARD_APP_ONLY_TOOLS",
    "FLEET_CARD_TOOL_NAMES",
    "FLEET_CARD_TYPE",
    "MAX_ACTIVITY_CHARS",
    "MAX_CARD_MEMBERS",
    "MAX_POST_PREVIEW_CHARS",
    "OPEN_BOARD_LINK",
    "OPEN_BOARD_URI",
    "build_fleet_card_tool_definitions",
    "build_fleet_live_snapshot",
    "dispatch_fleet_card_tool",
    "format_fleet_card_markdown",
]
