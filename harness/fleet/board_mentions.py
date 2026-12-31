# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Pure @mention, @#channel, [done]/[stall]/[blocker]/[need-human], and Screenshot: parser for Fleet Board.

Mirrors Antigravity native Swarm board mention & screenshot semantics (pure functions,
zero I/O, CPython >=3.12 stdlib only).
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

MAIN_CHANNEL = "main"
ALL_CHANNELS = "*"
MAX_POSTED_FRAMES = 24
MAX_CAPTION_WORDS = 10
MAX_CAPTION_CHARS = 80

_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_.-])@([A-Za-z0-9][A-Za-z0-9_-]{0,63})(?![A-Za-z0-9_-])")
_CHANNEL_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_.-])@#([A-Za-z0-9][A-Za-z0-9_-]{0,63})(?![A-Za-z0-9_-])")
_DONE_TAG_RE = re.compile(r"\[done\]", re.IGNORECASE)
_STALL_TAG_RE = re.compile(r"\[stall\]", re.IGNORECASE)
_BLOCKER_TAG_RE = re.compile(r"\[(?:blocker|need-human)\]", re.IGNORECASE)
_SEQ_REF_RE = re.compile(r"(?<![A-Za-z0-9_@#])#(\d+)\b")
_FENCED_CODE_RE = re.compile(r"(`{3,})[\s\S]*?\1")
_DOUBLE_INLINE_CODE_RE = re.compile(r"``[^\n]*?``")
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_NUMBERED_MEMBER_RE = re.compile(r"^(.+)-(\d+)$")
_ALL_CHANNEL_ROLES = frozenset({"coordinator", "monitor", "narrator"})
_ROLE_WORKER_RE = re.compile(r"^(?:narrator|monitor|fleet-monitor)(?:-\d+)?$", re.IGNORECASE)

# Exact parity with Antigravity builtin swarm_board/main.mjs:1665
SCREENSHOT_RE = re.compile(
    r"^\s*(?:[-*]\s*)?screenshot:\s*`?((?:[A-Za-z]:[\\/]|/)[^\s`|]+\.(?:png|jpe?g|webp))`?\s*(?:\|\s*(.+?))?\s*$",
    re.IGNORECASE | re.MULTILINE,
)


def _normalize_caption(raw: Optional[str]) -> str:
    """Trim screenshot caption to at most 10 words and 80 chars."""
    if not raw:
        return ""
    words = raw.strip().split()
    if not words:
        return ""
    clipped = " ".join(words[:MAX_CAPTION_WORDS])
    return clipped[:MAX_CAPTION_CHARS].rstrip()


def _strip_code_spans(text: str) -> str:
    """Strip fenced code blocks (```...```) and inline code spans (`...`) from text."""
    if not text or "`" not in text:
        return text or ""
    cleaned = _FENCED_CODE_RE.sub("\n", text)
    cleaned = _DOUBLE_INLINE_CODE_RE.sub(" ", cleaned)
    return _INLINE_CODE_RE.sub(" ", cleaned)


def extract_mentions(text: str) -> Tuple[List[str], bool]:
    """Extract unique lowercased @name / @prefix tokens (excluding @all) and @all broadcast flag."""
    mentions: List[str] = []
    seen: Set[str] = set()
    broadcast = False
    for match in _MENTION_RE.finditer(_strip_code_spans(text or "")):
        token = match.group(1).lower()
        if token == "all":
            broadcast = True
            continue
        if token not in seen:
            seen.add(token)
            mentions.append(token)
    return mentions, broadcast


def extract_channel_mentions(text: str) -> List[str]:
    """Extract unique lowercased @#channel references in order of appearance."""
    channels: List[str] = []
    seen: Set[str] = set()
    for match in _CHANNEL_MENTION_RE.finditer(_strip_code_spans(text or "")):
        ch = match.group(1).lower()
        if ch not in seen:
            seen.add(ch)
            channels.append(ch)
    return channels


def extract_screenshots(text: str, *, max_frames: int = MAX_POSTED_FRAMES) -> List[Dict[str, str]]:
    """Extract Screenshot: <abs_path> | <caption <=10 words> lines (deduped by path, capped at 24)."""
    cap = max(1, min(int(max_frames), MAX_POSTED_FRAMES))
    by_path: Dict[str, Dict[str, str]] = {}
    for match in SCREENSHOT_RE.finditer(text or ""):
        path = match.group(1).strip()
        caption = _normalize_caption(match.group(2))
        by_path.pop(path, None)
        by_path[path] = {"path": path, "caption": caption}
    frames = list(by_path.values())
    return frames[-cap:]


def extract_seq_refs(text: str) -> List[int]:
    """Extract unique #seq integer references from post text."""
    refs: List[int] = []
    seen: Set[int] = set()
    for match in _SEQ_REF_RE.finditer(_strip_code_spans(text or "")):
        num = int(match.group(1))
        if num > 0 and num not in seen:
            seen.add(num)
            refs.append(num)
    return refs


def parse_post(text: str, *, kind: Optional[str] = None) -> Dict[str, Any]:
    """Parse a Fleet Board post into mentions, channel mentions, tags, screenshots, and seq refs."""
    body = str(text or "")
    stripped = _strip_code_spans(body)
    mentions, broadcast = extract_mentions(stripped)
    channel_mentions = extract_channel_mentions(stripped)
    is_brief = (kind or "").strip().lower() == "brief"
    is_done = False if is_brief else bool(_DONE_TAG_RE.search(stripped))
    is_stall = False if is_brief else bool(_STALL_TAG_RE.search(stripped))
    is_blocker = False if is_brief else bool(_BLOCKER_TAG_RE.search(stripped))
    tags: List[str] = []
    if is_done:
        tags.append("done")
    if is_stall:
        tags.append("stall")
    if is_blocker:
        tags.append("blocker")
    return {
        "mentions": mentions,
        "channel_mentions": channel_mentions,
        "broadcast": broadcast,
        "tags": tags,
        "is_done": is_done,
        "is_stall": is_stall,
        "is_blocker": is_blocker,
        "screenshots": extract_screenshots(body),
        "seq_refs": extract_seq_refs(stripped),
    }


def _iter_members(members: Any) -> List[Dict[str, Any]]:
    """Normalize roster passed as list[dict] or dict[name -> dict] into list of member dicts."""
    if not members:
        return []
    if isinstance(members, Mapping):
        out: List[Dict[str, Any]] = []
        for name, item in members.items():
            row = dict(item) if isinstance(item, Mapping) else {}
            row.setdefault("name", str(name))
            out.append(row)
        return out
    out = []
    for item in members:
        if isinstance(item, Mapping):
            out.append(dict(item))
        elif isinstance(item, str) and item.strip():
            out.append({"name": item.strip()})
    return out


def _member_effective_channels(member: Mapping[str, Any]) -> Set[str]:
    """Return effective channel subscription set for a member ('*' means all channels)."""
    raw = member.get("channels")
    if raw is None and "channels_json" in member:
        cj = member.get("channels_json")
        if isinstance(cj, str) and cj.strip():
            try:
                parsed = json.loads(cj)
                if isinstance(parsed, list):
                    raw = parsed
            except json.JSONDecodeError:
                raw = None
    if isinstance(raw, (list, tuple, set)):
        cleaned = {str(c).strip().lower() for c in raw if str(c).strip()}
        if cleaned:
            return cleaned
    role = str(member.get("role") or "worker").strip().lower()
    name = str(member.get("name") or "").strip().lower()
    if role in _ALL_CHANNEL_ROLES or (role in {"", "worker"} and _ROLE_WORKER_RE.match(name)):
        return {ALL_CHANNELS}
    return {MAIN_CHANNEL}


def _member_is_killed(member: Mapping[str, Any]) -> bool:
    if bool(member.get("killed")):
        return True
    return str(member.get("state") or "").strip().lower() == "killed"


def _member_matches_token(member_name_lower: str, tokens: Set[str]) -> bool:
    """Match exact @name or numbered group @prefix for '<prefix>-<digits>'."""
    if member_name_lower in tokens:
        return True
    match = _NUMBERED_MEMBER_RE.match(member_name_lower)
    return bool(match and match.group(1) in tokens)


def _active_channel_set(channels: Any) -> Optional[Set[str]]:
    """Build set of active (non-archived) channel names; None if no channel registry supplied."""
    if channels is None:
        return None
    active: Set[str] = set()
    if isinstance(channels, Mapping):
        for name, item in channels.items():
            if isinstance(item, Mapping):
                if not bool(item.get("archived", False)):
                    active.add(str(item.get("name") or name).strip().lower())
            elif item:
                active.add(str(name).strip().lower())
        return active
    for item in channels:
        if isinstance(item, Mapping):
            ch_name = str(item.get("name") or "").strip().lower()
            if ch_name and not bool(item.get("archived", False)):
                active.add(ch_name)
        elif isinstance(item, str) and item.strip():
            active.add(item.strip().lower())
    return active


def resolve_wake_targets(
    post: Any,
    members: Any,
    channels: Any = None,
) -> List[str]:
    """Return exact ordered list of member names to wake for a post (never killed or self)."""
    if isinstance(post, str):
        sender = ""
        parsed = parse_post(post)
    elif isinstance(post, Mapping):
        sender = str(post.get("agent") or post.get("sender") or "").strip().lower()
        if "text" in post and isinstance(post.get("text"), str):
            raw_kind = post.get("kind")
            parsed = parse_post(post["text"], kind=str(raw_kind) if raw_kind is not None else None)
        else:
            parsed = {
                "mentions": [str(m).lower() for m in (post.get("mentions") or [])],
                "channel_mentions": [str(c).lower() for c in (post.get("channel_mentions") or [])],
                "broadcast": bool(post.get("broadcast", False)),
            }
    else:
        return []

    mention_tokens = {str(m).lower() for m in parsed.get("mentions", ())}
    ch_mentions = [str(c).lower() for c in parsed.get("channel_mentions", ())]
    broadcast = bool(parsed.get("broadcast", False))
    if not mention_tokens and not ch_mentions and not broadcast:
        return []

    active_channels = _active_channel_set(channels)
    live_ch_mentions = [
        ch
        for ch in ch_mentions
        if ch != MAIN_CHANNEL and (active_channels is None or ch in active_channels)
    ]

    targets: List[str] = []
    seen: Set[str] = set()
    for member in _iter_members(members):
        name = str(member.get("name") or "").strip()
        if not name:
            continue
        low_name = name.lower()
        if low_name == sender or _member_is_killed(member) or low_name in seen:
            continue

        eff_channels = _member_effective_channels(member)
        woke = False
        if broadcast:
            woke = True
        elif mention_tokens and _member_matches_token(low_name, mention_tokens):
            woke = True
        elif live_ch_mentions:
            if ALL_CHANNELS in eff_channels or any(ch in eff_channels for ch in live_ch_mentions):
                woke = True

        if woke:
            seen.add(low_name)
            targets.append(name)
    return targets


def collect_board_screenshots(
    messages: Iterable[Mapping[str, Any]],
    members: Any = None,
    *,
    max_frames: int = MAX_POSTED_FRAMES,
) -> List[Dict[str, Any]]:
    """Collect deduplicated worker Screenshot: frames across messages (capped at 24)."""
    cap = max(1, min(int(max_frames), MAX_POSTED_FRAMES))
    roster_by_name: Dict[str, Dict[str, Any]] = {}
    for m in _iter_members(members):
        n = str(m.get("name") or "").strip().lower()
        if n:
            roster_by_name[n] = m

    frames_by_path: Dict[str, Dict[str, Any]] = {}
    for msg in messages:
        agent = str(msg.get("agent") or "").strip()
        low_agent = agent.lower()
        if roster_by_name:
            who = roster_by_name.get(low_agent)
            if who is not None:
                role = str(who.get("role") or "worker").strip().lower()
                if role in _ALL_CHANNEL_ROLES or _ROLE_WORKER_RE.match(low_agent):
                    continue
        elif low_agent in _ALL_CHANNEL_ROLES or _ROLE_WORKER_RE.match(low_agent):
            continue

        seq = int(msg.get("seq") or 0)
        created_at = str(msg.get("created_at") or "")
        for shot in extract_screenshots(str(msg.get("text") or ""), max_frames=cap):
            path = shot["path"]
            frames_by_path.pop(path, None)
            frames_by_path[path] = {
                "path": path,
                "caption": shot["caption"],
                "seq": seq,
                "agent": agent,
                "created_at": created_at,
            }
    return list(frames_by_path.values())[-cap:]


__all__ = [
    "ALL_CHANNELS",
    "MAIN_CHANNEL",
    "MAX_CAPTION_CHARS",
    "MAX_CAPTION_WORDS",
    "MAX_POSTED_FRAMES",
    "SCREENSHOT_RE",
    "collect_board_screenshots",
    "extract_channel_mentions",
    "extract_mentions",
    "extract_screenshots",
    "extract_seq_refs",
    "parse_post",
    "resolve_wake_targets",
]
