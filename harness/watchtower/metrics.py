# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Watchtower v2 transcript metrics cache, 24h aggregation, Vibe & AI Psychosis scoring."""

from __future__ import annotations

from collections import OrderedDict
import datetime
import json
import math
from pathlib import Path
import re
import time
from typing import Any

from harness.trajectory.quota_pricing import (
    compute_tier_5h_pct,
    estimate_call_cost_usd,
    resolve_model_pricing,
)

MAX_TRANSCRIPT_CACHE = 512
MAX_SAFETY_BLOCK_EVENTS = 256
THIRD_PARTY_CACHE_TTL_S = 300
THIRD_PARTY_CACHE_WARN_S = 60
CLAUDE_CACHE_WRITE_MULTIPLIER = 1.25
CLAUDE_CACHE_READ_MULTIPLIER = 0.10
_THIRD_PARTY_CLAUDE_RE = re.compile(r"(?:claude|anthropic|sonnet|opus|haiku)", re.IGNORECASE)
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_CROSSTALK_SRC_RE = re.compile(r"(?:from|source|parent)[^\n]{0,40}?(" + UUID_RE.pattern + r")", re.IGNORECASE)
_CROSSTALK_HOP_RE = re.compile(r"\[CROSSTALK-HOP:\s*(\d+)")
_CROSSTALK_BLOCK_RE = re.compile(r"\[CROSSTALK-V1\].*?\[/CROSSTALK-V1\]", re.DOTALL | re.IGNORECASE)
_CROSSTALK_META_LINE_RE = re.compile(
    r"^(?:from_cid|from_project|to_project|target_project|from|source|parent|intent|hop|role_hint|group_id|lineage|project_lineage|audit_project_lineage|artifacts)\s*:",
    re.IGNORECASE,
)
_GENERIC_HEADING_RE = re.compile(r"^#{1,6}\s*(?:summary|context|task|brief|mission|background)\s*$", re.IGNORECASE)
_ROLE_TAG_RE = re.compile(r"\[AGYIS-ROLE:\s*[^\]]+\]\s*", re.IGNORECASE)
_USER_REQUEST_RE = re.compile(r"<USER_REQUEST>(.*?)(?:</USER_REQUEST>|$)", re.DOTALL)
_SAFETY_BLOCK_RE = re.compile(
    r"blocked\s+by\s+(?:content\s+safety\s+filters?|gemini'?s\s+filters?)",
    re.IGNORECASE,
)


def local_tz() -> datetime.tzinfo:
    """Return the host system's active local timezone without hardcoding offsets."""
    return datetime.datetime.now().astimezone().tzinfo or datetime.timezone.utc


def parse_iso(ts: str | None) -> float | None:
    """Parse an ISO-8601 timestamp string into a POSIX float, or None on invalid input."""
    if not ts or not isinstance(ts, str):
        return None
    try:
        return datetime.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def fmt_age(seconds: float) -> str:
    """Format an elapsed duration in seconds into a compact human-readable string."""
    sec = max(0, int(seconds))
    if sec < 60:
        return f"{sec}s"
    mins = sec // 60
    if mins < 60:
        return f"{mins}m"
    hrs, rem = divmod(mins, 60)
    return f"{hrs}h{rem:02d}m" if hrs < 48 else f"{hrs // 24}d{hrs % 24}h"


def fmt_tokens_m(tokens_m: float | int | None) -> str:
    """Format a token count in millions into a compact M/B/T display string."""
    if tokens_m is None or isinstance(tokens_m, bool):
        return "--"
    try:
        val = float(tokens_m)
    except (TypeError, ValueError):
        return "--"
    if not math.isfinite(val) or val < 0:
        return "--"
    if val >= 1_000_000.0 or round(val / 1_000.0, 2) >= 1_000.0:
        return f"{val / 1_000_000.0:.2f}T"
    if round(val, 1) >= 1_000.0:
        return f"{val / 1_000.0:.2f}B"
    return f"{val:.1f}M"


def safe_mtime(path: Path) -> float:
    """Return file mtime as float, or 0.0 when inaccessible or absent."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def compute_vibe_score(cache_hit_pct: float, sleep_hours: int, p0_count: int, steps_24h: int) -> dict[str, Any]:
    """Positive-reinforcement score blending agentic efficiency and operator rest."""
    eff_pts = min(40.0, (cache_hit_pct / 95.0) * 40.0) + (
        15.0 if steps_24h >= 200 else (steps_24h / 200.0) * 15.0
    )
    if 6 <= sleep_hours <= 12:
        rest_pts, rest_label = 45.0, "Recharged"
    elif sleep_hours > 12:
        rest_pts, rest_label = 42.0, "Deep Rest"
    elif sleep_hours >= 4:
        rest_pts, rest_label = 36.0, "Rested"
    elif sleep_hours >= 1:
        rest_pts, rest_label = 26.0, "Power Nap"
    else:
        rest_pts, rest_label = 18.0, "No-Sleep Grind"

    penalty = min(8.0, p0_count * 2.5)
    score = int(round(max(50.0, min(100.0, eff_pts + rest_pts - penalty))))
    return {"score": score, "sleep_hours": sleep_hours, "label": rest_label}


def compute_ai_psychosis(
    steps_24h: int, total_tokens_m: float, active_transcripts_24h: int,
    sleep_hours: int, max_gen: int, commits_24h: int,
) -> dict[str, Any]:
    """Playful half-funny, half-serious AI Psychosis Index (0-100) from live 24h telemetry."""
    tok_pts = min(35.0, (total_tokens_m / 600.0) * 35.0)
    swarm_pts = min(28.0, (active_transcripts_24h / 120.0) * 28.0)
    chain_pts = min(15.0, max(0, max_gen - 1) * 5.0)
    step_pts = min(14.0, (steps_24h / 12000.0) * 14.0)
    sleep_mod = 10.0 if sleep_hours == 0 else (6.0 if sleep_hours < 4 else (0.0 if sleep_hours < 7 else -6.0))
    score = int(round(max(0.0, min(100.0, tok_pts + swarm_pts + chain_pts + step_pts + sleep_mod))))

    tok_label = fmt_tokens_m(total_tokens_m)
    if score >= 90:
        tier, short_tier = "Full Singularity", "Singularity"
        tooltip = (
            f"{active_transcripts_24h} agents, Gen-{max_gen} batons & {tok_label} tok on {sleep_hours}h sleep — "
            "one prompt away from claiming your subagents as tax dependents. Hydrate, ship, and close the lid."
        )
    elif score >= 75:
        tier, short_tier = "Terminal Velocity", "Term. Vel."
        tooltip = (
            f"{active_transcripts_24h} agents & {tok_label} tok ({commits_24h} commits/24h) — "
            "building at light speed; dangerously close to naming pets after context windows. Guard your sleep block."
        )
    elif score >= 50:
        tier, short_tier = "Orchestrator Brain", "Orchestrator"
        sleep_note = (
            f"{sleep_hours}h real sleep kept the psychosis clinically productive."
            if sleep_hours >= 7
            else f"only {sleep_hours}h sleep buffer — don't let the swarm outpace your cortex."
        )
        tooltip = (
            f"{active_transcripts_24h} agents, Gen-{max_gen} batons & {tok_label} tok/24h — "
            f"you're treating LLMs like a distributed OS, and {sleep_note}"
        )
    elif score >= 25:
        tier, short_tier = "Prompt Curious", "Prompting"
        tooltip = (
            f"{active_transcripts_24h} agents & {tok_label} tok/24h — "
            "healthy human-in-the-loop cadence. Still remembers how to write a for-loop by hand."
        )
    else:
        tier, short_tier = "Grass Touched", "Grounded"
        tooltip = (
            f"Just {tok_label} tok across {active_transcripts_24h} transcripts — "
            "either touching actual grass or debugging hardware in silence. Respect."
        )

    return {
        "score": score, "tier": tier, "short_tier": short_tier, "tooltip": tooltip,
        "signals": {"agents_24h": active_transcripts_24h, "max_gen": max_gen, "tokens_m": total_tokens_m, "sleep_hours": sleep_hours},
    }


def _read_meta_json(tf: Path) -> tuple[bool, str | None, str]:
    """Read optional conversation meta.json for subagent parent ID and title."""
    candidates = [tf.parent / "meta.json"]
    if ".system_generated" in tf.parts:
        idx = tf.parts.index(".system_generated")
        if idx > 0:
            candidates.insert(0, Path(*tf.parts[:idx]) / "meta.json")
    for meta_path in candidates:
        if not meta_path.is_file():
            continue
        try:
            mdata = json.loads(meta_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        if not isinstance(mdata, dict):
            continue
        pid = mdata.get("parent_conversation_id") or mdata.get("parentConversationId")
        title_raw = mdata.get("title") or mdata.get("summary")
        return bool(pid), (str(pid) if pid else None), (str(title_raw).strip()[:72] if title_raw else "")
    return False, None, ""


def _extract_crosstalk_and_title(raw: str, cid: str, current_title: str) -> tuple[str | None, int | None, str]:
    """Extract [CROSSTALK-V1] source UUID, hop number, and fallback title from USER_INPUT."""
    crosstalk_from: str | None = None
    crosstalk_hop: int | None = None
    first_title = current_title
    if "[CROSSTALK-V1]" in raw:
        m_src = _CROSSTALK_SRC_RE.search(raw)
        if m_src:
            crosstalk_from = m_src.group(1)
        else:
            m_any = UUID_RE.search(raw)
            if m_any and m_any.group(0) != cid:
                crosstalk_from = m_any.group(0)
        m_hop = _CROSSTALK_HOP_RE.search(raw)
        if m_hop:
            crosstalk_hop = int(m_hop.group(1))
    if not first_title:
        m_req = _USER_REQUEST_RE.search(raw)
        clean = (m_req.group(1) if m_req else raw).strip()
        if "[CROSSTALK-V1]" in clean:
            stripped_block = _CROSSTALK_BLOCK_RE.sub("", clean).strip()
            if stripped_block:
                clean = stripped_block
        clean = _ROLE_TAG_RE.sub("", clean)
        for ln in clean.splitlines():
            ln = ln.strip()
            if not ln or ln.startswith(("[CROSSTALK", "[/CROSSTALK", "<")):
                continue
            if _CROSSTALK_META_LINE_RE.match(ln) or _GENERIC_HEADING_RE.match(ln):
                continue
            first_title = ln.lstrip("#").strip()[:72]
            if first_title:
                break
    return crosstalk_from, crosstalk_hop, first_title


def _event_has_error(tev: dict[str, Any]) -> bool:
    """Return True if a single transcript event or its tool calls report an error."""
    etype = str(tev.get("type") or "").upper()
    if etype in ("ERROR_MESSAGE", "CORTEX_STEP_TYPE_ERROR_MESSAGE"):
        return True
    if "ERROR" in str(tev.get("status") or "").upper():
        return True
    return any("ERROR" in str(tc.get("status") or "").upper() for tc in (tev.get("tool_calls") or ()))


def _analyze_tail_events(tail_events: list[dict[str, Any]]) -> tuple[bool, bool]:
    """Detect active pending ask_question prompt and unrecovered terminal error from transcript tail."""
    non_sys = [tev for tev in tail_events if tev.get("type") != "SYSTEM_MESSAGE"]
    if not non_sys:
        return False, False

    last_ask_idx = -1
    ask_resolved = False
    for idx, tev in enumerate(non_sys):
        for tc in tev.get("tool_calls") or ():
            if tc.get("name") == "ask_question":
                last_ask_idx = idx
                tc_status = str(tc.get("status") or "").upper()
                ask_resolved = tc_status in ("DONE", "COMPLETED", "CANCELED", "CANCELLED", "ERROR", "FAILED")

    # Answering ask_question emits GENERIC (DONE) or USER_INPUT followed by PLANNER_RESPONSE,
    # so ask_question is only awaiting operator input if it is on the latest non-system step.
    awaiting_answer = last_ask_idx == (len(non_sys) - 1) and not ask_resolved

    # Only treat a thread as errored if the latest non-system step is unrecovered.
    # If the agent subsequently ran a clean PLANNER_RESPONSE / USER_INPUT, the error recovered.
    latest = non_sys[-1]
    recent_error = _event_has_error(latest)
    return awaiting_answer, recent_error


def _is_safety_block_event(etype: str, ev: dict[str, Any]) -> bool:
    """Return True when an ERROR_MESSAGE step reports a Gemini output content-safety filter block."""
    if etype not in ("ERROR_MESSAGE", "CORTEX_STEP_TYPE_ERROR_MESSAGE"):
        return False
    for key in ("content", "error", "error_message", "errorMessage"):
        val = ev.get(key)
        if isinstance(val, str) and _SAFETY_BLOCK_RE.search(val):
            return True
        if isinstance(val, dict):
            msg = val.get("message") or val.get("error")
            if isinstance(msg, str) and _SAFETY_BLOCK_RE.search(msg):
                return True
    return False


def _parse_transcript_file(cid: str, tf: Path, st: Any, now_ts: float) -> dict[str, Any]:
    """Parse a single transcript JSONL file into Watchtower metrics & lineage metadata."""
    is_subagent, parent_id, first_title = _read_meta_json(tf)
    crosstalk_from: str | None = None
    crosstalk_hop: int | None = None
    events_30h: list[tuple[float, int, int, int, int]] = []
    safety_block_ts_30h: list[float] = []
    tail_events: list[dict[str, Any]] = []
    total_steps = 0
    first_ts = last_ts = st.st_mtime
    keep_after = now_ts - 30 * 3600
    first_user_checked = False
    last_model = ""
    latest_context_tokens = 0
    last_model_ts = 0.0

    with tf.open("r", encoding="utf-8", errors="replace") as handle:
        for idx, raw_line in enumerate(handle):
            line = raw_line.strip()
            if not line:
                continue
            total_steps += 1
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue

            if idx < 5:
                meta = ev.get("_meta") if isinstance(ev.get("_meta"), dict) else {}
                pid = (
                    ev.get("parent_conversation_id") or ev.get("parentConversationId")
                    or ev.get("parent_id") or meta.get("antigravity.google/root_conversation_id")
                )
                if pid and str(pid) != cid:
                    is_subagent, parent_id = True, str(pid)

            etype = str(ev.get("type") or "")
            if etype == "USER_INPUT" and not first_user_checked:
                first_user_checked = True
                crosstalk_from, crosstalk_hop, first_title = _extract_crosstalk_and_title(str(ev.get("content") or ""), cid, first_title)

            ets = parse_iso(ev.get("created_at"))
            in_t = int(ev.get("input_tokens") or 0)
            cr_t = int(ev.get("cache_read_tokens") or 0)
            ev_model = ev.get("model") or ev.get("model_name") or ev.get("model_id")
            if not ev_model and isinstance(ev.get("metadata"), dict):
                ev_model = ev["metadata"].get("model") or ev["metadata"].get("model_name")
            if isinstance(ev_model, str) and ev_model.strip():
                last_model = ev_model.strip()
                if ets is not None:
                    last_model_ts = ets
            ev_ctx = int(ev.get("context_tokens") or 0)
            turn_ctx = ev_ctx if ev_ctx > 0 else (in_t + cr_t)
            if turn_ctx > 0:
                latest_context_tokens = turn_ctx
                if ets is not None:
                    last_model_ts = ets

            if ets is not None:
                if total_steps == 1 or ets < first_ts:
                    first_ts = ets
                last_ts = ets
                if ets >= keep_after:
                    events_30h.append((
                        ets, in_t, cr_t,
                        int(ev.get("output_tokens") or 0), int(ev.get("thought_tokens") or 0),
                    ))
                    if _is_safety_block_event(etype, ev):
                        safety_block_ts_30h.append(ets)
                        if len(safety_block_ts_30h) > MAX_SAFETY_BLOCK_EVENTS:
                            safety_block_ts_30h.pop(0)

            tail_events.append({
                "type": etype, "status": ev.get("status"),
                "tool_calls": [{"name": tc.get("name"), "status": tc.get("status")} for tc in (ev.get("tool_calls") or []) if isinstance(tc, dict)],
            })
            if len(tail_events) > 25:
                tail_events.pop(0)

    awaiting_answer, recent_error = _analyze_tail_events(tail_events)
    return {
        "cid": cid, "is_subagent": is_subagent, "parent_id": parent_id,
        "crosstalk_from": crosstalk_from, "crosstalk_hop": crosstalk_hop,
        "first_title": first_title, "total_steps": total_steps,
        "first_ts": first_ts, "last_ts": last_ts, "mtime": st.st_mtime,
        "model": last_model, "latest_context_tokens": latest_context_tokens,
        "last_model_ts": last_model_ts or last_ts,
        "awaiting_answer": awaiting_answer, "recent_error": recent_error,
        "events_30h": events_30h, "safety_block_ts_30h": safety_block_ts_30h,
    }


class TranscriptMetricsCache:
    """Bounded LRU cache keyed by cid with (st_mtime_ns, st_size) invalidation."""

    def __init__(self, max_entries: int = MAX_TRANSCRIPT_CACHE) -> None:
        self._max_entries = max(1, int(max_entries))
        self._entries: OrderedDict[str, tuple[int, int, dict[str, Any]]] = OrderedDict()

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, cid: object) -> bool:
        return cid in self._entries

    def clear(self) -> None:
        self._entries.clear()

    def snapshot_entries(self) -> dict[str, dict[str, Any]]:
        """Return a shallow mapping of currently cached cid -> parsed transcript info."""
        return {cid: entry[2] for cid, entry in self._entries.items()}

    def get_or_parse(self, cid: str, tf: Path, *, now_ts: float | None = None) -> dict[str, Any]:
        """Return cached transcript metadata if (mtime_ns, size) unchanged, else re-parse."""
        st = tf.stat()
        cached = self._entries.get(cid)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            self._entries.move_to_end(cid)
            return cached[2]

        parsed = _parse_transcript_file(cid, tf, st, time.time() if now_ts is None else now_ts)
        self._entries[cid] = (st.st_mtime_ns, st.st_size, parsed)
        self._entries.move_to_end(cid)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
        return parsed


def aggregate_24h_metrics(
    parsed_by_cid: dict[str, dict[str, Any]], now_ts: float, max_gen: int = 1, commits_24h: int = 0
) -> dict[str, Any]:
    """Aggregate trailing-24h token, step, cache-hit, and hourly-sleep metrics."""
    tz = local_tz()
    cut_24h = now_ts - 24 * 3600
    end_hr = datetime.datetime.fromtimestamp(now_ts, tz=tz).replace(minute=0, second=0, microsecond=0)
    bucket_keys = [(end_hr - datetime.timedelta(hours=23 - i)).strftime("%m-%d %H") for i in range(24)]
    hourly_steps = {k: 0 for k in bucket_keys}

    tot_in = tot_cr = tot_out = tot_th = tot_steps = active_tx_24h = safety_blocks_24h = 0
    for info in parsed_by_cid.values():
        had_24h = False
        for ets, in_t, cr_t, out_t, th_t in info.get("events_30h") or ():
            if ets < cut_24h:
                continue
            had_24h = True
            tot_steps += 1
            tot_in += in_t
            tot_cr += cr_t
            tot_out += out_t
            tot_th += th_t
            bkey = datetime.datetime.fromtimestamp(ets, tz=tz).strftime("%m-%d %H")
            if bkey in hourly_steps:
                hourly_steps[bkey] += 1
        for sb_ts in info.get("safety_block_ts_30h") or ():
            if sb_ts >= cut_24h:
                safety_blocks_24h += 1
        if had_24h:
            active_tx_24h += 1

    hourly_24h = [[k.split()[1], hourly_steps[k], "sleep" if hourly_steps[k] == 0 else "active"] for k in bucket_keys]
    idle_hours = sum(1 for _, st_count, _ in hourly_24h if st_count == 0)
    longest_rest = cur_rest = 0
    for _, st_count, _ in hourly_24h:
        if st_count == 0:
            cur_rest += 1
            if cur_rest > longest_rest:
                longest_rest = cur_rest
        else:
            cur_rest = 0
    grand_tok = tot_in + tot_cr + tot_out + tot_th
    total_tokens_m = round(grand_tok / 1e6, 1)
    hit_pct = round((tot_cr / (tot_in + tot_cr) * 100.0), 1) if (tot_in + tot_cr) else 0.0
    return {
        "total_tokens": grand_tok, "total_tokens_m": total_tokens_m,
        "total_tokens_display": fmt_tokens_m(total_tokens_m),
        "input_tokens_m": round(tot_in / 1e6, 1), "cache_read_m": round(tot_cr / 1e6, 1),
        "output_tokens_m": round(tot_out / 1e6, 1), "cache_hit_pct": hit_pct,
        "commits_24h": commits_24h, "steps_24h": tot_steps,
        "active_transcripts_24h": active_tx_24h, "max_gen": max_gen,
        "sleep_hours": longest_rest,
        "idle_hours": idle_hours,
        "safety_blocks_24h": safety_blocks_24h,
        "hourly_24h": hourly_24h,
    }


def _is_3p_claude_model(model_id: str | None) -> bool:
    """Return True strictly for 3P Claude/Anthropic models subject to the hard 300s KV TTL."""
    raw = str(model_id or "").strip()
    if not raw:
        return False
    if _THIRD_PARTY_CLAUDE_RE.search(raw):
        return True
    return resolve_model_pricing(raw).pool == "3p"


def compute_3p_cache_ttl(
    model_id: str | None,
    last_step_epoch_s: float | None,
    now_s: float | None,
    context_tokens: int,
) -> dict[str, Any] | None:
    """Compute zero-token 3P Claude 300s KV-cache TTL countdown or cold rewrite cost delta.

    Returns ``None`` for Gemini or non-3P models (which survive >300s) and when
    ``last_step_epoch_s`` is unavailable.
    """
    if not _is_3p_claude_model(model_id):
        return None
    if last_step_epoch_s is None or isinstance(last_step_epoch_s, bool):
        return None
    try:
        last_ep = float(last_step_epoch_s)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(last_ep) or last_ep <= 0.0:
        return None
    # Tolerate millisecond epochs cleanly if callers pass JS timestamps.
    if last_ep > 1e12:
        last_ep /= 1000.0

    eff_now = time.time() if now_s is None else float(now_s)
    if not math.isfinite(eff_now):
        eff_now = time.time()
    elif eff_now > 1e12:
        eff_now /= 1000.0

    pricing = resolve_model_pricing(str(model_id or ""))
    write_per_m = (
        pricing.cache_write_per_m
        if pricing.cache_write_per_m > 0.0
        else pricing.input_per_m * CLAUDE_CACHE_WRITE_MULTIPLIER
    )
    read_per_m = (
        pricing.cache_read_per_m
        if pricing.cache_read_per_m > 0.0
        else pricing.input_per_m * CLAUDE_CACHE_READ_MULTIPLIER
    )

    elapsed_s = max(0.0, eff_now - last_ep)
    remaining_s = max(0.0, float(THIRD_PARTY_CACHE_TTL_S) - elapsed_s)
    tokens = max(0, int(context_tokens or 0))
    rewrite_delta_usd = round((tokens * max(0.0, write_per_m - read_per_m)) / 1_000_000.0, 4)
    is_cold = remaining_s <= 0.0
    rem_int = 0 if is_cold else int(math.ceil(remaining_s))
    mins, secs = divmod(rem_int, 60)
    countdown = f"{mins:02d}:{secs:02d}"
    state = "cold" if is_cold else ("warning" if remaining_s <= THIRD_PARTY_CACHE_WARN_S else "warm")
    label = f"COLD (+${rewrite_delta_usd:.2f} rewrite)" if is_cold else f"3P CACHE {countdown}"
    return {
        "active": True,
        "model": pricing.family,
        "pool": "3p",
        "ttl_seconds": THIRD_PARTY_CACHE_TTL_S,
        "elapsed_seconds": round(elapsed_s, 1),
        "remaining_seconds": round(remaining_s, 1),
        "countdown": countdown,
        "is_cold": is_cold,
        "state": state,
        "context_tokens": tokens,
        "rewrite_delta_usd": rewrite_delta_usd,
        "write_per_m_usd": write_per_m,
        "read_per_m_usd": read_per_m,
        "label": label,
    }


def estimate_fork_cold_prefill(
    model_id: str | None,
    context_tokens: int,
    *,
    tier: str | None = None,
) -> dict[str, Any]:
    """Compute exact zero-token cold re-prefill token & USD cost warning for forking a warm session.

    Empirical Antigravity finding: `fork` inherits 0% conversation KV cache, so the full
    context window is re-prefilled cold on Turn 1 of the forked branch.
    """
    raw_model = str(model_id or "").strip()
    pricing = resolve_model_pricing(raw_model)
    tokens = max(0, int(context_tokens or 0))
    cold_cost_usd = round(estimate_call_cost_usd(raw_model, tokens, 0, 0, 0), 4)
    warm_cost_usd = round(estimate_call_cost_usd(raw_model, 0, tokens, 0, 0), 4)
    extra_cost_usd = round(max(0.0, cold_cost_usd - warm_cost_usd), 4)
    tier_5h = compute_tier_5h_pct(
        cold_cost_usd if pricing.pool == "gemini" else 0.0,
        cold_cost_usd if pricing.pool == "3p" else 0.0,
        tier=tier,
    )
    label = (
        f"FORK COLD: {tokens:,} tok (+${extra_cost_usd:.2f} vs warm · ${cold_cost_usd:.2f} prefill)"
        if tokens > 0
        else "FORK COLD: 0 tok ($0.00)"
    )
    warning = (
        f"Fork inherits 0% KV cache: {tokens:,} tokens cold re-prefill "
        f"(~${cold_cost_usd:.4f} total, +${extra_cost_usd:.4f} extra vs warm cache)."
        if tokens > 0
        else ""
    )
    return {
        "model": pricing.family,
        "pool": pricing.pool,
        "context_tokens": tokens,
        "inherited_cache_pct": 0.0,
        "cold_prefill_tokens": tokens,
        "cold_cost_usd": cold_cost_usd,
        "warm_cost_usd": warm_cost_usd,
        "extra_cost_usd": extra_cost_usd,
        "tier_5h_pct": tier_5h,
        "label": label,
        "warning": warning,
    }
