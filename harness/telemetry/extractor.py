# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Cleanroom Telemetry Extractor & Transcript Parser (ADR-014, ADR-030).
Decoupled into harness package core to allow standalone daemon execution without pipeline dependency.
"""

from __future__ import annotations

from pathlib import Path
import re
import sqlite3
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from harness.telemetry.config import infer_client_surface, resolve_machine_id
from harness.telemetry.extractor_steps import (
    extract_tool_call_from_step,
    is_corrupted_parent,
    read_projected_steps,
    resolve_incoming_parent_edge,
    resolve_session_model_and_tokens,
    update_richer_existing_metadata,
    upsert_child_rows,
)
from harness.telemetry.lineage_repair import (
    propagate_workspace_to_descendants,
    resolve_parent_workspace_path,
)
from harness.telemetry.models import (
    calculate_duration,
    derive_workspace_slug,
    normalize_session_row_timestamps,
    normalize_utc_iso,
    parse_iso_ts,
)
from harness.telemetry.schema import SCHEMA_SQL, ensure_sync_columns
from harness.telemetry.sibling_db import find_sibling_conversation_db, read_sibling_gen_metadata
from harness.trajectory.lineage import read_conversation_lineage


_RE_BOOST_CMD = re.compile(r"(?:^|\s)/boost(?:\s|$|:)", re.IGNORECASE)
_RE_PLAN_CMD = re.compile(r"(?:^|\s)/plan(?:\s|$|:)", re.IGNORECASE)
_RE_AGENT_BUILDER_CMD = re.compile(r"(?:^|\s)/agent-builder(?:\s|$|:)|\bagent-builder\b", re.IGNORECASE)
_RE_LIFECYCLE_CMD = re.compile(
    r"(?:^|\s)/(?:pause|resume|compact|crosstalk|summarize|swarm|goal)(?:\s|$|:)",
    re.IGNORECASE,
)
_RE_QUOTA_ERR = re.compile(
    r"\b(?:429|quota|rate[\s_-]?limit|too many requests|resource_exhausted|capacity|cooldown)\b",
    re.IGNORECASE,
)
_RE_RETRY_CONTINUE = re.compile(
    r"\b(?:continue|retry|try again|resume|proceed|go ahead|keep going|next|ok|okay|yes)\b|^1\.?$",
    re.IGNORECASE,
)
_RE_CREDENTIAL_PATTERNS = re.compile(
    r"(?:gh[pousr]_[A-Za-z0-9_]{8,}|(?:sk|pk)-(?:proj-|live-|test-)?[A-Za-z0-9_-]{12,}"
    r"|AIza[0-9A-Za-z_-]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[0-9A-Za-z-]{10,})"
    r"|(?i:\bauthorization\s*:\s*(?:bearer|token)\b|--(?:token|password|api-key)\b"
    r"|\b[a-z0-9_]*(?:api_key|auth_token|access_token|refresh_token|secret_key|password)\s*="
    r"|\b(?:api[_-]?key|secret[_-]?key|access[_-]?key|private[_-]?key|client[_-]?secret"
    r"|auth[_-]?token|access[_-]?token|refresh[_-]?token|bearer[_-]?token|github[_-]?token"
    r"|session[_-]?token|oauth[_-]?token|password|passwd|credentials?)\b"
    r"(?:\s*[:=]|\s+(?:is|are|in|at|from|into|for|to)\b)"
    r"|\b(?:enter|provide|paste|use|set|add|update|rotate|export)\s+"
    r"(?:the\s+|my\s+|your\s+|an?\s+)?(?:password|passwd|api[_-]?key|secret[_-]?key|credentials?"
    r"|auth[_-]?token|access[_-]?token|bearer[_-]?token"
    r"|token(?!\s*(?:limit|budget|count|usage|window|threshold|horizon|length|size|compaction|s\b)))\b"
    r"|\btoken\s*[:=]\s*[\"']?[A-Za-z0-9_.-]{6,})"
)
_RE_STALL_NUDGE = re.compile(
    r"\b(?:stuck|stalled|looping|in a loop|infinite loop|stop repeating|stop polling"
    r"|keep repeating|keep calling|same tool|wake up|are you still there|why did you stop"
    r"|did you stall|unstick|nudge)\b|^(?:hello\??|ping\??)$",
    re.IGNORECASE,
)
_RE_DEFECT_CORRECTION = re.compile(
    r"\b(?:wrong|incorrect|bug|regression|broke|broken|revert|undo|drifted|false claim"
    r"|didn't actually|did not actually|not fixed|still broken|still failing|still fails"
    r"|hallucinat\w*|corrupted|you missed|you forgot|don't|dont|do not|stop|cancel)\b|(?:^|\s)no[,!]",
    re.IGNORECASE,
)
_RE_ERROR_RECOVERY_CUE = re.compile(
    r"\b(?:fix|errors?|fail(?:ed|ing|ure|ures|s)?|crash(?:ed|es|ing)?|broken|broke"
    r"|bugs?|debug(?:ging)?|retry(?:ing)?|stuck|stalled|regressions?|traceback"
    r"|exception|denied|not\s+(?:fixed|working)|didn'?t\s+work|doesn'?t\s+work"
    r"|won'?t\s+(?:work|build|compile|run|pass|start|load)"
    r"|still\s+(?:broken|failing|fails|stuck|locked))\b",
    re.IGNORECASE,
)
_RE_CONFIRMATION_STRONG = re.compile(
    r"\b(?:lgtm|looks good|approved|approved this document|sounds good|ship it"
    r"|excellent work|great work|nice work|good job|well done|all works|works and confirmed)\b",
    re.IGNORECASE,
)
_RE_CONFIRMATION_SHORT = re.compile(
    r"^(?:1|y|yes|ok|okay|sure|yep|yeah|proceed|go ahead|do it|yes,?\s*please|confirmed?)[.!]?$",
    re.IGNORECASE,
)
_RE_CONFIRMATION_PHRASE = re.compile(
    r"\b(?:lgtm|looks good|proceed|approved|go ahead|yes,?\s*please|sure|approved this document)\b",
    re.IGNORECASE,
)
_RE_CONTINUATION = re.compile(r"\b(?:continue|next|keep going|proceed with next)\b", re.IGNORECASE)
_RE_COLLABORATIVE_STEER = re.compile(
    r"\b(?:let's|lets|prefer|instead|switch to|use|implement|refactor|extract|add|create|update"
    r"|focus on|prioritize|make sure|design|architecture|approach|keep|also|please|could you"
    r"|can you|how about|what if|option)\b",
    re.IGNORECASE,
)

_CORRECTIVE_INTERVENTION_TYPES: FrozenSet[str] = frozenset({
    "ERROR_RECOVERY",
    "DEFECT_CORRECTION",
    "STALL_NUDGE",
    "STEERING",
})


def classify_intervention_category(intervention_type: Optional[str]) -> str:
    """Maps an intervention_type label into 'collaborative' or 'corrective'."""
    if intervention_type and intervention_type.strip().upper() in _CORRECTIVE_INTERVENTION_TYPES:
        return "corrective"
    return "collaborative"


def classify_intervention(
    text: str,
    preceding_failed: bool,
    preceding_error: str = "",
    last_tool_failed: Optional[bool] = None,
) -> str:
    """Classifies user intervention prompt into collaborative HITL or corrective behavioral category."""
    stripped = text.strip()
    lower = stripped.lower()
    if _RE_BOOST_CMD.search(lower):
        return "BOOST_ORCHESTRATION"
    if _RE_PLAN_CMD.search(lower):
        return "PLAN_INITIATION"
    if _RE_AGENT_BUILDER_CMD.search(lower):
        return "AGENT_BUILDER_INVOCATION"
    if _RE_LIFECYCLE_CMD.search(lower):
        return "LIFECYCLE_CMD"

    err_lower = (preceding_error or "").lower()
    if (
        (_RE_QUOTA_ERR.search(err_lower) and _RE_RETRY_CONTINUE.search(lower))
        or (_RE_QUOTA_ERR.search(lower) and _RE_RETRY_CONTINUE.search(lower))
    ):
        return "QUOTA_RECOVERY"

    effective_last_failed = preceding_failed if last_tool_failed is None else last_tool_failed
    has_error_cue = bool(_RE_ERROR_RECOVERY_CUE.search(lower))
    has_corrective_cue = bool(
        _RE_DEFECT_CORRECTION.search(lower)
        or _RE_STALL_NUDGE.search(lower)
        or (preceding_failed and has_error_cue)
    )
    if not has_corrective_cue:
        if _RE_CONFIRMATION_STRONG.search(lower) and len(lower) <= 160:
            return "CONFIRMATION"
        if not effective_last_failed and (
            _RE_CONFIRMATION_SHORT.match(lower)
            or (_RE_CONFIRMATION_PHRASE.search(lower) and len(lower) <= 120)
        ):
            return "CONFIRMATION"

    if preceding_failed and (effective_last_failed or has_error_cue):
        return "ERROR_RECOVERY"
    if _RE_CREDENTIAL_PATTERNS.search(stripped):
        return "CREDENTIALS"
    if _RE_STALL_NUDGE.search(lower):
        return "STALL_NUDGE"
    if _RE_DEFECT_CORRECTION.search(lower):
        return "DEFECT_CORRECTION"
    if _RE_CONFIRMATION_SHORT.match(lower) or _RE_CONFIRMATION_PHRASE.search(lower):
        return "CONFIRMATION"
    if _RE_CONTINUATION.search(lower) and len(lower) <= 80:
        return "CONTINUATION"
    if _RE_COLLABORATIVE_STEER.search(lower):
        return "COLLABORATIVE_STEER"
    return "OPERATOR_GUIDANCE"


_COMMAND_SUBSTR_CATS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("test_runner", (
        "pytest", "unittest", "test_", "-m unittest", "pnpm test", "npm test", "yarn test",
        "cargo test", "go test", "jest", "vitest", "mocha", "playwright", "cypress",
        "harness.cli test", "python3 -m unittest", "python -m unittest",
    )),
)

_COMMAND_PREFIX_CATS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("git", ("git ", "gh ")),
    ("grep_search", ("grep ", "rg ", "ripgrep ", "ag ", "diff ")),
    ("file_search", ("find ", "fd ", "ls ", "tree ", "locate ")),
    ("package_manager", (
        "pnpm ", "npm ", "yarn ", "bun ", "pip ", "pip3 ", "uv ", "pacman ", "yay ",
        "apt ", "apt-get ", "brew ", "cargo add", "cargo install",
    )),
    ("build_compile", ("tsc", "esbuild", "cargo build", "go build", "make", "gcc", "g++", "clang", "vite build", "webpack", "next build", "ninja")),
    ("python_exec", ("python ", "python3 ", "python3.12 ", "ipython ")),
    ("system_probe", ("which ", "command -v", "ps ", "top ", "htop ", "uname", "uptime", "whoami", "id ", "df ", "du ", "systemctl ", "journalctl ", "launchctl ", "sw_vers", "sysctl ", "vm_stat", "lsof ", "caffeinate ")),
    ("network", ("curl ", "wget ", "ping ", "ssh ", "scp ", "rsync ", "nc ")),
    ("file_system", ("cat ", "head ", "tail ", "mkdir ", "cp ", "mv ", "rm ", "touch ", "chmod ", "chown ", "sed ", "awk ")),
)


def classify_command(cmd_line: Optional[str]) -> Optional[str]:
    """Classifies a shell command into high-level operational categories."""
    if not cmd_line or not isinstance(cmd_line, str) or not cmd_line.strip():
        return None
    lower = cmd_line.strip().lower()
    for cat, kws in _COMMAND_SUBSTR_CATS:
        if any(k in lower for k in kws):
            return cat
    for cat, kws in _COMMAND_PREFIX_CATS:
        if any(lower.startswith(k) or f" {k}" in lower for k in kws):
            return cat
    return "other"


def ensure_volume_columns(conn: sqlite3.Connection) -> None:
    """Non-destructively ensures volume & character distribution columns exist."""
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tool_calls'")
    if not cur.fetchone():
        return
    cur.execute("PRAGMA table_info(tool_calls)")
    existing_cols = {row[1] for row in cur.fetchall()}

    new_cols = [
        ("output_length_chars", "INTEGER"),
        ("output_lines", "INTEGER"),
        ("arguments_length_chars", "INTEGER"),
        ("command_category", "TEXT"),
        ("is_truncated", "INTEGER DEFAULT 0"),
    ]
    for col_name, col_type in new_cols:
        if col_name not in existing_cols:
            try:
                cur.execute(f"ALTER TABLE tool_calls ADD COLUMN {col_name} {col_type}")
            except sqlite3.OperationalError:
                pass

    cur.execute("CREATE INDEX IF NOT EXISTS idx_tools_category ON tool_calls(command_category)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_tools_output_len ON tool_calls(output_length_chars)")
    conn.commit()


def ensure_telemetry_schema(conn: sqlite3.Connection) -> None:
    """Ensures all canonical telemetry tables, columns, and unique indexes exist."""
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessions'")
    if cur.fetchone():
        ensure_sync_columns(conn)
        ensure_volume_columns(conn)
    conn.cursor().executescript(SCHEMA_SQL)
    ensure_volume_columns(conn)
    ensure_sync_columns(conn)


_SOURCE_KIND_RANK: Dict[str, int] = {
    "sqlite_db": 1,
    "transcript": 2,
    "transcript_full": 3,
}


def _infer_source_kind_rank(source_kind: Optional[str], transcript_path: Optional[str]) -> int:
    if source_kind and source_kind in _SOURCE_KIND_RANK:
        return _SOURCE_KIND_RANK[source_kind]
    if transcript_path:
        low = str(transcript_path).lower()
        if low.endswith("transcript_full.jsonl"):
            return 3
        if low.endswith(".jsonl"):
            return 2
        if low.endswith(".db"):
            return 1
    return 0


def _sanitize_incoming_parent(
    cur: sqlite3.Cursor,
    s_id: str,
    s_row: Dict[str, Any],
    eff_start: Optional[str],
) -> Optional[str]:
    raw_inc_parent = s_row.get("parent_conversation_id")
    inc_parent = resolve_incoming_parent_edge(cur, s_id, raw_inc_parent, child_start_time=eff_start)
    if raw_inc_parent is not None and str(raw_inc_parent).strip() and inc_parent is None:
        s_row["is_subagent"] = 0
        s_row["nesting_depth"] = 0
    s_row["parent_conversation_id"] = inc_parent
    return inc_parent


def _apply_existing_session_merge(
    cur: sqlite3.Cursor,
    conn: sqlite3.Connection,
    s_id: str,
    s_row: Dict[str, Any],
    commit: bool,
) -> Tuple[bool, bool, Optional[str]]:
    """Checks existing session row; returns (early_exit, overwrite_lineage, effective_parent)."""
    cur.execute(
        "SELECT remote_synced_at, origin_developer, total_steps, source_kind, "
        "transcript_path, file_size_bytes, end_time, tool_call_count, local_dirty, "
        "parent_conversation_id, start_time, total_input_tokens, total_cache_read_tokens, "
        "total_output_tokens, total_thought_tokens "
        "FROM sessions WHERE session_id = ?",
        (s_id,),
    )
    existing = cur.fetchone()
    if not existing:
        inc_parent = _sanitize_incoming_parent(cur, s_id, s_row, s_row.get("start_time"))
        return False, False, inc_parent

    (
        existing_synced_at, existing_origin, existing_steps, existing_sk,
        existing_tp, existing_file_size, existing_end_time,
        existing_tool_calls, existing_local_dirty, existing_parent,
        existing_start_time, ex_in, ex_ca, ex_out, ex_th,
    ) = existing
    existing_rank = _infer_source_kind_rank(existing_sk, existing_tp)
    incoming_rank = _infer_source_kind_rank(s_row.get("source_kind"), s_row.get("transcript_path"))
    if incoming_rank < existing_rank:
        update_richer_existing_metadata(cur, conn, s_id, s_row, commit)
        return True, False, None

    eff_start = s_row.get("start_time") or existing_start_time
    inc_parent = _sanitize_incoming_parent(cur, s_id, s_row, eff_start)

    parent_corrupted = is_corrupted_parent(cur, s_id, existing_parent, child_start_time=eff_start)
    overwrite_lineage = parent_corrupted or (inc_parent is not None and inc_parent != existing_parent)

    inc_steps = s_row.get("total_steps")
    inc_size = s_row.get("file_size_bytes")
    inc_tool_calls = s_row.get("tool_call_count")
    inc_end_time = s_row.get("end_time")
    norm_existing_end = normalize_utc_iso(existing_end_time) if existing_end_time else None

    tokens_changed = any(
        s_row.get(k) is not None and s_row.get(k) != ex_v
        for k, ex_v in (
            ("total_input_tokens", ex_in),
            ("total_cache_read_tokens", ex_ca),
            ("total_output_tokens", ex_out),
            ("total_thought_tokens", ex_th),
        )
    )
    lineage_mutated = overwrite_lineage and (existing_parent != inc_parent)
    grew_or_mutated = (
        lineage_mutated
        or tokens_changed
        or (inc_steps is not None and (existing_steps is None or inc_steps > existing_steps))
        or (inc_size is not None and (existing_file_size is None or inc_size > existing_file_size))
        or (inc_tool_calls is not None and (existing_tool_calls is None or inc_tool_calls > existing_tool_calls))
        or (inc_end_time is not None and (norm_existing_end is None or inc_end_time > norm_existing_end))
    )
    if grew_or_mutated:
        s_row["remote_synced_at"] = None
        s_row["local_dirty"] = 1
    elif existing_synced_at and not s_row.get("remote_synced_at"):
        s_row["remote_synced_at"] = existing_synced_at
        if existing_local_dirty is not None:
            s_row["local_dirty"] = existing_local_dirty
    elif existing_local_dirty is not None:
        s_row["local_dirty"] = existing_local_dirty

    if existing_origin and existing_origin != "local":
        s_row["origin_developer"] = existing_origin
    eff_parent = inc_parent if overwrite_lineage else (inc_parent or existing_parent)
    return False, overwrite_lineage, eff_parent


_SESSION_COLS = (
    "session_id", "start_time", "end_time", "duration_seconds", "total_steps",
    "model", "workspace_path", "workspace_slug", "transcript_path", "file_size_bytes", "has_errors",
    "tool_call_count", "tool_error_count", "intervention_count", "quota_429_count",
    "origin_developer", "remote_synced_at",
    "origin_machine", "client_surface", "source_kind",
    "model_slug", "model_display_name", "max_context_tokens",
    "total_input_tokens", "total_cache_read_tokens", "total_output_tokens",
    "total_thought_tokens", "peak_context_tokens", "server_seq", "local_dirty",
    "parent_conversation_id", "is_subagent", "nesting_depth",
)
_SESSION_DEFAULTS = {
    "has_errors": 0, "tool_call_count": 0, "tool_error_count": 0,
    "intervention_count": 0, "quota_429_count": 0, "origin_developer": "local", "local_dirty": 1,
    "is_subagent": 0, "nesting_depth": 0,
}
_COALESCE_COLS = {
    "origin_machine", "client_surface", "source_kind", "workspace_path", "workspace_slug",
    "model_slug", "model_display_name", "max_context_tokens",
    "total_input_tokens", "total_cache_read_tokens", "total_output_tokens",
    "total_thought_tokens", "peak_context_tokens", "server_seq",
    "parent_conversation_id",
}
_MAX_INT_COLS = {"is_subagent", "nesting_depth", "quota_429_count"}


def upsert_session_telemetry(
    conn: sqlite3.Connection,
    session_row: Dict[str, Any],
    step_rows: List[Dict[str, Any]],
    tool_rows: List[Dict[str, Any]],
    interv_rows: List[Dict[str, Any]],
    commit: bool = True,
) -> None:
    """Atomically upserts session, steps, tool_calls, and user_interventions via schema.py."""
    cur = conn.cursor()
    s_row = normalize_session_row_timestamps(session_row)
    s_id = s_row["session_id"]

    cur.execute("PRAGMA table_info(sessions)")
    existing_cols = {r[1] for r in cur.fetchall()}
    if not {"local_dirty", "parent_conversation_id", "is_subagent", "nesting_depth", "workspace_slug", "quota_429_count"}.issubset(existing_cols):
        ensure_sync_columns(conn)

    early_exit, overwrite_lineage, eff_parent = _apply_existing_session_merge(cur, conn, s_id, s_row, commit)
    if early_exit:
        return

    ws_clean = str(s_row.get("workspace_path") or "").strip() or None
    if ws_clean is None and eff_parent:
        ws_clean = resolve_parent_workspace_path(cur, eff_parent, child_id=s_id)
    s_row["workspace_path"] = ws_clean
    if not str(s_row.get("workspace_slug") or "").strip():
        s_row["workspace_slug"] = derive_workspace_slug(ws_clean)
    if ws_clean and not s_row.get("origin_machine"):
        s_row["origin_machine"] = resolve_machine_id(ws_clean)

    for tbl in ("tool_calls", "user_interventions", "steps"):
        cur.execute(f"DELETE FROM {tbl} WHERE session_id = ?", (s_id,))

    sess_vals = tuple(s_row.get(c, _SESSION_DEFAULTS.get(c)) for c in _SESSION_COLS)
    update_parts = []
    for c in _SESSION_COLS[1:]:
        if c == "model":
            update_parts.append(
                "model=CASE WHEN excluded.model IS NOT NULL AND excluded.model != 'Unknown' "
                "THEN excluded.model ELSE COALESCE(sessions.model, excluded.model) END"
            )
        elif overwrite_lineage and c in ("parent_conversation_id", "is_subagent", "nesting_depth"):
            update_parts.append(f"{c}=excluded.{c}")
        elif c in _COALESCE_COLS:
            update_parts.append(f"{c}=COALESCE(excluded.{c}, sessions.{c})")
        elif c in _MAX_INT_COLS:
            update_parts.append(f"{c}=MAX(COALESCE(sessions.{c}, 0), COALESCE(excluded.{c}, 0))")
        else:
            update_parts.append(f"{c}=excluded.{c}")
    cur.execute(
        f"INSERT INTO sessions ({', '.join(_SESSION_COLS)}) VALUES ({', '.join(['?'] * len(_SESSION_COLS))}) "
        f"ON CONFLICT(session_id) DO UPDATE SET {', '.join(update_parts)}",
        sess_vals,
    )

    upsert_child_rows(cur, step_rows, tool_rows, interv_rows)
    if ws_clean:
        propagate_workspace_to_descendants(cur, s_id, ws_clean)
    if commit:
        conn.commit()


def _collect_steps_telemetry(
    session_id: str,
    steps: List[Dict[str, Any]],
) -> Tuple[
    str, Optional[str], Optional[str],
    int, int, int, int, int, int, int,
    str, List[Dict[str, Any]], List[Dict[str, Any]], bool, int, int,
]:
    """Iterates projected steps to accumulate model, token, tool_call, and intervention records."""
    model_detected = "Unknown"
    model_slug: Optional[str] = None
    model_display_name: Optional[str] = None
    step_in_tot = step_cache_tot = step_out_tot = step_thought_tot = step_max_ctx = step_peak_ctx = cp_peak_ctx = 0
    workspace_detected = ""
    tool_calls_extracted: List[Dict[str, Any]] = []
    interventions_extracted: List[Dict[str, Any]] = []
    seen_intervention_steps: set[int] = set()
    has_errors, tool_error_count, quota_429_count = False, 0, 0
    res_by_idx = {
        s["int_idx"]: s["res_meta"]
        for s in steps
        if s["int_idx"] is not None and s["res_meta"] is not None
    }
    turn_tool_failed, turn_failed_tool_name, turn_failed_error_snippet = False, "", ""
    turn_step_quota_snippet, saw_429_in_turn = "", False
    last_tool_failed = False
    last_tool_sig, repeated_tool_count = None, 0
    fail_tracker: Dict[Tuple[Any, Any], int] = {}

    for i, s in enumerate(steps):
        raw_idx = s["int_idx"]
        s_idx = raw_idx if raw_idx is not None else i
        s_type, source = s["type"], s["source"]

        s_slug, s_disp, s_in, s_cache, s_out, s_thought, s_est, s_mct = s["usage"]
        model_slug = s_slug or model_slug
        model_display_name = s_disp or model_display_name
        step_in_tot += s_in
        step_cache_tot += s_cache
        step_out_tot += s_out
        step_thought_tot += s_thought
        step_max_ctx = max(step_max_ctx, s_mct)
        step_ctx_val = (s_in + s_cache) or s_est
        if s["is_cp_step"]:
            cp_peak_ctx = max(cp_peak_ctx, step_ctx_val)
        else:
            step_peak_ctx = max(step_peak_ctx, step_ctx_val)

        if s["s_model"]:
            model_detected = s["s_model"]
        elif model_detected == "Unknown" and s["s_content_model"]:
            model_detected = s["s_content_model"]

        if not workspace_detected and s["s_workspace"]:
            workspace_detected = s["s_workspace"]

        if s_type == "ERROR_MESSAGE" or s["status"] == "ERROR":
            step_err_txt = str(s.get("s_error_text") or s.get("content_snippet") or "")
            if step_err_txt and _RE_QUOTA_ERR.search(step_err_txt):
                turn_step_quota_snippet = step_err_txt[:500]
                if not saw_429_in_turn:
                    quota_429_count += 1
                    saw_429_in_turn = True

        if s_idx > 0 and (s_type == "USER_INPUT" or source == "USER_EXPLICIT"):
            clean_prompt = s["clean_prompt"]
            if clean_prompt and s_idx not in seen_intervention_steps:
                seen_intervention_steps.add(s_idx)
                eff_err = turn_failed_error_snippet or turn_step_quota_snippet
                eff_failed = turn_tool_failed or bool(turn_step_quota_snippet)
                itype = classify_intervention(
                    clean_prompt,
                    eff_failed,
                    preceding_error=eff_err,
                    last_tool_failed=last_tool_failed if turn_tool_failed else (True if turn_step_quota_snippet else None),
                )
                if itype == "QUOTA_RECOVERY" and not saw_429_in_turn:
                    quota_429_count += 1
                interventions_extracted.append({
                    "session_id": session_id, "step_index": s_idx,
                    "created_at": s["created_at_iso"],
                    "prompt_text": clean_prompt, "prompt_length": len(clean_prompt),
                    "preceding_tool_failed": 1 if eff_failed else 0,
                    "preceding_tool_name": turn_failed_tool_name,
                    "preceding_error_snippet": eff_err[:500],
                    "intervention_type": itype,
                })
            turn_tool_failed, turn_failed_tool_name, turn_failed_error_snippet = False, "", ""
            turn_step_quota_snippet, saw_429_in_turn = "", False
            last_tool_failed = False

        for tool_offset, tool_tuple in enumerate(s["tools"] or ()):
            row, last_tool_sig, repeated_tool_count, had_err, step_tool_failed, step_tool_name, step_err_snippet = (
                extract_tool_call_from_step(
                    session_id, s_idx, tool_offset, tool_tuple, res_by_idx,
                    last_tool_sig, repeated_tool_count, classify_command,
                    fail_tracker=fail_tracker,
                )
            )
            last_tool_failed = step_tool_failed
            if step_tool_failed:
                turn_tool_failed = True
                turn_failed_tool_name = step_tool_name
                turn_failed_error_snippet = step_err_snippet
                if step_err_snippet and _RE_QUOTA_ERR.search(step_err_snippet) and not saw_429_in_turn:
                    quota_429_count += 1
                    saw_429_in_turn = True
            if had_err:
                has_errors = True
                tool_error_count += 1
            tool_calls_extracted.append(row)

    return (
        model_detected, model_slug, model_display_name,
        step_in_tot, step_cache_tot, step_out_tot, step_thought_tot,
        step_max_ctx, step_peak_ctx, cp_peak_ctx,
        workspace_detected, tool_calls_extracted, interventions_extracted,
        has_errors, tool_error_count, quota_429_count,
    )


def extract_session(
    transcript_path: Path,
) -> Optional[Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]]:
    """Extracts session, steps, tool calls, and user interventions from transcript JSONL."""
    session_id = transcript_path.parts[-4] if len(transcript_path.parts) >= 4 else transcript_path.parent.name
    try:
        raw_size = transcript_path.stat().st_size
    except OSError:
        return None

    steps = read_projected_steps(transcript_path)
    if not steps:
        return None

    start_time = steps[0]["created_at_iso"]
    end_time = steps[-1]["created_at_iso"]
    duration_s = calculate_duration(start_time, end_time)

    (
        model_detected, model_slug, model_display_name,
        step_in_tot, step_cache_tot, step_out_tot, step_thought_tot,
        step_max_ctx, step_peak_ctx, cp_peak_ctx,
        workspace_detected, tool_calls_extracted, interventions_extracted,
        has_errors, tool_error_count, quota_429_count,
    ) = _collect_steps_telemetry(session_id, steps)

    gen_meta = read_sibling_gen_metadata(find_sibling_conversation_db(transcript_path, session_id))
    (
        model_detected, model_slug, model_display_name, resolved_max_ctx,
        total_in, total_cache, total_out, total_thought, peak_ctx,
    ) = resolve_session_model_and_tokens(
        model_detected, model_slug, model_display_name, gen_meta,
        step_in_tot, step_cache_tot, step_out_tot, step_thought_tot,
        step_max_ctx, step_peak_ctx, cp_peak_ctx,
    )

    step_rows = [
        {
            "session_id": session_id, "step_index": s["raw_step_index"], "step_type": s["type"],
            "source": s["source"], "status": s["status"],
            "created_at": s["created_at_iso"],
            "content_length": s["content_length"],
            "content_snippet": s["content_snippet"],
            "has_thinking": s["has_thinking"], "thinking_length": s["thinking_length"],
            "tool_count": s["tool_count"],
        }
        for s in steps
    ]

    if (
        len(transcript_path.parts) >= 4
        and transcript_path.parent.name == "logs"
        and transcript_path.parent.parent.name == ".system_generated"
    ):
        derived_brain_dir = transcript_path.parents[3]
    else:
        derived_brain_dir = transcript_path.parent.parent
    parent_cid, _agent_name, depth = read_conversation_lineage(session_id, brain_dir=derived_brain_dir)
    is_subagent = 1 if (parent_cid or depth > 0) else 0

    source_kind = "transcript_full" if transcript_path.name == "transcript_full.jsonl" else "transcript"
    session_row = {
        "session_id": session_id, "start_time": start_time, "end_time": end_time,
        "duration_seconds": duration_s, "total_steps": len(steps), "model": model_detected,
        "workspace_path": workspace_detected,
        "workspace_slug": derive_workspace_slug(workspace_detected),
        "transcript_path": str(transcript_path),
        "file_size_bytes": raw_size, "has_errors": 1 if has_errors else 0,
        "tool_call_count": len(tool_calls_extracted), "tool_error_count": tool_error_count,
        "intervention_count": len(interventions_extracted), "quota_429_count": quota_429_count,
        "origin_developer": "local", "remote_synced_at": None,
        "origin_machine": resolve_machine_id(workspace_detected or None),
        "client_surface": infer_client_surface(transcript_path),
        "source_kind": source_kind,
        "model_slug": model_slug,
        "model_display_name": model_display_name,
        "max_context_tokens": resolved_max_ctx,
        "total_input_tokens": total_in,
        "total_cache_read_tokens": total_cache,
        "total_output_tokens": total_out,
        "total_thought_tokens": total_thought,
        "peak_context_tokens": peak_ctx,
        "local_dirty": 1,
        "parent_conversation_id": parent_cid,
        "is_subagent": is_subagent,
        "nesting_depth": depth,
    }
    return session_row, step_rows, tool_calls_extracted, interventions_extracted


__all__ = [
    "SCHEMA_SQL", "calculate_duration", "classify_command", "classify_intervention",
    "classify_intervention_category", "ensure_sync_columns", "ensure_telemetry_schema",
    "ensure_volume_columns", "extract_session", "parse_iso_ts", "upsert_session_telemetry",
]
