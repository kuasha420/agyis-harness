# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Zero-token Desktop + CLI `.system_generated/swarm/` rollup reader (`harness/fleet/subswarm_reader.py`).

Scans both Desktop (`~/.gemini/antigravity/brain/<cid>/.system_generated/swarm/`)
and CLI (`~/.gemini/antigravity-cli/brain/<cid>/.system_generated/swarm/`) via
`resolve_app_data_roots()`, using bounded `OrderedDict` caching (`MAX_SWARM_CACHE = 64`)
keyed by `(path, mtime_ns, size)` plus incremental byte-offset tailing on `board.jsonl`
verified by `(inode, size, first_64_bytes)` for `<0.2ms` steady-state reads.
"""

from __future__ import annotations

from collections import OrderedDict, deque
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import threading
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from harness.crosstalk.crosstalk_db import resolve_app_data_roots
from harness.fleet.board_mentions import extract_screenshots, parse_post

MAX_SWARM_CACHE = 64
MAX_RECENT_MESSAGES = 40
MAX_RECENT_EDGES = 64
MAX_SCREENSHOTS = 24
MAX_MSG_TEXT_CHARS = 1000
MAX_JSON_BYTES = 256 * 1024
MAX_BOARD_TAIL_BYTES = 4 * 1024 * 1024
MAX_COLD_SCAN_BYTES = MAX_BOARD_TAIL_BYTES
IDLE_COORDINATOR_MONITOR_SECONDS = 1800.0
_OPEN_RO_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)

_FENCED_CODE_RE = re.compile(r"(`{3,})[\s\S]*?\1")
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_.-])@([A-Za-z0-9][A-Za-z0-9_-]{0,63})(?![A-Za-z0-9_-])")
_TERMINAL_MEMBER_STATES = frozenset({"killed", "stopped", "done", "failed"})
_CLOSED_SWARM_STATUSES = frozenset({"done", "completed", "closed"})
_INFRA_MEMBER_ROLES = frozenset({"coordinator", "monitor"})
_INFRA_MEMBER_NAME_RE = re.compile(r"^(?:coordinator|monitor|fleet-monitor)(?:-\d+)?$", re.IGNORECASE)

_CACHE_LOCK = threading.Lock()
_JSON_CACHE: OrderedDict[Tuple[str, int, int, int], Any] = OrderedDict()
_BOARD_TAIL_CACHE: OrderedDict[str, Dict[str, Any]] = OrderedDict()
_ROLLUP_CACHE: OrderedDict[Tuple[str, Tuple[Any, ...]], Tuple[Dict[str, Any], bool, float]] = OrderedDict()


def clear_subswarm_caches() -> None:
    """Clear bounded in-memory JSON, rollup, and board.jsonl tail caches."""
    with _CACHE_LOCK:
        _JSON_CACHE.clear()
        _BOARD_TAIL_CACHE.clear()
        _ROLLUP_CACHE.clear()


def _infer_surface(app_root: Path) -> str:
    name = app_root.name.lower()
    if name.endswith("-cli"):
        return "cli"
    if name.endswith("-ide"):
        return "ide"
    return "desktop"


def _is_safe_cid(cid: str) -> bool:
    return (
        bool(cid)
        and cid != "."
        and "/" not in cid
        and "\\" not in cid
        and ".." not in cid
        and "\x00" not in cid
    )


def _is_real_dir(path: Path) -> bool:
    """Return True iff `path` is an existing real directory (never a symlink)."""
    try:
        st = os.lstat(path)
        return not stat.S_ISLNK(st.st_mode) and stat.S_ISDIR(st.st_mode)
    except OSError:
        return False


def _resolve_safe_swarm_dir(brain_dir: Path, cid: str) -> Optional[Path]:
    """Resolve `brain/<cid>/.system_generated/swarm` rejecting any symlinked component."""
    if not _is_safe_cid(cid):
        return None
    cid_dir = brain_dir / cid
    if not _is_real_dir(cid_dir):
        return None
    sys_gen_dir = cid_dir / ".system_generated"
    if not _is_real_dir(sys_gen_dir):
        return None
    swarm_dir = sys_gen_dir / "swarm"
    if not _is_real_dir(swarm_dir):
        return None
    return swarm_dir


def _open_regular_ro(path: Path) -> Optional[Tuple[int, os.stat_result]]:
    """Open `path` read-only with O_NOFOLLOW|O_NONBLOCK and verify S_ISREG on fstat."""
    try:
        st_l = os.lstat(path)
        if stat.S_ISLNK(st_l.st_mode) or not stat.S_ISREG(st_l.st_mode):
            return None
        fd = os.open(path, _OPEN_RO_FLAGS)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            os.close(fd)
            return None
        return fd, st
    except OSError:
        try:
            os.close(fd)
        except OSError:
            pass
        return None


def _read_json_cached(path: Path) -> Tuple[Optional[Any], float]:
    """Read a regular, bounded (`<= MAX_JSON_BYTES`) JSON file via bounded OrderedDict cache."""
    try:
        st_l = os.lstat(path)
    except OSError:
        return None, 0.0
    if stat.S_ISLNK(st_l.st_mode) or not stat.S_ISREG(st_l.st_mode):
        return None, 0.0
    if st_l.st_size > MAX_JSON_BYTES:
        return None, 0.0
    mtime_sec = float(st_l.st_mtime)
    ck = (str(path), st_l.st_ino, st_l.st_mtime_ns, st_l.st_size)
    with _CACHE_LOCK:
        if ck in _JSON_CACHE:
            _JSON_CACHE.move_to_end(ck)
            return _JSON_CACHE[ck], mtime_sec
    opened = _open_regular_ro(path)
    if opened is None:
        return None, 0.0
    fd, st = opened
    try:
        if st.st_size > MAX_JSON_BYTES:
            return None, 0.0
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            raw_bytes = fh.read(MAX_JSON_BYTES + 1)
    except OSError:
        return None, 0.0
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
    if len(raw_bytes) > MAX_JSON_BYTES:
        return None, 0.0
    mtime_sec = float(st.st_mtime)
    ck = (str(path), st.st_ino, st.st_mtime_ns, st.st_size)
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None, mtime_sec
    with _CACHE_LOCK:
        _JSON_CACHE[ck] = parsed
        _JSON_CACHE.move_to_end(ck)
        while len(_JSON_CACHE) > MAX_SWARM_CACHE:
            _JSON_CACHE.popitem(last=False)
    return parsed, mtime_sec


def _extract_mentions_plain(text: str) -> List[str]:
    if not text or "@" not in text:
        return []
    cleaned = _INLINE_CODE_RE.sub(" ", _FENCED_CODE_RE.sub("\n", text)) if "`" in text else text
    out: List[str] = []
    seen = set()
    for match in _MENTION_RE.finditer(cleaned):
        tok = match.group(1).lower()
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


def _empty_board_state() -> Dict[str, Any]:
    return {
        "inode": 0,
        "size": 0,
        "mtime_ns": 0,
        "offset": 0,
        "head_sig": b"",
        "head_seq": 0,
        "coordinator_done": False,
        "coordinator_done_seq": 0,
        "last_post_seq": {},
        "last_post_mentions": {},
        "last_post_text": {},
        "recent_messages": deque(maxlen=MAX_RECENT_MESSAGES),
        "recent_edges": deque(maxlen=MAX_RECENT_EDGES),
        "screenshots": OrderedDict(),
    }


def _ingest_board_line(raw_line: bytes, state: Dict[str, Any]) -> bool:
    stripped = raw_line.strip()
    if not stripped:
        return True
    try:
        obj = json.loads(stripped.decode("utf-8", errors="replace"))
    except (json.JSONDecodeError, ValueError):
        return False
    if not isinstance(obj, dict):
        return True
    raw_seq = obj.get("seq")
    seq = int(raw_seq) if isinstance(raw_seq, int) and not isinstance(raw_seq, bool) else 0
    agent = str(obj.get("agent") or "").strip()
    raw_text = str(obj.get("text") or "")
    ts = str(obj.get("time") or obj.get("created_at") or "").strip()
    kind = str(obj.get("kind") or "post").strip() or "post"

    if seq > state["head_seq"]:
        state["head_seq"] = seq
    if agent:
        agent_low = agent.lower()
        if seq >= state["last_post_seq"].get(agent_low, 0):
            state["last_post_seq"][agent_low] = seq
            first_line = next((ln.strip() for ln in raw_text.splitlines() if ln.strip()), "")
            state["last_post_text"][agent_low] = first_line[:120]
        mentions = _extract_mentions_plain(raw_text)
        targets = [m for m in mentions if m != agent_low]
        if targets:
            state["last_post_mentions"][agent_low] = (seq, targets[:8])
            for tgt in targets[:8]:
                state["recent_edges"].append({"seq": seq, "from": agent, "to": tgt, "kind": kind, "ts": ts})
        if agent_low == "coordinator":
            parsed_post = parse_post(raw_text, kind=kind)
            has_mentions = bool(
                parsed_post["mentions"] or parsed_post["broadcast"] or parsed_post["channel_mentions"]
            )
            is_closeout = (bool(parsed_post["is_done"]) or kind.lower() == "done") and not has_mentions
            if is_closeout:
                if seq >= state["coordinator_done_seq"]:
                    state["coordinator_done"] = True
                    state["coordinator_done_seq"] = seq
            elif kind.lower() == "brief" or has_mentions:
                if seq == 0 or seq > state["coordinator_done_seq"]:
                    state["coordinator_done"] = False

    for shot in extract_screenshots(raw_text, max_frames=MAX_SCREENSHOTS):
        spath = shot["path"]
        state["screenshots"].pop(spath, None)
        state["screenshots"][spath] = {"path": spath, "caption": shot["caption"], "seq": seq, "agent": agent}
        while len(state["screenshots"]) > MAX_SCREENSHOTS:
            state["screenshots"].popitem(last=False)

    clipped = raw_text if len(raw_text) <= MAX_MSG_TEXT_CHARS else (raw_text[:MAX_MSG_TEXT_CHARS] + "...")
    state["recent_messages"].append({"seq": seq, "agent": agent, "text": clipped, "time": ts, "kind": kind})
    return True


def _consume_board_chunk(chunk: bytes, state: Dict[str, Any]) -> int:
    consumed = 0
    pos = 0
    total = len(chunk)
    while pos < total:
        nl = chunk.find(b"\n", pos)
        if nl >= 0:
            _ingest_board_line(chunk[pos:nl], state)
            pos = nl + 1
            consumed = pos
        else:
            tail = chunk[pos:]
            if not tail.strip() or _ingest_board_line(tail, state):
                consumed = total
            break
    return consumed


def _snapshot_board_state(state: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "head_seq": state["head_seq"],
        "coordinator_done": state["coordinator_done"],
        "last_post_seq": dict(state["last_post_seq"]),
        "last_post_mentions": dict(state["last_post_mentions"]),
        "last_post_text": dict(state["last_post_text"]),
        "recent_messages": list(state["recent_messages"]),
        "recent_edges": list(state["recent_edges"]),
        "screenshots": list(state["screenshots"].values()),
    }


def _read_board_tail(board_path: Path) -> Tuple[Dict[str, Any], float]:
    """Incrementally tail regular `board.jsonl` (`<= MAX_BOARD_TAIL_BYTES`) with O_NOFOLLOW + S_ISREG."""
    key = str(board_path)
    opened = _open_regular_ro(board_path)
    if opened is None:
        with _CACHE_LOCK:
            _BOARD_TAIL_CACHE.pop(key, None)
        return _snapshot_board_state(_empty_board_state()), 0.0
    fd, st = opened
    mtime_sec = float(st.st_mtime)

    try:
        with _CACHE_LOCK:
            entry = _BOARD_TAIL_CACHE.get(key)
            with os.fdopen(fd, "rb") as fh:
                fd = -1
                first_64 = fh.read(64)
                prefix_ok = False
                if entry is not None and entry["inode"] == st.st_ino and st.st_size >= entry["offset"]:
                    prev_sig = entry["head_sig"]
                    prefix_ok = (first_64 == prev_sig) if entry["offset"] >= 64 else first_64.startswith(prev_sig)
                delta = (st.st_size - entry["offset"]) if entry is not None else -1

                if prefix_ok and entry is not None and 0 <= delta <= MAX_BOARD_TAIL_BYTES and (
                    delta > 0
                    or (st.st_size == entry["size"] and entry["offset"] == st.st_size and st.st_mtime_ns == entry["mtime_ns"])
                ):
                    if delta > 0:
                        fh.seek(entry["offset"])
                        chunk = fh.read(MAX_BOARD_TAIL_BYTES)
                        entry["offset"] += _consume_board_chunk(chunk, entry)
                        entry["size"] = max(st.st_size, entry["offset"])
                        entry["mtime_ns"] = st.st_mtime_ns
                        entry["head_sig"] = first_64
                    _BOARD_TAIL_CACHE.move_to_end(key)
                else:
                    entry = _empty_board_state()
                    entry["inode"] = st.st_ino
                    entry["size"] = st.st_size
                    entry["mtime_ns"] = st.st_mtime_ns
                    entry["head_sig"] = first_64
                    start_off = 0
                    if st.st_size > MAX_BOARD_TAIL_BYTES:
                        start_off = st.st_size - MAX_BOARD_TAIL_BYTES
                        fh.seek(start_off)
                        raw = fh.read(MAX_BOARD_TAIL_BYTES)
                        first_nl = raw.find(b"\n")
                        if first_nl >= 0:
                            start_off += first_nl + 1
                            raw = raw[first_nl + 1 :]
                        else:
                            start_off += len(raw)
                            raw = b""
                    else:
                        fh.seek(0)
                        raw = fh.read(MAX_BOARD_TAIL_BYTES)
                    entry["offset"] = start_off + _consume_board_chunk(raw, entry)
                    _BOARD_TAIL_CACHE[key] = entry
                    _BOARD_TAIL_CACHE.move_to_end(key)
                    while len(_BOARD_TAIL_CACHE) > MAX_SWARM_CACHE:
                        _BOARD_TAIL_CACHE.popitem(last=False)
            snap = _snapshot_board_state(entry)
    except OSError:
        return _snapshot_board_state(_empty_board_state()), 0.0
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
    return snap, mtime_sec


def _derive_member_state(raw: Mapping[str, Any]) -> Tuple[str, bool]:
    phase_up = str(raw.get("phase") or "").strip().upper()
    desired_up = str(raw.get("desired_state") or "").strip().upper()
    killed = bool(raw.get("killed")) or phase_up == "KILLED" or desired_up == "KILLED"
    if killed:
        return "killed", True
    explicit_state = str(raw.get("state") or "").strip().lower()
    if explicit_state:
        return explicit_state, explicit_state == "killed"
    if phase_up in {"STOPPED", "DONE", "COMPLETED"} or desired_up == "STOPPED":
        return "stopped", False
    if phase_up in {"STARTING", "SPAWNING", "INIT"}:
        return "starting", False
    if phase_up in {"FAILED", "ERROR"}:
        return "failed", False
    wake_mode = str(raw.get("wake_mode") or "").strip().lower()
    if wake_mode in {"mentions", "any", "waiting", "parked"}:
        return "waiting", False
    if wake_mode == "working" or phase_up == "RUNNING":
        return "working", False
    return "waiting", False


def _normalize_waiting_on(
    name: str,
    raw: Mapping[str, Any],
    state: str,
    killed: bool,
    board_snap: Mapping[str, Any],
) -> List[str]:
    explicit = raw.get("waiting_on")
    if isinstance(explicit, list):
        return [str(x).strip() for x in explicit if str(x).strip()]
    if isinstance(explicit, str) and explicit.strip():
        return [explicit.strip()]
    if killed or state != "waiting":
        return []
    mention_info = board_snap["last_post_mentions"].get(name.lower())
    if not mention_info:
        return []
    post_seq, targets = mention_info
    last_posts = board_snap["last_post_seq"]
    return [t for t in targets if t != "all" and t != name.lower() and int(last_posts.get(t, 0)) < post_seq]


def _file_sig(path: Path) -> Tuple[int, int, int]:
    try:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return (0, 0, 0)
        return (st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        return (0, 0, 0)


def _board_head_sig(path: Path) -> bytes:
    opened = _open_regular_ro(path)
    if opened is None:
        return b""
    fd, _st = opened
    try:
        buf = bytearray()
        while len(buf) < 64:
            chunk = os.read(fd, 64 - len(buf))
            if not chunk:
                break
            buf.extend(chunk)
        return bytes(buf)
    except OSError:
        return b""
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _build_workers_and_edges(
    raw_members: Mapping[str, Any],
    plan_tasks: Mapping[str, Any],
    board_snap: Mapping[str, Any],
    updated_at: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
    workers: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = list(board_snap["recent_edges"])
    head = int(board_snap["head_seq"] or 0)
    last_posts = board_snap["last_post_seq"]
    last_texts = board_snap["last_post_text"]

    for name, raw_val in raw_members.items():
        if not isinstance(raw_val, Mapping):
            continue
        state, killed = _derive_member_state(raw_val)
        name_low = str(name).lower()
        last_read = int(raw_val.get("last_read_seq") or 0)
        last_post = int(last_posts.get(name_low, raw_val.get("last_post_seq") or 0))
        if last_read > head:
            head = last_read
        waiting_on = _normalize_waiting_on(name, raw_val, state, killed, board_snap)
        activity = (
            str(raw_val.get("activity") or "").strip()
            or last_texts.get(name_low, "")
            or str(plan_tasks.get(name) or "")[:120]
        )
        workers.append({
            "name": str(name),
            "role": str(raw_val.get("role") or "worker"),
            "state": state,
            "phase": str(raw_val.get("phase") or raw_val.get("desired_state") or state.upper()),
            "model": str(raw_val.get("applied_model") or raw_val.get("model") or raw_val.get("desired_model") or ""),
            "workspace_mode": str(raw_val.get("workspace_mode") or "inherit"),
            "steps": int(raw_val.get("steps") or 0),
            "last_post_seq": last_post,
            "last_read_seq": last_read,
            "waiting_on": waiting_on,
            "killed": killed,
            "conversation_id": str(raw_val.get("conversation_id") or ""),
            "activity": activity,
        })
        if raw_val.get("waiting_on") and waiting_on:
            for tgt in waiting_on:
                edges.append({"seq": last_post, "from": str(name), "to": tgt, "kind": "waiting_on", "ts": updated_at})

    workers.sort(key=lambda w: (1 if w["killed"] else 0, 0 if w["role"] == "coordinator" else 1, w["name"]))
    return workers, edges[-MAX_RECENT_EDGES:], head


def _is_coordinator_or_monitor(worker: Mapping[str, Any]) -> bool:
    role = str(worker.get("role") or "").strip().lower()
    if role in _INFRA_MEMBER_ROLES:
        return True
    name = str(worker.get("name") or "").strip().lower()
    return bool(_INFRA_MEMBER_NAME_RE.match(name))


def _finalize_rollup_liveness(
    base_rollup: Mapping[str, Any],
    *,
    coordinator_done: bool,
    max_mtime: float,
    now_ts: Optional[float] = None,
    idle_threshold_s: float = IDLE_COORDINATOR_MONITOR_SECONDS,
) -> Dict[str, Any]:
    """Apply live closeout & idle coordinator/monitor-only status without stale cache drift."""
    rollup = dict(base_rollup)
    workers = rollup.get("workers") or []
    live_workers = [
        w
        for w in workers
        if not w.get("killed") and str(w.get("state") or "").lower() not in _TERMINAL_MEMBER_STATES
    ]
    non_infra_live = [w for w in live_workers if not _is_coordinator_or_monitor(w)]
    eff_now = time.time() if now_ts is None else float(now_ts)
    eff_threshold = max(0.0, float(idle_threshold_s))
    idle_s = max(0.0, eff_now - max_mtime) if max_mtime > 0.0 else 0.0

    if coordinator_done or not live_workers:
        status = "done"
        active_count = 0
    elif not non_infra_live and max_mtime > 0.0 and idle_s > eff_threshold:
        status = "idle"
        active_count = 0
    else:
        status = "active"
        active_count = len(live_workers)

    rollup["status"] = status
    rollup["active_count"] = active_count
    return rollup


def _build_rollup(
    swarm_dir: Path,
    cid: str,
    surface: str,
    *,
    now_ts: Optional[float] = None,
    idle_threshold_s: float = IDLE_COORDINATOR_MONITOR_SECONDS,
) -> Optional[Dict[str, Any]]:
    if not _is_real_dir(swarm_dir):
        return None
    board_path = swarm_dir / "board.jsonl"
    s_swarm, s_members, s_plan, s_board = (
        _file_sig(swarm_dir / "swarm.json"),
        _file_sig(swarm_dir / "members.json"),
        _file_sig(swarm_dir / "plan.json"),
        _file_sig(board_path),
    )
    if s_swarm[0] == 0 and s_members[0] == 0 and s_board[0] == 0:
        return None
    head_sig = _board_head_sig(board_path) if s_board[0] != 0 else b""
    rkey = (str(swarm_dir), (surface, s_swarm, s_members, s_plan, s_board, head_sig))
    with _CACHE_LOCK:
        cached = _ROLLUP_CACHE.get(rkey)
        if cached is not None:
            _ROLLUP_CACHE.move_to_end(rkey)
            base_rollup, cached_done, cached_mtime = cached
            return _finalize_rollup_liveness(
                base_rollup,
                coordinator_done=cached_done,
                max_mtime=cached_mtime,
                now_ts=now_ts,
                idle_threshold_s=idle_threshold_s,
            )

    swarm_obj, m1 = _read_json_cached(swarm_dir / "swarm.json")
    members_obj, m2 = _read_json_cached(swarm_dir / "members.json")
    plan_obj, m3 = _read_json_cached(swarm_dir / "plan.json")
    board_snap, m4 = _read_board_tail(board_path)
    if swarm_obj is None and members_obj is None and m4 == 0.0:
        return None

    swarm_meta = swarm_obj if isinstance(swarm_obj, dict) else {}
    members_meta = members_obj if isinstance(members_obj, dict) else {}
    plan = plan_obj if isinstance(plan_obj, dict) else None
    raw_members = members_meta.get("members") if isinstance(members_meta.get("members"), dict) else {}
    plan_tasks = plan.get("tasks") if isinstance(plan, dict) and isinstance(plan.get("tasks"), dict) else {}
    max_mtime = max(m1, m2, m3, m4)
    updated_at = (
        datetime.fromtimestamp(max_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if max_mtime > 0.0
        else str(swarm_meta.get("created_at") or "")
    )
    workers, recent_edges, head = _build_workers_and_edges(raw_members, plan_tasks, board_snap, updated_at)
    coordinator_done = (
        bool(board_snap.get("coordinator_done"))
        or str(swarm_meta.get("status") or "").strip().lower() in _CLOSED_SWARM_STATUSES
    )
    plan_goal = plan.get("goal") if isinstance(plan, dict) and isinstance(plan.get("goal"), dict) else {}
    title = str(members_meta.get("title") or plan_goal.get("title") or "").strip()
    swarm_id = str(swarm_meta.get("swarm_id") or cid).strip() or cid

    base_rollup: Dict[str, Any] = {
        "swarm_id": swarm_id,
        "surface": surface,
        "title": title,
        "status": "active",
        "head": head,
        "active_count": 0,
        "total_count": len(workers),
        "plan": plan,
        "workers": workers,
        "recent_edges": recent_edges,
        "recent_messages": board_snap["recent_messages"],
        "screenshots": board_snap["screenshots"],
        "updated_at": updated_at,
    }
    with _CACHE_LOCK:
        _ROLLUP_CACHE[rkey] = (base_rollup, coordinator_done, max_mtime)
        _ROLLUP_CACHE.move_to_end(rkey)
        while len(_ROLLUP_CACHE) > MAX_SWARM_CACHE:
            _ROLLUP_CACHE.popitem(last=False)
    return _finalize_rollup_liveness(
        base_rollup,
        coordinator_done=coordinator_done,
        max_mtime=max_mtime,
        now_ts=now_ts,
        idle_threshold_s=idle_threshold_s,
    )


def read_subswarm_for_cid(
    cid: str,
    *,
    app_data_roots: Optional[Sequence[Union[str, Path]]] = None,
    now_ts: Optional[float] = None,
    idle_threshold_s: float = IDLE_COORDINATOR_MONITOR_SECONDS,
) -> Optional[Dict[str, Any]]:
    """O(1) direct lookup for a conversation's `.system_generated/swarm/` rollup."""
    clean_cid = str(cid or "").strip()
    if not _is_safe_cid(clean_cid):
        return None
    for app_root in resolve_app_data_roots(app_data_roots=app_data_roots):
        brain_dir = app_root / "brain"
        if not _is_real_dir(brain_dir):
            continue
        swarm_dir = _resolve_safe_swarm_dir(brain_dir, clean_cid)
        if swarm_dir is None:
            continue
        rollup = _build_rollup(
            swarm_dir,
            clean_cid,
            _infer_surface(app_root),
            now_ts=now_ts,
            idle_threshold_s=idle_threshold_s,
        )
        if rollup is not None:
            return rollup
    return None


def _dir_latest_mtime(swarm_dir: Path) -> float:
    best = 0.0
    for fname in ("board.jsonl", "members.json", "plan.json", "swarm.json"):
        try:
            st = os.lstat(swarm_dir / fname)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                continue
            if fname != "board.jsonl" and st.st_size > MAX_JSON_BYTES:
                continue
            if st.st_mtime > best:
                best = st.st_mtime
        except OSError:
            continue
    return best


def list_local_subswarms(
    *,
    app_data_roots: Optional[Sequence[Union[str, Path]]] = None,
    limit: int = 16,
    active_only: bool = False,
    now_ts: Optional[float] = None,
    idle_threshold_s: float = IDLE_COORDINATOR_MONITOR_SECONDS,
) -> List[Dict[str, Any]]:
    """Scan Desktop + CLI brain roots for `.system_generated/swarm/` directories, newest first."""
    eff_limit = max(1, min(64, int(limit)))
    candidates: List[Tuple[float, Path, str, str]] = []
    for app_root in resolve_app_data_roots(app_data_roots=app_data_roots):
        brain_dir = app_root / "brain"
        if not _is_real_dir(brain_dir):
            continue
        surface = _infer_surface(app_root)
        try:
            with os.scandir(brain_dir) as it:
                for ent in it:
                    if ent.is_symlink() or not ent.is_dir(follow_symlinks=False) or not _is_safe_cid(ent.name):
                        continue
                    swarm_dir = _resolve_safe_swarm_dir(brain_dir, ent.name)
                    if swarm_dir is None:
                        continue
                    mt = _dir_latest_mtime(swarm_dir)
                    if mt > 0.0:
                        candidates.append((mt, brain_dir, ent.name, surface))
        except OSError:
            continue

    candidates.sort(key=lambda item: (item[0], item[2]), reverse=True)
    results: List[Dict[str, Any]] = []
    seen_ids = set()
    for _mt, brain_dir, cid, surface in candidates:
        swarm_dir = _resolve_safe_swarm_dir(brain_dir, cid)
        if swarm_dir is None:
            continue
        rollup = _build_rollup(
            swarm_dir,
            cid,
            surface,
            now_ts=now_ts,
            idle_threshold_s=idle_threshold_s,
        )
        if rollup is None:
            continue
        sid = rollup["swarm_id"]
        if sid in seen_ids:
            continue
        if active_only and int(rollup.get("active_count") or 0) <= 0:
            continue
        seen_ids.add(sid)
        results.append(rollup)
        if len(results) >= eff_limit:
            break
    return results


__all__ = [
    "IDLE_COORDINATOR_MONITOR_SECONDS",
    "MAX_BOARD_TAIL_BYTES",
    "MAX_JSON_BYTES",
    "MAX_RECENT_EDGES",
    "MAX_RECENT_MESSAGES",
    "MAX_SCREENSHOTS",
    "MAX_SWARM_CACHE",
    "clear_subswarm_caches",
    "list_local_subswarms",
    "read_subswarm_for_cid",
]
