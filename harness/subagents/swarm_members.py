# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Native Swarm Plan, Channels & `members.json` Discovery Helpers (`v2.40.0`–`v2.41.2`).

Extracted from `liveness.py` to stay well under AFF line limits while parsing live
`.system_generated/swarm/members.json` alongside legacy `plan.json` and `channels/`.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple

_MAX_SWARM_JSON_BYTES: int = 1_048_576
_PARKED_PHASES: frozenset[str] = frozenset({"STOPPED", "WAITING", "IDLE", "PARKED", "PAUSED"})
_PARKED_WAKE_MODES: frozenset[str] = frozenset({"mentions", "waiting", "stopped", "idle", "paused"})


@dataclass(frozen=True)
class SwarmMemberRecord:
    """Normalized record from `.system_generated/swarm/members.json`."""

    name: str
    conversation_id: str
    role: str = "worker"
    phase: str = ""
    desired_state: str = ""
    wake_mode: str = ""
    killed: bool = False


def collect_plan_item_tokens(item: Any, tokens: Set[str]) -> None:
    """Collects non-empty conversation/member identifiers from a plan or channel item."""
    if isinstance(item, str) and item.strip():
        tokens.add(item.strip())
    elif isinstance(item, dict):
        for id_k in ("conversation_id", "conversationId", "id", "name", "agent_id", "worker_id"):
            val = item.get(id_k)
            if isinstance(val, str) and val.strip():
                tokens.add(val.strip())


def _iter_raw_member_entries(raw_members: Any) -> list[Tuple[str, Dict[str, Any]]]:
    entries: list[Tuple[str, Dict[str, Any]]] = []
    if isinstance(raw_members, dict):
        for name, entry in raw_members.items():
            if isinstance(entry, dict):
                entries.append((str(name or "").strip(), entry))
    elif isinstance(raw_members, list):
        for entry in raw_members:
            if isinstance(entry, dict):
                m_name = str(entry.get("name") or entry.get("agent_name") or "").strip()
                entries.append((m_name, entry))
    return entries


def load_swarm_members_state(
    b_dir: Path,
    active_conv_id: Optional[str],
) -> Tuple[Dict[str, SwarmMemberRecord], Set[str], Set[str]]:
    """
    Parses `<brain>/<cid>/.system_generated/swarm/members.json` (`v2.41.0`–`v2.41.2`).
    Returns `(live_members_by_cid, live_tokens, killed_tokens)`.
    """
    live_members: Dict[str, SwarmMemberRecord] = {}
    live_tokens: Set[str] = set()
    killed_tokens: Set[str] = set()
    if not active_conv_id:
        return live_members, live_tokens, killed_tokens

    members_file = b_dir / active_conv_id / ".system_generated" / "swarm" / "members.json"
    if not members_file.is_file():
        return live_members, live_tokens, killed_tokens
    try:
        if members_file.stat().st_size > _MAX_SWARM_JSON_BYTES:
            return live_members, live_tokens, killed_tokens
        data = json.loads(members_file.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return live_members, live_tokens, killed_tokens
    if not isinstance(data, dict):
        return live_members, live_tokens, killed_tokens

    for member_name, entry in _iter_raw_member_entries(data.get("members")):
        cid = str(entry.get("conversation_id") or entry.get("conversationId") or entry.get("id") or "").strip()
        role = str(entry.get("role") or "").strip()
        killed = bool(entry.get("killed", False))
        is_coord = (cid == active_conv_id) or (member_name == "coordinator") or (role.lower() == "coordinator")
        if killed:
            if cid and cid != active_conv_id:
                killed_tokens.add(cid)
            if member_name and not is_coord:
                killed_tokens.add(member_name)
            continue
        if is_coord:
            continue
        rec = SwarmMemberRecord(
            name=member_name,
            conversation_id=cid,
            role=role or "worker",
            phase=str(entry.get("phase") or "").strip(),
            desired_state=str(entry.get("desired_state") or entry.get("desiredState") or "").strip(),
            wake_mode=str(entry.get("wake_mode") or entry.get("wakeMode") or "").strip(),
            killed=False,
        )
        if cid:
            live_members[cid] = rec
            live_tokens.add(cid)
        if member_name:
            live_tokens.add(member_name)
    return live_members, live_tokens, killed_tokens


def is_swarm_member_parked(rec: SwarmMemberRecord, age: float, stale_threshold: int) -> bool:
    """Returns True when a non-killed swarm worker is stopped, waiting on board, or idle past stale_threshold."""
    if rec.killed:
        return False
    if rec.phase.strip().upper() in _PARKED_PHASES or rec.desired_state.strip().upper() in ("STOPPED", "PAUSED"):
        return True
    if rec.wake_mode.strip().lower() in _PARKED_WAKE_MODES:
        return True
    return age > stale_threshold


def extract_swarm_plan_tokens(b_dir: Path, active_conv_id: str) -> Set[str]:
    """Extracts non-killed worker/channel tokens from `members.json`, `plan.json`, and `channels/`."""
    tokens: Set[str] = set()
    swarm_dir = b_dir / active_conv_id / ".system_generated" / "swarm"
    swarm_plan = swarm_dir / "plan.json"
    if swarm_plan.is_file():
        try:
            plan_data = json.loads(swarm_plan.read_text(encoding="utf-8", errors="replace"))
            if isinstance(plan_data, dict):
                for key in ("workers", "members", "agents", "nodes", "tasks", "threads", "channels"):
                    items = plan_data.get(key)
                    if isinstance(items, list):
                        for item in items:
                            collect_plan_item_tokens(item, tokens)
                    elif isinstance(items, dict):
                        for dict_k, dict_v in items.items():
                            if isinstance(dict_k, str) and dict_k.strip():
                                tokens.add(dict_k.strip())
                            collect_plan_item_tokens(dict_v, tokens)
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            pass

    channels_dir = swarm_dir / "channels"
    if channels_dir.is_dir():
        try:
            for entry in channels_dir.iterdir():
                if entry.name.startswith("."):
                    continue
                if entry.stem.strip():
                    tokens.add(entry.stem.strip())
                if entry.is_file() and entry.suffix == ".json" and entry.stat().st_size <= 131_072:
                    try:
                        ch_data = json.loads(entry.read_text(encoding="utf-8", errors="replace"))
                        if isinstance(ch_data, list):
                            for item in ch_data:
                                collect_plan_item_tokens(item, tokens)
                        else:
                            collect_plan_item_tokens(ch_data, tokens)
                    except (OSError, json.JSONDecodeError, ValueError, TypeError):
                        pass
        except OSError:
            pass

    _, live_tokens, killed_tokens = load_swarm_members_state(b_dir, active_conv_id)
    return (tokens - killed_tokens) | live_tokens


__all__ = [
    "SwarmMemberRecord",
    "collect_plan_item_tokens",
    "extract_swarm_plan_tokens",
    "is_swarm_member_parked",
    "load_swarm_members_state",
]
