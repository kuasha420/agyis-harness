# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Subagent Liveness Inspection Engine (Issue #78, ADR-025, Issue #111).
Delegates transcript parsing, completion tail inspection, and parent-child lineage
discovery to `harness.trajectory.transcript_reader`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import errno
try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from harness.trajectory.lineage import read_conversation_lineage
from harness.trajectory.safety_classifier import inspect_safety_retry_tail_text
from harness.trajectory.transcript_reader import (
    extract_role_from_text,
    extract_spawned_subagents,
    find_transcript_path,
    is_conversation_completed,
    is_transcript_completed as _is_transcript_completed,
    load_transcript_steps,
)
from harness.utils.context import (
    get_active_brain_dir,
    get_active_conversation_id,
    parse_antigravity_source_metadata,
)

_GENERIC_ROLES = frozenset({"user", "assistant", "system", "tool", "model"})
TEAMWORK_IGNORED_DIRS: frozenset[str] = frozenset({"backups", "scratch"})
_MAX_LINEAGE_HOPS = 6
_PARENT_KEY_RE = re.compile(
    r'"(?:parent_conversation_id|parentConversationId|root_conversation_id|antigravity\.google/root_conversation_id)"\s*:\s*"([^"]+)"'
)


def get_app_data_dir(app_data_dir: Optional[Path] = None) -> Path:
    """Resolve the active Antigravity appDataDir (respects ANTIGRAVITY_APP_DATA_DIR)."""
    from harness.utils.context import get_active_app_data_dir

    return get_active_app_data_dir(app_data_dir, check_brain_env=False, fallback_cli=False)


def _climb_to_root_conversation_id(
    cid: str,
    app_data_dir: Optional[Path] = None,
    brain_dir: Optional[Path] = None,
    max_hops: int = _MAX_LINEAGE_HOPS,
) -> str:
    """Walks up parent_conversation_id lineage (bounded <= 6 hops) to return the root ancestor CID."""
    curr = cid.strip()
    if not curr:
        return curr
    seen: Set[str] = {curr}
    for _ in range(max_hops):
        parent_cid, _, _ = read_conversation_lineage(
            curr,
            app_data_dir=app_data_dir,
            brain_dir=brain_dir,
        )
        if not parent_cid:
            break
        parent_clean = parent_cid.strip()
        if not parent_clean or parent_clean in seen:
            break
        seen.add(parent_clean)
        curr = parent_clean
    return curr


def resolve_active_root_conversation_id(
    app_data_dir: Optional[Path] = None,
    brain_dir: Optional[Path] = None,
) -> Optional[str]:
    """
    Resolve active root conversation ID:
    1. Explicit env vars (ANTIGRAVITY_CONVERSATION_ID, CONVERSATION_ID, AGYIS_CONVERSATION_ID),
       walking up parent lineage (<= 6 hops) when pointing to a child subagent CID
    2. Exclusive flock probe on <appDataDir>/presence/*.lock (live language_server root sessions)
    3. Fallback to get_active_conversation_id() (with root lineage climb)
    """
    for env_key in ("ANTIGRAVITY_CONVERSATION_ID", "CONVERSATION_ID", "AGYIS_CONVERSATION_ID"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return _climb_to_root_conversation_id(val, app_data_dir=app_data_dir, brain_dir=brain_dir)

    meta = parse_antigravity_source_metadata()
    if meta.get("root_conversation_id"):
        return str(meta["root_conversation_id"]).strip()
    if meta.get("conversation_id"):
        return _climb_to_root_conversation_id(
            str(meta["conversation_id"]).strip(),
            app_data_dir=app_data_dir,
            brain_dir=brain_dir,
        )

    app_dir = get_app_data_dir(app_data_dir)
    presence_dir = app_dir / "presence"
    if fcntl is not None and presence_dir.is_dir():
        locked_cids: List[Tuple[float, str]] = []
        try:
            for lock_file in presence_dir.glob("*.lock"):
                if not lock_file.is_file():
                    continue
                fd = None
                try:
                    fd = os.open(str(lock_file), os.O_RDONLY)
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError as exc:
                    if exc.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                        b_sub = (brain_dir or (app_dir / "brain")) / lock_file.stem
                        mtime = b_sub.stat().st_mtime if b_sub.exists() else lock_file.stat().st_mtime
                        locked_cids.append((mtime, lock_file.stem))
                finally:
                    if fd is not None:
                        try:
                            os.close(fd)
                        except OSError:
                            pass
        except OSError:
            pass
        if locked_cids:
            locked_cids.sort(reverse=True)
            return _climb_to_root_conversation_id(
                locked_cids[0][1], app_data_dir=app_data_dir, brain_dir=brain_dir,
            )

    fallback_cid = get_active_conversation_id()
    if fallback_cid:
        return _climb_to_root_conversation_id(fallback_cid, app_data_dir=app_data_dir, brain_dir=brain_dir)
    return None


@dataclass(frozen=True)
class SubagentLivenessStatus:
    """Delegate subagent liveness and heartbeat status."""

    conversation_id: str
    role: str
    last_heartbeat_iso: Optional[str]
    heartbeat_age_seconds: float
    liveness_state: str  # "ACTIVE" | "STALE" | "PARKED" | "COMPLETED" | "DEAD"
    progress_file: Optional[str]
    is_parked: bool
    safety_retry_streak: int = 0
    safety_retries_remaining: Optional[int] = None
    safety_warning: bool = False


def _parse_iso_to_epoch(iso_str: str) -> Optional[float]:
    try:
        clean_str = iso_str.strip().rstrip("Z")
        dt = datetime.fromisoformat(iso_str.strip()) if ("+" in clean_str or clean_str.count("-") > 2) else datetime.fromisoformat(clean_str).replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (ValueError, TypeError, OverflowError):
        return None


def _format_epoch_to_iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _is_globally_parked(workspace: Path) -> Tuple[bool, Set[str]]:
    """Checks workspace pause gates and PARKED_STATE.md ledgers with 24h expiration TTL."""
    is_paused = False
    parked_ids: Set[str] = set()
    cutoff = time.time() - 86400

    for p in (workspace / ".agents" / "artifacts" / "pause_gate.json", workspace / ".agents" / "teamwork" / "pause_gate.json"):
        if p.is_file():
            try:
                if p.stat().st_mtime >= cutoff and json.loads(p.read_text(encoding="utf-8")).get("status") in ("paused", "pausing"):
                    is_paused = True
            except (OSError, json.JSONDecodeError, ValueError, TypeError):
                pass

    for p in (workspace / ".agents" / "artifacts" / "PARKED_STATE.md", workspace / ".agents" / "teamwork" / "PARKED_STATE.md"):
        if p.is_file():
            try:
                if p.stat().st_mtime < cutoff:
                    continue
                content = p.read_text(encoding="utf-8", errors="replace")
                if "PARKED" in content or "status: paused" in content.lower():
                    is_paused = True
                for line in content.splitlines():
                    if "PARKED" in line:
                        parked_ids.update(tok.strip() for tok in re.findall(r"([0-9a-fA-F\-]{8,36}|[a-zA-Z0-9_-]+(?:_[a-zA-Z0-9]+)+)", line))
            except (OSError, json.JSONDecodeError, ValueError, TypeError):
                pass
    return is_paused, parked_ids


def _collect_plan_item_tokens(item: Any, tokens: Set[str]) -> None:
    if isinstance(item, str) and item.strip():
        tokens.add(item.strip())
    elif isinstance(item, dict):
        for id_k in ("conversation_id", "conversationId", "id", "name", "agent_id", "worker_id"):
            val = item.get(id_k)
            if isinstance(val, str) and val.strip():
                tokens.add(val.strip())


def _extract_swarm_plan_tokens(b_dir: Path, active_conv_id: str) -> Set[str]:
    """Extracts worker/channel tokens from .system_generated/swarm/plan.json and channels/."""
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
                            _collect_plan_item_tokens(item, tokens)
                    elif isinstance(items, dict):
                        for dict_k, dict_v in items.items():
                            if isinstance(dict_k, str) and dict_k.strip():
                                tokens.add(dict_k.strip())
                            _collect_plan_item_tokens(dict_v, tokens)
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
                                _collect_plan_item_tokens(item, tokens)
                        else:
                            _collect_plan_item_tokens(ch_data, tokens)
                    except (OSError, json.JSONDecodeError, ValueError, TypeError):
                        pass
        except OSError:
            pass
    return tokens


def _discover_active_session_subagents(
    b_dir: Path,
    active_conv_id: str,
    app_data_dir: Optional[Path] = None,
) -> Set[str]:
    """Discovers child subagent IDs/roles from transcript, swarm plan.json, and conversation_summaries.db."""
    tokens: Set[str] = set()
    t_path, resolved_id = find_transcript_path(active_conv_id, brain_dir=b_dir)
    if t_path is not None:
        steps, _, _ = load_transcript_steps(t_path)
        spawned = extract_spawned_subagents(steps, parent_cid=resolved_id)
        tokens.update(spawned.keys())
        for role in spawned.values():
            if role and role.lower() not in _GENERIC_ROLES | {"subagent"}:
                tokens.add(role)
        # Parse native /swarm{action:"add"} calls
        for st in steps:
            if not isinstance(st, dict):
                continue
            raw_tcs = st.get("tool_calls") or st.get("toolCalls") or []
            if not isinstance(raw_tcs, list):
                continue
            for tc in raw_tcs:
                if not isinstance(tc, dict):
                    continue
                if str(tc.get("name", "")) in ("swarm", "swarm_manage"):
                    args = tc.get("args") or {}
                    if isinstance(args, dict) and args.get("action") == "add":
                        base_name = str(args.get("name", "")).strip()
                        if base_name:
                            tokens.add(base_name)
                        tasks = args.get("tasks")
                        n_val = args.get("n")
                        if isinstance(tasks, list) and base_name:
                            for idx in range(1, len(tasks) + 1):
                                tokens.add(f"{base_name}-{idx}")
                        elif isinstance(n_val, int) and n_val > 1 and base_name:
                            for idx in range(1, n_val + 1):
                                tokens.add(f"{base_name}-{idx}")

    tokens.update(_extract_swarm_plan_tokens(b_dir, active_conv_id))

    # Check <appDataDir>/conversation_summaries.db (read-only)
    app_dir = get_app_data_dir(app_data_dir)
    summaries_db = app_dir / "conversation_summaries.db"
    if summaries_db.is_file():
        try:
            from harness.utils.sqlite import open_readonly_sqlite

            conn = open_readonly_sqlite(summaries_db, timeout=0.5)
            try:
                cur = conn.execute(
                    "SELECT conversation_id, agent_name FROM conversation_summaries WHERE parent_conversation_id = ?",
                    (active_conv_id,),
                )
                for row in cur.fetchall():
                    if row and row[0]:
                        tokens.add(str(row[0]).strip())
                    if row and len(row) > 1 and row[1]:
                        tokens.add(str(row[1]).strip())
            finally:
                conn.close()
        except sqlite3.Error:
            pass

    return tokens


def _inspect_tail_chunk_and_safety(t_path: Path) -> Tuple[bool, bool, Dict[str, Any]]:
    """Reads the 64KB tail once for swarm/workflow state and safety classifier retry streak."""
    empty_safety: Dict[str, Any] = {
        "safety_retry_streak": 0,
        "safety_retries_remaining": None,
        "safety_warning": False,
        "last_error_step_index": None,
    }
    if not t_path.is_file():
        return False, False, empty_safety
    try:
        with open(t_path, "rb") as f:
            f.seek(0, os.SEEK_END)
            file_size = f.tell()
            if file_size == 0:
                return False, False, empty_safety
            offset = max(0, file_size - 65536)
            f.seek(offset, os.SEEK_SET)
            chunk = f.read().decode("utf-8", errors="replace")
    except OSError:
        return False, False, empty_safety

    lines = chunk.splitlines()
    if offset > 0 and len(lines) > 1:
        lines = lines[1:]
    safety_info = inspect_safety_retry_tail_text("\n".join(lines))

    tail_rev: List[Dict[str, Any]] = []
    for raw in reversed(lines):
        stripped = raw.strip("\x00 \t\r\n")
        if not stripped.startswith("{"):
            continue
        try:
            obj = json.loads(stripped)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj, dict):
            tail_rev.append(obj)
            if len(tail_rev) >= 10:
                break
    if not tail_rev:
        return False, False, safety_info

    tail = list(reversed(tail_rev))
    has_done_post = False
    last_tool_name = ""
    for st in tail:
        tcs = st.get("tool_calls") or st.get("toolCalls") or []
        if not isinstance(tcs, list):
            continue
        for tc in tcs:
            if not isinstance(tc, dict):
                continue
            t_name = str(tc.get("name", "")).strip()
            if not t_name:
                continue
            last_tool_name = t_name
            if t_name == "finish":
                return False, True, safety_info
            if t_name in ("post_message", "swarm_post_message"):
                args = tc.get("args") or {}
                txt = str(args.get("text", "") if isinstance(args, dict) else "").lower()
                if "[done]" in txt:
                    has_done_post = True

    if last_tool_name == "swarm_wait":
        return (False, True, safety_info) if has_done_post else (True, False, safety_info)
    return False, False, safety_info


def _is_swarm_or_workflow_tail_state(t_path: Path) -> Tuple[bool, bool]:
    """
    Returns (is_parked, is_completed) for v2.34.0 /swarm and run_workflow tails:
    - finish tool call -> (False, True) [COMPLETED]
    - post_message([done]) + swarm_wait -> (False, True) [COMPLETED]
    - swarm_wait (without [done]) -> (True, False) [PARKED]
    """
    parked, completed, _ = _inspect_tail_chunk_and_safety(t_path)
    return parked, completed


def _parse_transcript_header(t_path: Path, default_cid: str) -> Tuple[str, str, str]:
    """Extracts (conv_id, role, first_chunk) from the head of a JSONL transcript."""
    conv_id_str = default_cid
    role = "subagent"
    first_chunk = ""
    try:
        with open(t_path, "r", encoding="utf-8", errors="replace") as f:
            first_line = f.readline()
            if first_line:
                try:
                    obj1 = json.loads(first_line.strip())
                    if isinstance(obj1, dict):
                        conv_id_str = str(obj1.get("conversation_id") or obj1.get("conversationId") or conv_id_str)
                        r = str(obj1.get("role") or obj1.get("Role") or "").strip()
                        if r.lower() in _GENERIC_ROLES:
                            r = ""
                        role = r or extract_role_from_text(str(obj1.get("content") or "")) or role
                except (json.JSONDecodeError, ValueError, TypeError):
                    role = extract_role_from_text(first_line) or role
            first_chunk = first_line + (f.read(4096) if len(first_line) < 4096 else "")
    except OSError:
        pass
    return conv_id_str, role, first_chunk


def _classify_liveness_state(
    is_explicit_parked: bool,
    is_completed: bool,
    is_paused_global: bool,
    age_seconds: float,
    stale_threshold: int,
    dead_threshold: int,
) -> str:
    """Precedence: explicit PARKED -> COMPLETED -> global PARKED -> ACTIVE -> STALE -> DEAD."""
    if is_explicit_parked:
        return "PARKED"
    if is_completed:
        return "COMPLETED"
    if is_paused_global:
        return "PARKED"
    if age_seconds <= stale_threshold:
        return "ACTIVE"
    if age_seconds <= dead_threshold:
        return "STALE"
    return "DEAD"


def _scan_teamwork_progress(
    ws: Path,
    now: float,
    active_conv_id: Optional[str],
    active_child_tokens: Set[str],
    parked_tokens: Set[str],
    show_all: bool,
    is_custom_brain: bool,
    dead_threshold: int,
    app_data_dir: Optional[Path] = None,
) -> Dict[str, Tuple[float, str, Optional[str], bool, bool]]:
    teamwork_roots = [ws / ".agents" / "teamwork"]
    if not is_custom_brain:
        app_dir = get_app_data_dir(app_data_dir)
        teamwork_roots.append(app_dir / "teamwork")
    teamwork_map: Dict[str, Tuple[float, str, Optional[str], bool, bool]] = {}
    for teamwork_dir in teamwork_roots:
        if not teamwork_dir.is_dir():
            continue
        try:
            for folder in teamwork_dir.iterdir():
                if not folder.is_dir() or folder.name.startswith(".") or folder.name in TEAMWORK_IGNORED_DIRS:
                    continue
                prog_file = folder / "progress.md"
                if not prog_file.is_file():
                    continue
                epoch = prog_file.stat().st_mtime
                iso_str: Optional[str] = None
                is_parked = folder.name in parked_tokens
                is_completed = False
                content = ""
                try:
                    content = prog_file.read_text(encoding="utf-8", errors="replace")
                    if "PARKED" in content or "status: parked" in content.lower():
                        is_parked = True
                    in_prog = bool(re.search(r"^\s*[-*]?\s*Status:\s*IN[_ ]PROGRESS\b", content, re.I | re.M))
                    if not is_parked and not in_prog and re.search(r"^\s*[-*]?\s*Status:\s*(?:Complete|Completed|Done)\b", content, re.I | re.M):
                        is_completed = True
                    m_visit = re.search(r"Last visited:\s*([0-9T:\-\+Z\.]+)", content)
                    if m_visit:
                        parsed = _parse_iso_to_epoch(m_visit.group(1).strip())
                        if parsed is not None:
                            epoch, iso_str = parsed, m_visit.group(1).strip()
                except (OSError, ValueError):
                    pass

                age = max(0.0, round(now - epoch, 1))
                if active_conv_id and not show_all:
                    matches = folder.name in active_child_tokens or any(tok in folder.name for tok in active_child_tokens)
                    if not matches and content and active_conv_id in content:
                        matches = True
                        active_child_tokens.add(folder.name)
                    if not matches:
                        continue
                elif not show_all and not is_custom_brain and age > dead_threshold:
                    continue

                teamwork_map[folder.name] = (epoch, iso_str or _format_epoch_to_iso(epoch), str(prog_file), is_parked, is_completed)
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            pass
    return teamwork_map


def _collect_brain_entries(
    b_dir: Path,
    brain_dir: Optional[Path],
    active_conv_id: Optional[str],
    now: float,
    dead_threshold: int,
) -> List[Path]:
    """Collects candidate brain directories sorted by mtime when scanning live brain."""
    if not b_dir.is_dir():
        return []
    try:
        if brain_dir is not None:
            return [e for e in b_dir.iterdir() if e.is_dir() and not e.name.startswith(".")]
        raw = sorted(
            (e for e in os.scandir(b_dir) if e.is_dir() and not e.name.startswith(".")),
            key=lambda e: e.stat().st_mtime,
            reverse=True,
        )
        entries: List[Path] = []
        for entry in raw:
            if not active_conv_id and (now - entry.stat().st_mtime > max(14400, dead_threshold * 2)):
                break
            entries.append(Path(entry.path))
        return entries
    except OSError:
        return []


def _probe_single_brain_entry(
    item: Path,
    *,
    b_dir: Path,
    now: float,
    active_conv_id: Optional[str],
    active_child_tokens: Set[str],
    parked_tokens: Set[str],
    teamwork_map: Dict[str, Tuple[float, Optional[str], str, bool, bool]],
    show_all: bool,
    is_custom_brain: bool,
    is_paused_global: bool,
    stale_threshold: int,
    dead_threshold: int,
    seen_ids: Set[str],
) -> Optional[SubagentLivenessStatus]:
    """Evaluates a single brain directory entry for child subagent liveness."""
    t_path, _ = find_transcript_path(item, brain_dir=b_dir)
    if t_path is None:
        return None
    conv_id_str, role, first_chunk = _parse_transcript_header(t_path, item.name)
    last_ts = t_path.stat().st_mtime
    age = max(0.0, round(now - last_ts, 1))

    if active_conv_id and not show_all:
        if conv_id_str == active_conv_id or item.name == active_conv_id:
            return None
        is_child = conv_id_str in active_child_tokens or item.name in active_child_tokens
        if not is_child and first_chunk:
            m_parent = _PARENT_KEY_RE.search(first_chunk)
            if m_parent and m_parent.group(1) == active_conv_id:
                is_child = True
                active_child_tokens.update((conv_id_str, item.name))
        if not is_child:
            return None
        if not is_custom_brain and age > max(14400, dead_threshold * 2):
            return None
    elif not show_all and not is_custom_brain and age > dead_threshold:
        return None

    prog_path: Optional[str] = None
    iso_ts: Optional[str] = None
    is_exp_parked = conv_id_str in parked_tokens or role in parked_tokens
    is_tw_done = False
    for tw_k, (tw_ep, tw_iso, tw_p, tw_pk, tw_dn) in list(teamwork_map.items()):
        if tw_k in conv_id_str or conv_id_str in tw_k or tw_k.lower() in role.lower():
            if tw_ep > last_ts:
                last_ts, iso_ts = tw_ep, tw_iso
            prog_path = tw_p
            is_exp_parked = is_exp_parked or tw_pk
            is_tw_done = is_tw_done or tw_dn
            del teamwork_map[tw_k]
            break

    age = max(0.0, round(now - last_ts, 1))
    tail_parked, tail_completed, safety_info = _inspect_tail_chunk_and_safety(t_path)
    is_exp_parked = is_exp_parked or tail_parked
    is_comp = _is_transcript_completed(t_path) or is_tw_done or tail_completed
    state = _classify_liveness_state(is_exp_parked, is_comp, is_paused_global, age, stale_threshold, dead_threshold)
    seen_ids.update((conv_id_str, item.name))
    return SubagentLivenessStatus(
        conv_id_str,
        role,
        iso_ts or _format_epoch_to_iso(last_ts),
        age,
        state,
        prog_path,
        state == "PARKED",
        safety_retry_streak=int(safety_info.get("safety_retry_streak", 0)),
        safety_retries_remaining=safety_info.get("safety_retries_remaining"),
        safety_warning=bool(safety_info.get("safety_warning", False)),
    )


def _probe_fallback_active_session(
    entries: List[Path],
    *,
    b_dir: Path,
    active_conv_id: str,
    now: float,
    parked_tokens: Set[str],
    is_paused_global: bool,
    stale_threshold: int,
    dead_threshold: int,
) -> Optional[SubagentLivenessStatus]:
    """Returns fallback liveness entry for an explicit conv_id when no child subagents exist."""
    for item in entries:
        if item.name != active_conv_id:
            continue
        t_path, _ = find_transcript_path(item, brain_dir=b_dir)
        if t_path is None:
            break
        last_ts = t_path.stat().st_mtime
        _, role, _ = _parse_transcript_header(t_path, active_conv_id)
        age = max(0.0, round(now - last_ts, 1))
        state = _classify_liveness_state(
            active_conv_id in parked_tokens,
            _is_transcript_completed(t_path),
            is_paused_global,
            age,
            stale_threshold,
            dead_threshold,
        )
        return SubagentLivenessStatus(
            active_conv_id,
            role,
            _format_epoch_to_iso(last_ts),
            age,
            state,
            None,
            state == "PARKED",
        )
    return None


def probe_subagent_liveness(
    workspace_dir: Optional[Path] = None,
    brain_dir: Optional[Path] = None,
    conv_id: Optional[str] = None,
    show_all: bool = False,
    stale_threshold: int = 300,
    dead_threshold: int = 1800,
) -> List[SubagentLivenessStatus]:
    """Probe and classify liveness of delegate subagents cleanly under sub-second SLA."""
    ws = Path(workspace_dir) if workspace_dir else Path.cwd()
    is_paused_global, parked_tokens = _is_globally_parked(ws)
    now = time.time()

    b_dir = get_active_brain_dir(brain_dir)
    is_custom_brain = (brain_dir is not None) or (b_dir != Path.home() / ".gemini" / "antigravity" / "brain")
    if conv_id is not None and str(conv_id).strip():
        active_conv_id: Optional[str] = str(conv_id).strip()
    else:
        env_conv = resolve_active_root_conversation_id(brain_dir=b_dir)
        active_conv_id = env_conv if (env_conv and b_dir.is_dir() and (b_dir / env_conv).is_dir()) else None

    active_child_tokens = _discover_active_session_subagents(b_dir, active_conv_id) if (active_conv_id and not show_all) else set()
    teamwork_map = _scan_teamwork_progress(ws, now, active_conv_id, active_child_tokens, parked_tokens, show_all, is_custom_brain, dead_threshold)

    statuses: List[SubagentLivenessStatus] = []
    seen_ids: Set[str] = set()
    entries = _collect_brain_entries(b_dir, brain_dir, active_conv_id, now, dead_threshold)

    for item in entries:
        status = _probe_single_brain_entry(
            item,
            b_dir=b_dir,
            now=now,
            active_conv_id=active_conv_id,
            active_child_tokens=active_child_tokens,
            parked_tokens=parked_tokens,
            teamwork_map=teamwork_map,
            show_all=show_all,
            is_custom_brain=is_custom_brain,
            is_paused_global=is_paused_global,
            stale_threshold=stale_threshold,
            dead_threshold=dead_threshold,
            seen_ids=seen_ids,
        )
        if status is not None:
            statuses.append(status)

    for tw_name, (tw_ep, tw_iso, tw_p, tw_pk, tw_dn) in teamwork_map.items():
        if tw_name in seen_ids:
            continue
        age = max(0.0, round(now - tw_ep, 1))
        state = _classify_liveness_state(tw_pk or tw_name in parked_tokens, tw_dn, is_paused_global, age, stale_threshold, dead_threshold)
        seen_ids.add(tw_name)
        statuses.append(SubagentLivenessStatus(tw_name, tw_name, tw_iso, age, state, tw_p, state == "PARKED"))

    if not statuses and conv_id and active_conv_id:
        fallback_status = _probe_fallback_active_session(
            entries,
            b_dir=b_dir,
            active_conv_id=active_conv_id,
            now=now,
            parked_tokens=parked_tokens,
            is_paused_global=is_paused_global,
            stale_threshold=stale_threshold,
            dead_threshold=dead_threshold,
        )
        if fallback_status is not None:
            statuses.append(fallback_status)
    return statuses


__all__ = [
    "SubagentLivenessStatus",
    "TEAMWORK_IGNORED_DIRS",
    "_is_transcript_completed",
    "get_app_data_dir",
    "is_conversation_completed",
    "probe_subagent_liveness",
    "resolve_active_root_conversation_id",
]
