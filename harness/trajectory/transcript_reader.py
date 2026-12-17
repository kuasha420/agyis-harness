# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Canonical Streaming JSONL Transcript Reader & Subagent Lineage Resolver (ADR-035).

Single Source of Truth replacing duplicated transcript parsers across subagents,
liveness, checkpointing, pre-invocation hooks, and Trajectory HUD.
"""

from __future__ import annotations

from collections import OrderedDict
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from harness.trajectory.health import (
    SubagentContextStatus,
    TokenBreakdown,
    is_transcript_checkpoint_step,
)
from harness.trajectory.sqlite_reader import parse_step_timestamp
from harness.trajectory.subagent_spawns import (
    build_subagent_status,
    collect_candidate_subagent_ids,
    extract_spawned_subagents_impl,
    resolve_brain_dir_for_parent,
)
from harness.utils.context import get_brain_dir_candidates
from harness.utils.tokens import estimate_tokens

MAX_TRANSCRIPT_CACHE: int = 64
_TRANSCRIPT_CACHE: "OrderedDict[Tuple[str, int, int], Tuple[List[Dict[str, Any]], List[int], Dict[int, float]]]" = OrderedDict()


_ROLE_STOPWORDS = frozenset({
    "a", "an", "the", "now", "here", "this", "that", "these", "those",
    "it", "you", "we", "they", "one", "not", "only", "still", "already",
    "currently", "about", "operating", "independent", "executing",
    "working", "running", "waiting", "sleeping", "reading", "writing",
    "done", "finished", "ready", "free", "asked", "assigned", "expected",
    "supposed", "required", "allowed", "unable", "able", "responsible",
    "limited", "going", "looking", "trying", "using", "making", "doing",
})


def extract_role_from_text(text: str) -> Optional[str]:
    """Extracts subagent or agent persona role identifier from prompt prose."""
    if not text or not isinstance(text, str):
        return None
    if "continuing work" in text or "resuming work" in text:
        return None
    m_role_tag = re.search(r"\[(?:AGYIS|CROSSTALK)-ROLE:\s*([A-Za-z0-9_:\-]+)\]", text, re.IGNORECASE)
    if m_role_tag:
        return m_role_tag.group(1).strip()
    m_bracket = re.search(r"<([A-Za-z0-9_\s\-]+)\s*\([A-Za-z0-9_\s\-]+\)>", text)
    if m_bracket:
        return m_bracket.group(1).strip()
    m_stage = re.search(r"You are\s+(?:the\s+)?(Stage\s+\d+\s+[A-Za-z0-9_]+)", text)
    if m_stage:
        return m_stage.group(1).strip()
    m = re.search(r"You are\s+(?:a\s+|an\s+|the\s+)?['`\"]?([A-Za-z0-9_:]+(?:-[A-Za-z0-9_:]+)*)['`\"]?", text)
    if m:
        cand = m.group(1).strip()
        if cand.lower() not in _ROLE_STOPWORDS and len(cand) >= 2:
            return cand
    return None


def find_transcript_path(
    conv_id_or_path: Union[str, Path],
    brain_dir: Optional[Union[str, Path]] = None,
) -> Tuple[Optional[Path], str]:
    """Resolves (transcript_path, conversation_id) for either a path or conversation ID."""
    raw = str(conv_id_or_path or "").strip()
    if not raw:
        return None, "unknown"
    p = Path(raw)
    if p.is_file():
        cid = p.parent.name
        if ".system_generated" in p.parts:
            idx = p.parts.index(".system_generated")
            if idx > 0:
                cid = p.parts[idx - 1]
        return p, cid

    if p.is_dir():
        convo_dirs = [p]
        cid = p.name
    else:
        convo_dirs = [b_dir / raw for b_dir in get_brain_dir_candidates(brain_dir)]
        cid = Path(raw).name
    for convo_dir in convo_dirs:
        for rel in (
            convo_dir / ".system_generated" / "logs" / "transcript_full.jsonl",
            convo_dir / "transcript_full.jsonl",
            convo_dir / ".system_generated" / "logs" / "transcript.jsonl",
            convo_dir / "transcript.jsonl",
        ):
            if rel.is_file():
                return rel, cid
    return None, cid


def load_transcript_steps(
    transcript_path: Path,
) -> Tuple[List[Dict[str, Any]], List[int], Dict[int, float]]:
    """
    Parses transcript JSONL with a bounded stat-keyed LRU cache.
    Returns (ordered_steps, raw_line_sizes, {step_index: unix_ts}).
    """
    try:
        st = transcript_path.stat()
    except OSError:
        return [], [], {}

    cache_key = (str(transcript_path), int(st.st_mtime_ns), int(st.st_size))
    cached = _TRANSCRIPT_CACHE.get(cache_key)
    if cached is not None:
        _TRANSCRIPT_CACHE.move_to_end(cache_key)
        return cached

    steps: List[Dict[str, Any]] = []
    sizes: List[int] = []
    ts_map: Dict[int, float] = {}
    try:
        with open(transcript_path, "rb") as f:
            for idx, raw_line in enumerate(f):
                stripped = raw_line.strip()
                if not stripped:
                    continue
                try:
                    obj = json.loads(stripped.decode("utf-8", errors="replace"))
                except (json.JSONDecodeError, ValueError):
                    continue
                if not isinstance(obj, dict):
                    continue
                s_idx = int(obj.get("step_index", idx) if isinstance(obj.get("step_index"), (int, float)) else idx)
                ts_val = parse_step_timestamp(obj.get("created_at") or obj.get("timestamp"))
                if ts_val is not None:
                    ts_map[s_idx] = ts_val
                steps.append(obj)
                sizes.append(len(stripped))
    except OSError:
        return [], [], {}

    result = (steps, sizes, ts_map)
    if len(_TRANSCRIPT_CACHE) >= MAX_TRANSCRIPT_CACHE:
        _TRANSCRIPT_CACHE.popitem(last=False)
    _TRANSCRIPT_CACHE[cache_key] = result
    return result


def is_transcript_completed(transcript_path: Path) -> bool:
    """O(1) tail reader detecting completed PLANNER_RESPONSE or fatal error markers."""
    if not transcript_path.is_file():
        return False
    try:
        with open(transcript_path, "rb") as f:
            f.seek(0, os.SEEK_END)
            file_size = f.tell()
            if file_size == 0:
                return False
            f.seek(max(0, file_size - 65536), os.SEEK_SET)
            chunk = f.read().decode("utf-8", errors="replace")
    except OSError:
        return False

    saw_generic_tail = False
    for raw_line in reversed(chunk.splitlines()):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(obj, dict):
            continue
        obj_type = obj.get("type")
        if obj_type == "EPHEMERAL_MESSAGE":
            continue
        if obj_type == "SYSTEM_MESSAGE":
            content_str = str(obj.get("content") or "")
            if any(k in content_str for k in ("RESOURCE_EXHAUSTED", "stopped", "killed", "failed", "execution error")):
                return True
            continue
        if obj_type == "GENERIC":
            saw_generic_tail = True
            continue
        if obj_type == "PLANNER_RESPONSE":
            tcs = obj.get("tool_calls") or obj.get("toolCalls") or []
            tc_names = {
                str(tc.get("name") or "")
                for tc in (tcs if isinstance(tcs, list) else [])
                if isinstance(tc, dict)
            }
            if tc_names & {"swarm_wait", "finish"}:
                return True
            if saw_generic_tail:
                return False
            return obj.get("status") == "DONE" and not tcs
        return False
    return False


def is_conversation_completed(conv_id: str, brain_dir: Optional[Path] = None) -> bool:
    """Returns True if the target conversation transcript ended cleanly."""
    t_path, _ = find_transcript_path(conv_id, brain_dir=brain_dir)
    return is_transcript_completed(t_path) if t_path is not None else False


def extract_spawned_subagents(steps: List[Dict[str, Any]], parent_cid: str = "") -> Dict[str, str]:
    """
    Extracts {child_conversation_id: role} strictly from actual spawn tool calls and chronological outputs.
    Eliminates escaped-quote regex failures and send_message reply misattributions (#173).
    """
    return extract_spawned_subagents_impl(steps, parent_cid=parent_cid)


def _query_conversation_summaries_children(
    app_data_dir: Path,
    parent_cid: str,
) -> Dict[str, Dict[str, Any]]:
    """Queries conversation_summaries.db (?mode=ro) for swarm/subagent children of parent_cid."""
    db_path = app_data_dir / "conversation_summaries.db"
    if not db_path.is_file():
        return {}
    result: Dict[str, Dict[str, Any]] = {}
    conn: Optional[sqlite3.Connection] = None
    try:
        from harness.utils.sqlite import open_readonly_sqlite

        conn = open_readonly_sqlite(db_path, timeout=0.5)
        rows = conn.execute(
            "SELECT conversation_id, agent_name, nesting_depth, not_fully_idle, killed "
            "FROM conversation_summaries WHERE parent_conversation_id = ?",
            (parent_cid,),
        ).fetchall()
        for cid, agent_name, depth, not_fully_idle, killed in rows:
            if cid:
                result[str(cid).strip()] = {
                    "agent_name": str(agent_name or "").strip(),
                    "nesting_depth": int(depth or 0),
                    "not_fully_idle": bool(not_fully_idle),
                    "killed": bool(killed),
                }
    except (sqlite3.Error, OSError):
        return {}
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    return result


def _query_conversation_summary_parent(
    app_data_dir: Path,
    cid: str,
) -> Tuple[Optional[str], Optional[str]]:
    """Queries conversation_summaries.db (?mode=ro) for (parent_conversation_id, agent_name) of cid."""
    db_path = app_data_dir / "conversation_summaries.db"
    if not db_path.is_file() or not cid:
        return None, None
    conn: Optional[sqlite3.Connection] = None
    try:
        from harness.utils.sqlite import open_readonly_sqlite

        conn = open_readonly_sqlite(db_path, timeout=0.5)
        row = conn.execute(
            "SELECT parent_conversation_id, agent_name FROM conversation_summaries WHERE conversation_id = ?",
            (cid,),
        ).fetchone()
        if row and row[0]:
            pid = str(row[0]).strip()
            role = str(row[1] or "").strip() or None
            return pid, role
    except (sqlite3.Error, OSError):
        return None, None
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    return None, None


def _load_swarm_plan_tasks(parent_dir: Path) -> Dict[str, str]:
    """Reads .system_generated/swarm/plan.json tasks mapping {agent_name: task_desc}."""
    plan_path = parent_dir / ".system_generated" / "swarm" / "plan.json"
    if not plan_path.is_file():
        return {}
    try:
        data = json.loads(plan_path.read_text(encoding="utf-8", errors="replace"))
        if isinstance(data, dict) and isinstance(data.get("tasks"), dict):
            return {str(k): str(v) for k, v in data["tasks"].items() if k}
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return {}


def _load_meta_parent(
    convo_dir: Path,
    cutoff: Optional[float] = None,
    *,
    check_summaries_db: bool = True,
) -> Tuple[Optional[str], Optional[str]]:
    """Reads optional (parent_id, role) from session metadata, transcript header, or conversation_summaries.db."""
    for name in ("meta.json", "metadata.json", "session_meta.json", ".metadata"):
        mp = convo_dir / name
        if not mp.is_file():
            continue
        try:
            st = mp.stat()
            if cutoff is not None and st.st_mtime < cutoff:
                continue
            data = json.loads(mp.read_text(encoding="utf-8", errors="replace")[:16384])
            if isinstance(data, dict):
                pid = data.get("parent_conversation_id") or data.get("parentConversationId") or data.get("parentId") or data.get("parent_id")
                role = data.get("role")
                if pid:
                    return str(pid).strip(), (str(role).strip() if role else None)
        except (OSError, json.JSONDecodeError, ValueError):
            pass

    for t_cand in (
        convo_dir / ".system_generated" / "logs" / "transcript.jsonl",
        convo_dir / "transcript.jsonl",
    ):
        if not t_cand.is_file():
            continue
        try:
            if cutoff is not None and t_cand.stat().st_mtime < cutoff:
                continue
            with open(t_cand, "r", encoding="utf-8", errors="replace") as f:
                first_line = f.readline(65536).strip()
            if first_line.startswith("{"):
                obj = json.loads(first_line)
                if isinstance(obj, dict):
                    meta = obj.get("_meta") if isinstance(obj.get("_meta"), dict) else {}
                    pid = (
                        obj.get("parent_conversation_id")
                        or obj.get("parentConversationId")
                        or meta.get("antigravity.google/root_conversation_id")
                        or obj.get("root_conversation_id")
                    )
                    if pid:
                        return str(pid).strip(), extract_role_from_text(str(obj.get("content") or ""))
        except (OSError, json.JSONDecodeError, ValueError):
            pass
    if check_summaries_db:
        return _query_conversation_summary_parent(convo_dir.parent.parent, convo_dir.name)
    return None, None


def build_measured_breakdown(
    steps: List[Dict[str, Any]],
    total_tokens: int,
    system_prompt_tokens: int = 0,
    tool_defs_tokens: int = 0,
) -> TokenBreakdown:
    """
    Computes measured per-checkpoint token buckets plus honest `unattributed` remainder.
    Never applies synthetic 40/60 system/tool percentages or dumps unattributed gaps into `model`.
    """
    user_t = model_t = thought_t = tool_t = cp_t = sys_t = 0
    for s in steps:
        stype = str(s.get("type") or "").upper()
        content = str(s.get("content") or "")
        thinking = str(s.get("thinking") or "")
        explicit_step_tok = int(
            s.get("tokens")
            or s.get("token_count")
            or (int(s.get("input_tokens") or 0) + int(s.get("cache_read_tokens") or 0))
            or 0
        )

        if thinking:
            t_tok = estimate_tokens(thinking)
            thought_t += t_tok
        else:
            t_tok = 0

        if is_transcript_checkpoint_step(s):
            cp_t += explicit_step_tok or estimate_tokens(content)
        elif stype == "USER_INPUT":
            user_t += explicit_step_tok or estimate_tokens(content)
        elif stype in ("SYSTEM", "SYSTEM_MESSAGE", "EPHEMERAL_MESSAGE"):
            sys_t += explicit_step_tok or estimate_tokens(content)
        elif stype in ("PLANNER_RESPONSE", "MODEL_OUTPUT"):
            has_tools = bool(s.get("tool_calls") or s.get("toolCalls"))
            if has_tools:
                tool_t += estimate_tokens(json.dumps(s.get("tool_calls") or s.get("toolCalls")))
            body_tok = max(0, (explicit_step_tok - t_tok) if explicit_step_tok > 0 else estimate_tokens(content))
            model_t += body_tok
        else:
            tool_t += explicit_step_tok or estimate_tokens(content)

    effective_sys = max(sys_t, int(system_prompt_tokens or 0))
    effective_tool_defs = int(tool_defs_tokens or 0)
    measured = user_t + model_t + thought_t + tool_t + cp_t + effective_sys + effective_tool_defs
    if total_tokens <= 0:
        unattributed = 0
    else:
        unattributed = max(0, int(total_tokens) - measured)

    return TokenBreakdown(
        user=user_t,
        model=model_t,
        thought=thought_t,
        tool=tool_t,
        tool_defs=effective_tool_defs,
        checkpoint=cp_t,
        system=effective_sys,
        unattributed=unattributed,
    )


def discover_active_subagents(
    parent_cid: Optional[str] = None,
    brain_dir: Optional[Union[str, Path]] = None,
    db_dir: Optional[Path] = None,
    max_age_hours: float = 4.0,
    include_completed: bool = False,
) -> List[SubagentContextStatus]:
    """
    Discovers live subagent sessions scoped strictly to parent_cid.
    When parent_cid is None, returns [] to prevent cross-session contamination.
    """
    if not parent_cid or not str(parent_cid).strip():
        return []

    norm_parent = str(parent_cid).strip()
    b_dir = resolve_brain_dir_for_parent(norm_parent, brain_dir=brain_dir)
    if b_dir is None:
        return []

    parent_t_path, _ = find_transcript_path(norm_parent, brain_dir=b_dir)
    spawned_map: Dict[str, str] = {}
    if parent_t_path is not None:
        p_steps, _, _ = load_transcript_steps(parent_t_path)
        spawned_map = extract_spawned_subagents(p_steps, parent_cid=norm_parent)

    summary_children = _query_conversation_summaries_children(b_dir.parent, norm_parent)
    swarm_plan_tasks = _load_swarm_plan_tasks(b_dir / norm_parent)
    cutoff = time.time() - (max_age_hours * 3600.0)
    candidate_ids = collect_candidate_subagent_ids(
        b_dir, norm_parent, spawned_map, summary_children, cutoff, include_completed, _load_meta_parent,
    )

    statuses: List[SubagentContextStatus] = []
    for cid in sorted(candidate_ids):
        status = build_subagent_status(
            cid, norm_parent, b_dir, db_dir, cutoff, include_completed,
            spawned_map, summary_children, swarm_plan_tasks,
            find_transcript_fn=find_transcript_path,
            is_completed_fn=is_transcript_completed,
            load_steps_fn=load_transcript_steps,
            load_meta_parent_fn=_load_meta_parent,
            extract_role_fn=extract_role_from_text,
        )
        if status is not None:
            statuses.append(status)

    statuses.sort(key=lambda s: s.last_updated or "", reverse=True)
    return statuses
