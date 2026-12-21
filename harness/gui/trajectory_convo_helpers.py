# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Conversation discovery and transcript metadata extraction helpers for Trajectory HUD.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Dict, List, Optional, Set, Tuple

from harness.trajectory.transcript_reader import _load_meta_parent, find_transcript_path
from harness.utils.context import get_active_brain_dir
from harness.utils.sqlite import open_readonly_sqlite

__all__ = [
    "_extract_conversation_summary",
    "_load_conversation_summaries_meta",
    "_load_swarm_plan_tasks",
    "_scan_transcript_parent_id",
    "get_recent_conversations",
]

_MAX_TITLE_LEN = 64
_SQL_IN_CHUNK = 500
_SWARM_NAME_RE = re.compile(r"^(?:monitor|w\d+-[a-z0-9][a-z0-9_-]*)$", re.IGNORECASE)
_USER_REQ_RE = re.compile(r"<USER_REQUEST>(.*?)(?:</USER_REQUEST>|$)", re.DOTALL)
_ROLE_TAG_RE = re.compile(r"\[AGYIS-ROLE:\s*[^\]]+\]\s*", re.IGNORECASE)


def _clean_title_text(raw: str, max_len: int = _MAX_TITLE_LEN) -> str:
    """Strips USER_REQUEST/AGYIS-ROLE wrappers, keeps first non-empty line, and bounds length."""
    if not raw:
        return ""
    m = _USER_REQ_RE.search(raw)
    body = _ROLE_TAG_RE.sub("", m.group(1) if m else raw)
    lines = (" ".join(ln.split()) for ln in body.splitlines())
    text = next((ln for ln in lines if ln), "")
    if not text or len(text) <= max_len:
        return text
    return text[:max_len] if max_len <= 3 else text[: max_len - 3].rstrip() + "..."


def _load_conversation_summaries_meta(base_brain: Path, cids: List[str]) -> Dict[str, Dict[str, Any]]:
    """Batch-loads canonical titles/roles from `<base_brain.parent>/conversation_summaries.db` (fail-open, RO)."""
    db_path = base_brain.parent / "conversation_summaries.db"
    if not cids or not db_path.is_file():
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = open_readonly_sqlite(db_path, timeout=0.5, row_factory=False)
        for start in range(0, len(cids), _SQL_IN_CHUNK):
            chunk = cids[start : start + _SQL_IN_CHUNK]
            ph = ",".join("?" for _ in chunk)
            sql = (
                "SELECT conversation_id, title, agent_name, parent_conversation_id, "
                f"nesting_depth, step_count, status FROM conversation_summaries WHERE conversation_id IN ({ph})"
            )
            for row in conn.execute(sql, chunk).fetchall():
                cid = str(row[0] or "").strip()
                if cid:
                    out[cid] = {
                        "title": str(row[1] or "").strip(), "agent_name": str(row[2] or "").strip(),
                        "parent_conversation_id": str(row[3] or "").strip(), "nesting_depth": int(row[4] or 0),
                        "step_count": int(row[5] or 0), "status": str(row[6] or "").strip(),
                    }
    except (sqlite3.Error, OSError, ValueError):
        return out
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    return out


def _load_swarm_plan_tasks(base_brain: Path, parent_ids: Set[str]) -> Dict[str, Dict[str, Dict[str, str]]]:
    """Loads `<base_brain>/<pid>/.system_generated/swarm/{members.json,plan.json}` per parent (fail-open)."""
    result: Dict[str, Dict[str, Dict[str, str]]] = {}
    for pid in parent_ids:
        if not pid or "/" in pid or "\\" in pid or ".." in pid:
            continue
        swarm_dir = base_brain / pid / ".system_generated" / "swarm"
        if not swarm_dir.is_dir():
            continue
        by_cid: Dict[str, Dict[str, str]] = {}
        by_name: Dict[str, Dict[str, str]] = {}
        tasks_map: Dict[str, str] = {}
        plan_path = swarm_dir / "plan.json"
        if plan_path.is_file() and not plan_path.is_symlink():
            try:
                pdata = json.loads(plan_path.read_text(encoding="utf-8", errors="replace"))
                raw_tasks = pdata.get("tasks") if isinstance(pdata, dict) else None
                if isinstance(raw_tasks, dict):
                    for rname, tdesc in raw_tasks.items():
                        name = str(rname or "").strip()
                        if name:
                            task_line = str(tdesc or "").strip()
                            tasks_map[name] = task_line
                            by_name[name] = {"roster_name": name, "task": task_line}
            except (OSError, json.JSONDecodeError, ValueError):
                pass
        members_path = swarm_dir / "members.json"
        if members_path.is_file() and not members_path.is_symlink():
            try:
                mdata = json.loads(members_path.read_text(encoding="utf-8", errors="replace"))
                raw_members = mdata.get("members") if isinstance(mdata, dict) else None
                if isinstance(raw_members, dict):
                    for rname, minfo in raw_members.items():
                        name = str(rname or "").strip()
                        if not name or not isinstance(minfo, dict) or str(minfo.get("role") or "").strip().lower() == "coordinator":
                            continue
                        entry = {"roster_name": name, "task": tasks_map.get(name, "")}
                        by_name.setdefault(name, entry)
                        w_cid = str(minfo.get("conversation_id") or "").strip()
                        if w_cid:
                            by_cid[w_cid] = entry
            except (OSError, json.JSONDecodeError, ValueError):
                pass
        if by_cid or by_name:
            result[pid] = {"by_cid": by_cid, "by_name": by_name}
    return result


def _read_pinned_role_name(convo_dir: Path) -> str:
    cid = convo_dir.name
    if not cid or "/" in cid or "\\" in cid or ".." in cid:
        return ""
    role_file = convo_dir / ".agyis" / f"role_state_{cid}.json"
    if not role_file.is_file() or role_file.is_symlink():
        return ""
    try:
        rdata = json.loads(role_file.read_text(encoding="utf-8", errors="replace"))
        if isinstance(rdata, dict):
            raw_role = rdata.get("pinned_role") or rdata.get("role")
            return raw_role.strip() if isinstance(raw_role, str) else ""
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return ""


def _combine_label_detail(label: str, detail: str) -> str:
    if label and detail:
        if detail.lower().startswith(f"{label.lower()}:"):
            return _clean_title_text(detail, _MAX_TITLE_LEN)
        return f"{label}: {_clean_title_text(detail, max(20, _MAX_TITLE_LEN - len(label) - 2))}"
    return label or detail


def _scan_transcript_parent_id(transcript_path: Path) -> Optional[str]:
    """Scans initial lines of transcript for parent conversation ID metadata (DEF-BB-045)."""
    if not transcript_path.is_file():
        return None
    try:
        with open(transcript_path, "r", encoding="utf-8", errors="replace") as f:
            for _ in range(5):
                line = f.readline(16384).strip()
                if not line:
                    break
                if line.startswith("{"):
                    try:
                        obj = json.loads(line)
                        if isinstance(obj, dict):
                            meta = obj.get("_meta") if isinstance(obj.get("_meta"), dict) else {}
                            found_pid = (
                                obj.get("parent_conversation_id")
                                or obj.get("parentConversationId")
                                or obj.get("parentId")
                                or obj.get("parent_id")
                                or meta.get("antigravity.google/root_conversation_id")
                                or obj.get("root_conversation_id")
                            )
                            if found_pid:
                                return str(found_pid).strip()
                    except json.JSONDecodeError:
                        pass
    except OSError:
        pass
    return None


def _extract_conversation_summary(convo_dir: Path, transcript_path: Path) -> str:
    """Extracts a short human-readable summary for a conversation."""
    meta_path = convo_dir / "meta.json"
    if meta_path.is_file():
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8", errors="replace"))
            summary = _clean_title_text(str(data.get("summary") or data.get("title") or ""))
            if summary:
                return summary
        except (json.JSONDecodeError, OSError, ValueError, KeyError):
            pass
    if transcript_path.is_file():
        try:
            with open(transcript_path, "r", encoding="utf-8", errors="replace") as f:
                for idx, line in enumerate(f):
                    if idx >= 120:
                        break
                    if not line.strip():
                        continue
                    try:
                        s = json.loads(line)
                        if (s.get("type") == "USER_INPUT" or "user" in str(s.get("source") or s.get("role") or "").lower()) and s.get("content"):
                            clean = _clean_title_text(str(s["content"]))
                            if clean:
                                return clean
                    except (json.JSONDecodeError, ValueError, KeyError):
                        continue
        except OSError:
            pass
    return f"Session {convo_dir.name[:8]}"


def _classify_and_title(
    convo_dir: Path,
    t_log: Path,
    db_row: Dict[str, Any],
    pid: Optional[str],
    swarm_info: Dict[str, Dict[str, Dict[str, str]]],
) -> Tuple[str, str, str, str]:
    """Returns `(kind, agent_name, raw_title, display_title)` for one conversation."""
    cid = convo_dir.name
    agent_name = str(db_row.get("agent_name") or "").strip()
    db_title = _clean_title_text(str(db_row.get("title") or ""))
    nesting_depth = int(db_row.get("nesting_depth") or 0)
    sw_entry: Optional[Dict[str, str]] = None
    if pid and pid in swarm_info:
        p_sw = swarm_info[pid]
        sw_entry = p_sw["by_cid"].get(cid) or (p_sw["by_name"].get(agent_name) if agent_name else None)

    if pid:
        if sw_entry or (agent_name and _SWARM_NAME_RE.match(agent_name)):
            kind = "swarm"
        else:
            kind = "subagent"
    elif nesting_depth > 0:
        kind = "subagent"
    else:
        kind = "root"

    fallback_id = f"Session {cid[:8]}"
    resolved_agent = agent_name or (sw_entry["roster_name"] if sw_entry else "")

    if kind == "root":
        raw_title = db_title or _extract_conversation_summary(convo_dir, t_log)
        prefix = "[Root]"
    elif kind == "swarm":
        task_snip = _clean_title_text(sw_entry["task"]) if sw_entry else ""
        detail = task_snip or db_title
        if not detail:
            extracted = _extract_conversation_summary(convo_dir, t_log)
            detail = "" if extracted == fallback_id else extracted
        raw_title = _combine_label_detail(resolved_agent, detail) or fallback_id
        prefix = "[Swarm]"
    else:
        label = resolved_agent or _read_pinned_role_name(convo_dir)
        detail = db_title
        if not detail:
            extracted = _extract_conversation_summary(convo_dir, t_log)
            detail = "" if extracted == fallback_id else extracted
        raw_title = _combine_label_detail(label, detail) or fallback_id
        prefix = "[Subagent]"

    return kind, resolved_agent, raw_title, f"{prefix} {raw_title}"


def get_recent_conversations(brain_dir: Optional[Path] = None, limit: Optional[int] = 100) -> List[Dict[str, Any]]:
    """Discovers recent Antigravity conversations sorted by modification time (DEF-BB-041 / DEF-BB-045)."""
    base_brain = get_active_brain_dir(brain_dir)
    if not base_brain.is_dir():
        return []

    # Stat and sort by mtime BEFORE reading summaries or transcript headers (PSL-INV-008)
    candidates: List[Tuple[float, Path, Path]] = []
    for d in base_brain.iterdir():
        if d.is_dir() and d.name != ".system_generated":
            t_log, _ = find_transcript_path(d)
            if t_log and t_log.is_file():
                try:
                    candidates.append((t_log.stat().st_mtime, d, t_log))
                except OSError:
                    continue

    candidates.sort(key=lambda entry: entry[0], reverse=True)
    if limit is not None:
        candidates = candidates[: max(0, limit)]

    cids = [d.name for _, d, _ in candidates]
    db_meta = _load_conversation_summaries_meta(base_brain, cids)

    resolved: List[Tuple[float, Path, Path, Dict[str, Any], Optional[str]]] = []
    parent_ids: Set[str] = set()
    for mtime, d, t_log in candidates:
        try:
            db_row = db_meta.get(d.name) or {}
            pid, _ = _load_meta_parent(d)
            if not pid:
                pid = str(db_row.get("parent_conversation_id") or "").strip() or None
            if not pid:
                pid = _scan_transcript_parent_id(t_log)
            if pid:
                parent_ids.add(pid)
            resolved.append((mtime, d, t_log, db_row, pid))
        except OSError:
            continue

    swarm_info = _load_swarm_plan_tasks(base_brain, parent_ids) if parent_ids else {}

    conversations: List[Dict[str, Any]] = []
    for mtime, d, t_log, db_row, pid in resolved:
        try:
            kind, agent_name, raw_title, display_title = _classify_and_title(d, t_log, db_row, pid, swarm_info)
            item: Dict[str, Any] = {
                "id": d.name,
                "title": raw_title,
                "display_title": display_title,
                "summary": display_title,
                "kind": kind,
                "agent_name": agent_name,
                "mtime": mtime,
            }
            if db_row.get("step_count"):
                item["step_count"] = int(db_row["step_count"])
            if pid:
                item["parent_id"] = pid
                item["parentConversationId"] = pid
            conversations.append(item)
        except OSError:
            continue

    return conversations
