# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Read-Only Native Antigravity Subagent Lineage Resolver (ADR-035 / Wave 1.2).

Single Source of Truth querying `conversation_summaries.db` (?mode=ro) with
WAL-lag fallback across session metadata, early transcript headers, and parent
`extract_spawned_subagents` while strictly isolating hermetic test environments.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from harness.trajectory.sqlite_reader import normalize_cid
from harness.trajectory.sqlite_step_parser import _is_sdk_injection_text
from harness.trajectory.transcript_reader import (
    extract_role_from_text,
    extract_spawned_subagents,
    find_transcript_path,
)
from harness.utils.context import get_app_data_dir_candidates, is_in_live_home_gemini, is_in_temp_dir

_EPHEMERAL_CIDS: frozenset[str] = frozenset({"", "default", "test", "conv_test"})
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_MESSAGE_SENDER_RE = re.compile(r"\[Message\][^\n]*?\bsender=([A-Za-z0-9][A-Za-z0-9_\-]{3,63})")


def _resolve_lineage_dirs(
    cid: str,
    *,
    app_data_dir: Optional[Union[Path, str]] = None,
    brain_dir: Optional[Union[Path, str]] = None,
    db_dir: Optional[Union[Path, str]] = None,
) -> Tuple[List[Path], List[Path]]:
    """Resolves deduplicated (app_data_dirs, brain_dirs) enforcing strict host-DB isolation."""
    if not cid:
        return [], []

    has_explicit = any(v is not None and str(v).strip() for v in (app_data_dir, brain_dir, db_dir))
    if not has_explicit and (cid in _EPHEMERAL_CIDS or cid.startswith("test-")):
        return [], []

    app_dirs: List[Path] = []
    brain_dirs: List[Path] = []

    def _add_app(p: Path) -> None:
        if p not in app_dirs:
            app_dirs.append(p)
        b = p / "brain"
        if b not in brain_dirs:
            brain_dirs.append(b)

    def _add_brain(p: Path) -> None:
        if p not in brain_dirs:
            brain_dirs.append(p)
        if p.parent not in app_dirs:
            app_dirs.append(p.parent)

    if has_explicit:
        if app_data_dir is not None and str(app_data_dir).strip():
            _add_app(Path(os.path.expanduser(str(app_data_dir).strip())))
        if brain_dir is not None and str(brain_dir).strip():
            _add_brain(Path(os.path.expanduser(str(brain_dir).strip())))
        if db_dir is not None and str(db_dir).strip():
            _add_app(Path(os.path.expanduser(str(db_dir).strip())).parent)
        return app_dirs, brain_dirs

    agyis_app = (os.environ.get("AGYIS_APP_DATA_DIR") or "").strip()
    agyis_brain = (os.environ.get("AGYIS_BRAIN_DIR") or "").strip()
    if agyis_app or agyis_brain:
        if agyis_app:
            _add_app(Path(os.path.expanduser(agyis_app)))
        if agyis_brain:
            _add_brain(Path(os.path.expanduser(agyis_brain)))
        return app_dirs, brain_dirs

    state_env = (os.environ.get("AGYIS_HARNESS_STATE_DIR") or "").strip()
    state_temp = is_in_temp_dir(Path(os.path.expanduser(state_env))) if state_env else False
    cwd_temp = is_in_temp_dir(Path.cwd())
    is_non_test_uuid = bool(
        _UUID_RE.match(cid)
        and len(set(cid.replace("-", "").lower())) > 2
        and not cid.lower().startswith(("00000000-", "deadbeef-"))
    )
    isolated = state_temp or cwd_temp or (bool(state_env) and not is_non_test_uuid)

    ag_app = (os.environ.get("ANTIGRAVITY_APP_DATA_DIR") or "").strip()
    ag_brain = (os.environ.get("ANTIGRAVITY_BRAIN_DIR") or "").strip()
    if ag_app:
        p = Path(os.path.expanduser(ag_app))
        if not (isolated and is_in_live_home_gemini(p)):
            _add_app(p)
    if ag_brain:
        p = Path(os.path.expanduser(ag_brain))
        if not (isolated and is_in_live_home_gemini(p)):
            _add_brain(p)
    if app_dirs or brain_dirs:
        return app_dirs, brain_dirs

    if isolated or not is_non_test_uuid:
        return [], []

    for cand in get_app_data_dir_candidates():
        _add_app(cand)
    return app_dirs, brain_dirs


def _query_summaries_db_lineage(
    app_dirs: List[Path],
    cid: str,
    timeout: float,
) -> Tuple[Optional[str], Optional[str], int, bool]:
    """Queries conversation_summaries.db read-only for (parent_cid, agent_name, depth, row_found)."""
    eff_timeout = min(float(timeout), 0.5) if (timeout is not None and float(timeout) > 0) else 0.5
    for app_dir in app_dirs:
        db_path = app_dir / "conversation_summaries.db"
        if not db_path.is_file():
            continue
        conn: Optional[sqlite3.Connection] = None
        try:
            from harness.utils.sqlite import open_readonly_sqlite

            conn = open_readonly_sqlite(db_path, timeout=eff_timeout)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(conversation_summaries)").fetchall()}
            parent_cid: Optional[str] = None
            agent_name: Optional[str] = None
            depth = 0
            row_found = False
            if "conversation_id" in cols and "parent_conversation_id" in cols:
                agent_expr = "agent_name" if "agent_name" in cols else "NULL"
                depth_expr = "nesting_depth" if "nesting_depth" in cols else "NULL"
                row = conn.execute(
                    f"SELECT parent_conversation_id, {agent_expr}, {depth_expr} "
                    "FROM conversation_summaries WHERE conversation_id = ?",
                    (cid,),
                ).fetchone()
                if row:
                    row_found = True
                    raw_p = str(row[0]).strip() if row[0] and str(row[0]).strip() else None
                    parent_cid = raw_p if raw_p and raw_p != cid else None
                    agent_name = str(row[1]).strip() if row[1] and str(row[1]).strip() else None
                    depth = int(row[2]) if row[2] is not None else (1 if parent_cid else 0)
            if parent_cid is None:
                cp_cols = {r[1] for r in conn.execute("PRAGMA table_info(conversation_parents)").fetchall()}
                if "conversation_id" in cp_cols and "parent_id" in cp_cols:
                    cp_row = conn.execute(
                        "SELECT parent_id FROM conversation_parents WHERE conversation_id = ?",
                        (cid,),
                    ).fetchone()
                    if cp_row and cp_row[0] and str(cp_row[0]).strip():
                        cand_p = str(cp_row[0]).strip()
                        if cand_p != cid:
                            parent_cid = cand_p
                            if depth <= 0:
                                depth = 1
            if row_found or parent_cid is not None or agent_name is not None or depth > 0:
                return parent_cid, agent_name, depth, row_found
        except (sqlite3.Error, OSError, ValueError, TypeError):
            continue
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
    return None, None, 0, False


_RECENT_PARENT_SCAN_WINDOW_S: float = 60.0
_RECENT_PARENT_SCAN_LIMIT: int = 10


def _read_transcript_tail_steps(t_path: Path, tail_bytes: int = 262_144) -> List[Dict[str, Any]]:
    """Reads recent JSONL step dicts from the tail of a transcript file."""
    try:
        with open(t_path, "rb") as pf:
            pf.seek(0, os.SEEK_END)
            sz = pf.tell()
            offset = max(0, sz - tail_bytes)
            pf.seek(offset, os.SEEK_SET)
            chunk = pf.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    raw_lines = chunk.splitlines()
    if offset > 0 and raw_lines:
        raw_lines = raw_lines[1:]
    steps: List[Dict[str, Any]] = []
    for ln in raw_lines:
        s = ln.strip()
        if s.startswith("{"):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, dict):
                    steps.append(parsed)
            except (json.JSONDecodeError, ValueError):
                pass
    return steps


def _find_recent_parent_transcripts(
    b_dir: Path,
    child_cid: str,
    max_age_s: float = _RECENT_PARENT_SCAN_WINDOW_S,
    limit: int = _RECENT_PARENT_SCAN_LIMIT,
) -> List[Tuple[str, Path]]:
    """Lists up to `limit` sibling transcripts modified within `max_age_s`, newest first."""
    b_str = str(b_dir)
    if not os.path.isdir(b_str):
        return []
    now = time.time()
    candidates: List[Tuple[float, str, str]] = []
    rel_suffixes = (
        os.path.join(".system_generated", "logs", "transcript.jsonl"),
        os.path.join(".system_generated", "logs", "transcript_full.jsonl"),
        "transcript.jsonl",
        "transcript_full.jsonl",
    )
    try:
        with os.scandir(b_str) as it:
            for entry in it:
                name = entry.name
                if name == child_cid or name.startswith(".") or not entry.is_dir(follow_symlinks=False):
                    continue
                cand_path = entry.path
                best_path: Optional[str] = None
                best_mtime = -1.0
                for suffix in rel_suffixes:
                    rel_path = os.path.join(cand_path, suffix)
                    try:
                        st = os.stat(rel_path)
                        if st.st_mtime > best_mtime:
                            best_mtime = st.st_mtime
                            best_path = rel_path
                    except OSError:
                        continue
                if best_path is not None and (now - best_mtime) <= max_age_s:
                    candidates.append((best_mtime, name, best_path))
    except OSError:
        return []
    candidates.sort(key=lambda item: item[0], reverse=True)
    return [(cand_cid, Path(path)) for _, cand_cid, path in candidates[:limit]]


_META_PARENT_KEYS = ("parent_conversation_id", "parentConversationId", "parentId", "parent_id")
_META_AGENT_KEYS = ("agent_name", "agentName", "subagent_role", "subagentRole", "subagentType", "typeName", "role")
_TX_AGENT_KEYS = ("agent_name", "agentName", "subagentType", "subagentRole")


def _read_meta_files_lineage(convo_dir: Path, cid: str) -> Tuple[Optional[str], Optional[str], int]:
    """Reads optional (parent_cid, agent_name, depth) from session metadata JSON files."""
    parent_cid: Optional[str] = None
    agent_name: Optional[str] = None
    depth = 0
    for meta_name in (".metadata", "metadata.json", "session_meta.json", "meta.json"):
        mp = convo_dir / meta_name
        try:
            if not (mp.is_file() and 0 < mp.stat().st_size <= 65_536):
                continue
            data = json.loads(mp.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            continue
        if not isinstance(data, dict):
            continue
        if not parent_cid:
            for pk in _META_PARENT_KEYS:
                raw_p = data.get(pk)
                if isinstance(raw_p, str) and raw_p.strip() and raw_p.strip() != cid:
                    parent_cid = raw_p.strip()
                    break
        if not agent_name:
            for ak in _META_AGENT_KEYS:
                raw_a = data.get(ak)
                if isinstance(raw_a, str) and raw_a.strip() and raw_a.strip().lower() != "subagent":
                    agent_name = raw_a.strip()
                    break
        raw_d = data.get("nesting_depth") if data.get("nesting_depth") is not None else data.get("nestingDepth")
        if isinstance(raw_d, (int, float)) and int(raw_d) > 0:
            depth = int(raw_d)
    return parent_cid, agent_name, depth


def _read_transcript_head_steps(
    t_path: Path,
    max_bytes: int = 32_768,
    max_lines: int = 10,
) -> List[Dict[str, Any]]:
    """Reads up to `max_lines` / `max_bytes` JSONL step dicts from the head of a transcript file."""
    steps: List[Dict[str, Any]] = []
    bytes_read = 0
    try:
        with open(t_path, "r", encoding="utf-8", errors="replace") as pf:
            for raw_line in pf:
                bytes_read += len(raw_line.encode("utf-8", errors="replace"))
                s = raw_line.strip()
                if s.startswith("{"):
                    try:
                        parsed = json.loads(s)
                        if isinstance(parsed, dict):
                            steps.append(parsed)
                    except (json.JSONDecodeError, ValueError):
                        pass
                if len(steps) >= max_lines or bytes_read >= max_bytes:
                    break
    except OSError:
        return []
    return steps


def _collect_spawned_set_for_cid(convo_dir: Path, cid: str) -> set[str]:
    """Collects subagent IDs spawned by `cid` across head and tail so >256KB transcripts don't miss early spawns."""
    for rel in (
        convo_dir / ".system_generated" / "logs" / "transcript_full.jsonl",
        convo_dir / "transcript_full.jsonl",
        convo_dir / ".system_generated" / "logs" / "transcript.jsonl",
        convo_dir / "transcript.jsonl",
    ):
        if rel.is_file():
            head_steps = _read_transcript_head_steps(rel)
            tail_steps = _read_transcript_tail_steps(rel)
            spawned: set[str] = set()
            if head_steps:
                spawned.update(extract_spawned_subagents(head_steps, parent_cid=cid).keys())
            if tail_steps:
                spawned.update(extract_spawned_subagents(tail_steps, parent_cid=cid).keys())
            if spawned or head_steps or tail_steps:
                return spawned
    return set()


def _parse_transcript_header_line(
    stripped: str,
    cid: str,
) -> Tuple[str, str, str, Optional[str], Optional[str]]:
    """Parses one transcript header line into (source, type, content, explicit_parent, explicit_agent)."""
    if not stripped.startswith("{"):
        return "", "", stripped, None, None
    try:
        obj = json.loads(stripped)
    except (json.JSONDecodeError, ValueError):
        return "", "", stripped, None, None
    if not isinstance(obj, dict):
        return "", "", stripped, None, None

    line_source = str(obj.get("source") or "").strip().upper()
    line_type = str(obj.get("type") or "").strip().upper()
    meta = obj.get("_meta") if isinstance(obj.get("_meta"), dict) else {}
    raw_p = (
        obj.get("parent_conversation_id")
        or obj.get("parentConversationId")
        or meta.get("antigravity.google/root_conversation_id")
        or obj.get("root_conversation_id")
    )
    exp_parent = raw_p.strip() if isinstance(raw_p, str) and raw_p.strip() and raw_p.strip() != cid else None
    exp_agent: Optional[str] = None
    for ak in _TX_AGENT_KEYS:
        raw_a = obj.get(ak)
        if isinstance(raw_a, str) and raw_a.strip():
            exp_agent = raw_a.strip()
            break
    return line_source, line_type, str(obj.get("content") or ""), exp_parent, exp_agent


def _read_transcript_header_lineage(
    convo_dir: Path,
    cid: str,
    parent_cid: Optional[str],
    agent_name: Optional[str],
    spawned_by_cid: set[str],
) -> Tuple[Optional[str], Optional[str], bool]:
    """Reads first 5 transcript lines for parent/role while guarding root sessions against reply inversion."""
    is_root_session = False
    for rel in (
        convo_dir / ".system_generated" / "logs" / "transcript_full.jsonl",
        convo_dir / "transcript_full.jsonl",
        convo_dir / ".system_generated" / "logs" / "transcript.jsonl",
        convo_dir / "transcript.jsonl",
    ):
        if not rel.is_file():
            continue
        try:
            with open(rel, "r", encoding="utf-8", errors="replace") as f:
                lines_read = 0
                while lines_read < 5:
                    raw_line = f.readline(65536)
                    if not raw_line:
                        break
                    stripped = raw_line.strip()
                    if not stripped:
                        continue
                    lines_read += 1
                    src, ltype, content, exp_p, exp_a = _parse_transcript_header_line(stripped, cid)
                    if src == "USER_EXPLICIT" or (
                        ltype == "USER_INPUT" and "<USER_REQUEST>" in content and not _MESSAGE_SENDER_RE.search(content)
                    ):
                        is_root_session = True
                    if not parent_cid and exp_p:
                        parent_cid = exp_p
                    if not agent_name and exp_a:
                        agent_name = exp_a
                    if not parent_cid and not is_root_session and ltype in ("SYSTEM_MESSAGE", "USER_INPUT", "") and src != "MODEL":
                        m_send = _MESSAGE_SENDER_RE.search(content or stripped)
                        if m_send:
                            cand_sender = m_send.group(1).strip()
                            if cand_sender != cid and cand_sender not in spawned_by_cid:
                                parent_cid = cand_sender
                    if (
                        not agent_name
                        and content
                        and ltype != "PLANNER_RESPONSE"
                        and (src in ("SYSTEM", "SYSTEM_SDK") or bool(parent_cid))
                        and not _is_sdk_injection_text(content)
                    ):
                        extracted = extract_role_from_text(content)
                        if extracted:
                            agent_name = extracted
        except OSError:
            pass
        if (parent_cid and agent_name) or is_root_session:
            break
    return parent_cid, agent_name, is_root_session


def _resolve_role_from_parent_tail(b_dir: Path, parent_cid: str, cid: str) -> Optional[str]:
    """Resolves child role from parent transcript's extract_spawned_subagents output."""
    parent_t, _ = find_transcript_path(parent_cid, brain_dir=b_dir)
    if parent_t is None or not parent_t.is_file():
        return None
    spawned = extract_spawned_subagents(_read_transcript_tail_steps(parent_t), parent_cid=parent_cid)
    cand_name = spawned.get(cid)
    return cand_name if cand_name and cand_name != "subagent" else None


def _scan_recent_parents_for_child(
    b_dir: Path,
    cid: str,
    spawned_by_cid: set[str],
) -> Tuple[Optional[str], Optional[str]]:
    """Scans recent sibling transcripts for an explicit spawn of `cid`, skipping children of `cid`."""
    for cand_cid, parent_t in _find_recent_parent_transcripts(b_dir, cid):
        if cand_cid in spawned_by_cid:
            continue
        spawned = extract_spawned_subagents(_read_transcript_tail_steps(parent_t), parent_cid=cand_cid)
        if cid in spawned:
            cand_name = spawned.get(cid)
            role = cand_name if cand_name and cand_name != "subagent" else None
            return cand_cid, role
    return None, None


def _fallback_brain_lineage(
    brain_dirs: List[Path],
    cid: str,
) -> Tuple[Optional[str], Optional[str], int]:
    """WAL-lag fallback inspecting session metadata, early transcript headers, and recent parent transcripts."""
    for b_dir in brain_dirs:
        if not b_dir.is_dir():
            continue
        convo_dir = b_dir / cid
        parent_cid: Optional[str] = None
        agent_name: Optional[str] = None
        depth = 0
        is_root_session = False
        spawned_by_cid: set[str] = set()

        if convo_dir.is_dir():
            parent_cid, agent_name, depth = _read_meta_files_lineage(convo_dir, cid)
            spawned_by_cid = _collect_spawned_set_for_cid(convo_dir, cid)
            if not parent_cid or not agent_name:
                parent_cid, agent_name, is_root_session = _read_transcript_header_lineage(
                    convo_dir, cid, parent_cid, agent_name, spawned_by_cid,
                )

        if parent_cid and not agent_name:
            agent_name = _resolve_role_from_parent_tail(b_dir, parent_cid, cid)

        if not parent_cid and not is_root_session:
            cand_parent, cand_role = _scan_recent_parents_for_child(b_dir, cid, spawned_by_cid)
            if cand_parent:
                parent_cid = cand_parent
                agent_name = agent_name or cand_role

        if parent_cid or agent_name:
            eff_depth = depth if depth > 0 else (1 if parent_cid else 0)
            return parent_cid, agent_name, eff_depth
    return None, None, 0


def read_conversation_lineage(
    conv_id: str,
    *,
    app_data_dir: Optional[Union[Path, str]] = None,
    brain_dir: Optional[Union[Path, str]] = None,
    db_dir: Optional[Union[Path, str]] = None,
    timeout: float = 0.5,
) -> Tuple[Optional[str], Optional[str], int]:
    """Reads (parent_conversation_id, agent_name, nesting_depth) from summaries DB or WAL fallback."""
    cid = normalize_cid(conv_id)
    app_dirs, brain_dirs = _resolve_lineage_dirs(
        cid, app_data_dir=app_data_dir, brain_dir=brain_dir, db_dir=db_dir,
    )
    if not app_dirs and not brain_dirs:
        return None, None, 0

    parent_cid, agent_name, depth, row_found = _query_summaries_db_lineage(app_dirs, cid, timeout)
    if row_found and parent_cid is None and depth <= 0:
        return None, agent_name, 0
    if parent_cid is not None or agent_name is not None or depth > 0:
        if not agent_name and brain_dirs:
            fb_parent, fb_agent, fb_depth = _fallback_brain_lineage(brain_dirs, cid)
            parent_cid = parent_cid or fb_parent
            agent_name = agent_name or fb_agent
            depth = depth or fb_depth
        return parent_cid, agent_name, depth

    return _fallback_brain_lineage(brain_dirs, cid)


__all__ = ["read_conversation_lineage"]
