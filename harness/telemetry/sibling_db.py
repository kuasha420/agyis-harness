# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Read-only sibling Antigravity conversation SQLite enrichment helpers (ADR-030 / G0.1).
Extracts token usage, context window limits, and model metadata from conversations/<cid>.db
without clobbering transcript paths or mutating source DBs.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Any, Dict, Optional

from harness.trajectory.protobuf import extract_context_window_from_json, extract_usage_from_protobuf

_MAX_MODEL_DISPLAY_CHARS = 64
_RE_DIRECTIVE_SUFFIX = re.compile(
    r"(?:\.\s*|\s+)(?:No need to comment|Do not comment|Do not mention|Please do not|"
    r"You are now|Remember to|Ignore previous|Note:|Important:)\b.*$",
    re.IGNORECASE,
)


def sanitize_model_display_name(raw: Any) -> Optional[str]:
    """Strip Antigravity system-directive leaks, newlines, and excess length from model display names."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    text = re.split(r"[\r\n]", text, maxsplit=1)[0].strip()
    if not text or text.startswith("<"):
        return None
    text = _RE_DIRECTIVE_SUFFIX.sub("", text).strip()
    text = text.split("</", 1)[0].split("<", 1)[0].strip()
    text = text.strip("`").rstrip(".;:, ")
    if not text or len(text) > _MAX_MODEL_DISPLAY_CHARS:
        if len(text) > _MAX_MODEL_DISPLAY_CHARS:
            text = text[:_MAX_MODEL_DISPLAY_CHARS].rstrip(" .;:,")
        else:
            return None
    return text or None


def find_sibling_conversation_db(transcript_path: Path, session_id: str) -> Optional[Path]:
    """Locates sibling conversations/<session_id>.db without probing arbitrary host directories."""
    for parent in transcript_path.parents:
        if parent.name == session_id:
            cand = parent.parent.parent / "conversations" / f"{session_id}.db"
            if cand.is_file():
                return cand
            break
    env_dir = (
        os.environ.get("AGYIS_CONVERSATIONS_DIR")
        or os.environ.get("ANTIGRAVITY_CONVERSATIONS_DIR")
        or os.environ.get("GEMINI_CONVERSATIONS_DIR")
    )
    if env_dir and env_dir.strip():
        cand = Path(env_dir.strip()).expanduser() / f"{session_id}.db"
        if cand.is_file():
            return cand
    env_app = os.environ.get("ANTIGRAVITY_APP_DATA_DIR")
    if env_app and env_app.strip():
        cand = Path(env_app.strip()).expanduser() / "conversations" / f"{session_id}.db"
        if cand.is_file():
            return cand
    return None


def parse_json_gen_row(raw_str: str) -> Dict[str, Any]:
    """Parses JSON-serialized gen_metadata row into normalized token/model fields."""
    try:
        d = json.loads(raw_str)
    except (json.JSONDecodeError, ValueError, TypeError):
        return {}
    if not isinstance(d, dict):
        return {}
    est, mct = extract_context_window_from_json(d)
    meta = d.get("metadata") if isinstance(d.get("metadata"), dict) else {}
    csm = d.get("chatStartMetadata") if isinstance(d.get("chatStartMetadata"), dict) else {}
    usage = d.get("usageMetadata") or d.get("modelUsage") or meta.get("modelUsage") or {}
    if not isinstance(usage, dict):
        usage = {}

    def _p(val: Any) -> int:
        return int(val) if isinstance(val, (int, float)) and int(val) > 0 else 0

    in_t = _p(usage.get("inputTokens") or usage.get("input_tokens") or usage.get("promptTokenCount") or d.get("input_tokens"))
    ca_t = _p(usage.get("cacheReadTokens") or usage.get("cache_read_tokens") or usage.get("cachedContentTokenCount") or d.get("cache_read_tokens"))
    out_t = _p(usage.get("outputTokens") or usage.get("output_tokens") or usage.get("candidatesTokenCount") or d.get("output_tokens"))
    th_t = _p(usage.get("thoughtTokens") or usage.get("thought_tokens") or usage.get("thoughtsTokenCount") or d.get("thought_tokens"))
    slug = d.get("modelSlug") or d.get("model_slug") or csm.get("modelSlug") or meta.get("modelSlug") or d.get("model")
    disp = d.get("modelDisplayName") or d.get("model_display_name") or csm.get("modelDisplayName") or meta.get("modelDisplayName")
    return {
        "in": in_t, "cache": ca_t, "out": out_t, "thought": th_t, "est": est, "mct": mct,
        "slug": slug.strip() if isinstance(slug, str) and slug.strip() else "",
        "disp": sanitize_model_display_name(disp) or "",
    }


_STREAM_BATCH_SIZE = 256


def _accumulate_gen_row(raw: Any, acc: Dict[str, Any]) -> None:
    """Accumulates one gen_metadata row (protobuf or JSON) into bounded totals."""
    if not raw:
        return
    if isinstance(raw, (bytes, bytearray)):
        gm = extract_usage_from_protobuf(bytes(raw))
        acc["tot_in"] += gm.input_tokens
        acc["tot_cache"] += gm.cache_read_tokens
        acc["tot_out"] += gm.output_tokens
        acc["tot_thought"] += gm.thought_tokens
        acc["max_ctx"] = max(acc["max_ctx"], gm.max_context_tokens)
        acc["peak_ctx"] = max(acc["peak_ctx"], gm.total_prompt_tokens or gm.estimated_tokens)
        acc["slug"] = acc["slug"] or gm.model_slug
        acc["disp"] = acc["disp"] or gm.model_display_name
    elif isinstance(raw, str):
        parsed = parse_json_gen_row(raw)
        if parsed:
            acc["tot_in"] += parsed["in"]
            acc["tot_cache"] += parsed["cache"]
            acc["tot_out"] += parsed["out"]
            acc["tot_thought"] += parsed["thought"]
            acc["max_ctx"] = max(acc["max_ctx"], parsed["mct"])
            acc["peak_ctx"] = max(acc["peak_ctx"], (parsed["in"] + parsed["cache"]) or parsed["est"])
            acc["slug"] = acc["slug"] or parsed["slug"]
            acc["disp"] = acc["disp"] or parsed["disp"]


def _stream_gen_metadata(cur: sqlite3.Cursor, order_col: str, acc: Dict[str, Any]) -> None:
    """Streams all gen_metadata rows newest-first in bounded batches via fetchmany."""
    cur.execute(f"SELECT data FROM gen_metadata ORDER BY {order_col} DESC")
    while True:
        batch = cur.fetchmany(_STREAM_BATCH_SIZE)
        if not batch:
            break
        for (raw,) in batch:
            _accumulate_gen_row(raw, acc)


def _stream_step_metadata(cur: sqlite3.Cursor, order_col: str, acc: Dict[str, Any]) -> None:
    """Streams steps.metadata newest-first in bounded batches when gen_metadata lacks tokens/model."""
    need_tokens = not any((acc["tot_in"], acc["tot_cache"], acc["tot_out"], acc["tot_thought"]))
    if not need_tokens and (acc["slug"] or acc["disp"]):
        return
    cur.execute(f"SELECT metadata FROM steps WHERE metadata IS NOT NULL ORDER BY {order_col} DESC")
    s_in = s_cache = s_out = s_thought = 0
    while True:
        batch = cur.fetchmany(_STREAM_BATCH_SIZE)
        if not batch:
            break
        for (raw,) in batch:
            if not isinstance(raw, (bytes, bytearray)):
                continue
            sm = extract_usage_from_protobuf(bytes(raw))
            if need_tokens:
                s_in += sm.input_tokens
                s_cache += sm.cache_read_tokens
                s_out += sm.output_tokens
                s_thought += sm.thought_tokens
                acc["max_ctx"] = max(acc["max_ctx"], sm.max_context_tokens)
                acc["peak_ctx"] = max(acc["peak_ctx"], sm.total_prompt_tokens or sm.estimated_tokens)
            acc["slug"] = acc["slug"] or sm.model_slug
            acc["disp"] = acc["disp"] or sm.model_display_name
            if not need_tokens and acc["slug"] and acc["disp"]:
                return
    if need_tokens and any((s_in, s_cache, s_out, s_thought)):
        acc["tot_in"] = s_in
        acc["tot_cache"] = s_cache
        acc["tot_out"] = s_out
        acc["tot_thought"] = s_thought


def read_sibling_gen_metadata(db_path: Optional[Path]) -> Dict[str, Any]:
    """Reads token totals, max_context_tokens, and model names from sibling conversation DB.

    Streams all `gen_metadata` and `steps` rows in bounded `fetchmany` batches ordered newest-first
    so sessions exceeding 500/1000 rows are summed completely without unbounded memory growth,
    while preserving newest-first `model_slug`/`model_display_name` preference.
    `total_output_tokens` reflects visible output tokens ONLY and is strictly disjoint from
    `total_thought_tokens`.
    """
    if db_path is None or not db_path.is_file():
        return {}
    conn: Optional[sqlite3.Connection] = None
    acc: Dict[str, Any] = {
        "tot_in": 0, "tot_cache": 0, "tot_out": 0, "tot_thought": 0,
        "max_ctx": 0, "peak_ctx": 0, "slug": "", "disp": "",
    }
    try:
        from harness.utils.sqlite import open_readonly_sqlite

        conn = open_readonly_sqlite(db_path, timeout=0.5)
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {r[0] for r in cur.fetchall()}

        if "gen_metadata" in tables:
            cur.execute("PRAGMA table_info(gen_metadata)")
            cols = {r[1] for r in cur.fetchall()}
            if "data" in cols:
                order_col = "idx" if "idx" in cols else "rowid"
                _stream_gen_metadata(cur, order_col, acc)

        has_usage = any((acc["tot_in"], acc["tot_cache"], acc["tot_out"], acc["tot_thought"]))
        if "steps" in tables and (not has_usage or (not acc["slug"] and not acc["disp"])):
            cur.execute("PRAGMA table_info(steps)")
            s_cols = {r[1] for r in cur.fetchall()}
            if "metadata" in s_cols:
                order_col = "idx" if "idx" in s_cols else "rowid"
                _stream_step_metadata(cur, order_col, acc)
    except (sqlite3.Error, OSError):
        return {}
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass

    has_usage = any((acc["tot_in"], acc["tot_cache"], acc["tot_out"], acc["tot_thought"]))
    return {
        "model_slug": acc["slug"] or None,
        "model_display_name": sanitize_model_display_name(acc["disp"]),
        "max_context_tokens": acc["max_ctx"] or None,
        "total_input_tokens": acc["tot_in"] if has_usage else None,
        "total_cache_read_tokens": acc["tot_cache"] if has_usage else None,
        "total_output_tokens": acc["tot_out"] if has_usage else None,
        "total_thought_tokens": acc["tot_thought"] if has_usage else None,
        "peak_context_tokens": acc["peak_ctx"] if acc["peak_ctx"] > 0 else None,
    }


__all__ = [
    "find_sibling_conversation_db",
    "parse_json_gen_row",
    "read_sibling_gen_metadata",
    "sanitize_model_display_name",
]
