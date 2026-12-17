# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Trajectory Debug View HUD Builder & Data Loader (ADR-014 / ADR-035 / PSL-INV-007).

Reads live conversation transcripts, resolves subagent hierarchies, delegates SQLite
metrics & lineage to `harness.trajectory`, and constructs a dynamic Chrome DevTools
overlay script from modular `harness/gui/assets/` components.
"""

from __future__ import annotations

import importlib.resources
import json
from pathlib import Path
import re
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from harness.gui.trajectory_catalog import (  # noqa: F401
    _SYS_TAG_DEFS,
    _TC_TYPE_NEEDLES,
    _TOOL_CATEGORY_SPEC,
    atc_context_layout,
    build_hud_runtime_payload,
    estimate_tokens,
    xtc_segment_width,
    ytc_layout_pass,
    ztc_row_count,
)
from harness.gui.trajectory_convo_helpers import (
    _extract_conversation_summary,
    get_recent_conversations,
)
from harness.gui.trajectory_hud_steps import (  # noqa: F401
    _compute_honest_breakdown,
    _enrich_and_sort_steps,
    _extract_compaction_summary,
    _extract_cwm,
    _extract_measured_slices,
    _map_to_cortex_type,
    _partition_checkpoints,
)
from harness.trajectory.health import (
    DEFAULT_CONTEXT_WINDOW_TOKENS,
    MODEL_CONTEXT_WINDOW_RULES,
    MODEL_ID_PATTERN,
    TrajectoryMetrics,
    infer_model_context_window,
)
from harness.trajectory.sqlite_reader import parse_step_timestamp, read_db_trajectory_state
from harness.trajectory.transcript_reader import (
    _load_meta_parent,
    extract_spawned_subagents,
    find_transcript_path,
    load_transcript_steps,
)
from harness.utils.context import get_active_brain_dir


def _collect_subagent_details(
    raw_steps: List[Dict[str, Any]],
    conversation_id: str,
    spawned: Dict[str, str],
) -> Dict[str, Tuple[str, str]]:
    """Collects subagent display names and summaries from tool calls and invokeSubagent payloads."""
    details_by_sid: Dict[str, Tuple[str, str]] = {}
    for step in raw_steps:
        for tc in step.get("tool_calls", []):
            args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
            if tc.get("name") in ("invoke_subagent", "swarm", "define_subagent", "send_message", "post_message"):
                combined = f"{tc.get('output', '')} {json.dumps(args)}"
                for m_cid in re.findall(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|[a-zA-Z0-9_-]{8,64})", combined):
                    if m_cid in spawned:
                        details_by_sid[m_cid] = (
                            str(args.get("Role") or args.get("TypeName") or args.get("name") or spawned[m_cid] or f"Subagent {m_cid[:8]}"),
                            str(args.get("Prompt") or args.get("brief") or args.get("objective") or "")[:80],
                        )
        if isinstance(step.get("invokeSubagent"), dict):
            for sub in step["invokeSubagent"].get("subagents", []):
                sid = str(sub.get("conversationId") or sub.get("id") or "").strip("\"' \t\r\n")
                if sid and sid != conversation_id and "\\" not in sid:
                    spawned.setdefault(sid, str(sub.get("role") or sub.get("name") or "subagent"))
                    details_by_sid.setdefault(
                        sid,
                        (str(sub.get("role") or sub.get("name") or f"Subagent {sid[:8]}"), str(sub.get("objective") or "")[:80]),
                    )
    return details_by_sid


def _matches_invoke_subagent_step(obj: Dict[str, Any], conversation_id: str) -> bool:
    """Returns True when a legacy invokeSubagent payload lists conversation_id."""
    inv = obj.get("invokeSubagent")
    if not isinstance(inv, dict):
        return False
    subagents = inv.get("subagents")
    if not isinstance(subagents, list):
        return False
    for sub in subagents:
        if isinstance(sub, dict):
            sid = str(sub.get("conversationId") or sub.get("id") or "").strip("\"' \t\r\n")
            if sid == conversation_id:
                return True
    return False


def _matches_generic_swarm_add(obj: Dict[str, Any], conversation_id: str) -> bool:
    """Returns True when a GENERIC swarm-add step (with Created/Completed At header) spawned conversation_id."""
    if str(obj.get("type") or "").upper() != "GENERIC":
        return False
    content = str(obj.get("content") or "")
    brace = content.find("{")
    if brace <= 0 or "Command output:" in content or "[Message]" in content:
        return False
    prefix_lines = [ln for ln in content[:brace].splitlines() if ln.strip()]
    if not prefix_lines or not all(ln.startswith(("Created At:", "Completed At:")) for ln in prefix_lines):
        return False
    try:
        g_obj = json.loads(content[brace:])
    except (json.JSONDecodeError, ValueError):
        return False
    if not isinstance(g_obj, dict) or g_obj.get("status") != "added":
        return False
    return str(g_obj.get("conversation_id") or g_obj.get("conversationId") or "").strip() == conversation_id


def _line_spawns_conversation(line: str, conversation_id: str, parent_cid: str) -> bool:
    """Returns True when a raw JSONL transcript line is an actual spawn record for conversation_id."""
    if conversation_id not in line:
        return False
    try:
        obj = json.loads(line)
    except (json.JSONDecodeError, ValueError):
        return False
    if not isinstance(obj, dict):
        return False
    if conversation_id in extract_spawned_subagents([obj], parent_cid=parent_cid):
        return True
    return _matches_invoke_subagent_step(obj, conversation_id) or _matches_generic_swarm_add(obj, conversation_id)


def _scan_parent_from_brain(
    base_brain: Path,
    conversation_id: str,
    exclude: Optional[Iterable[str]] = None,
) -> Optional[str]:
    """Scans recent brain transcripts to infer a parent conversation ID from spawn records when metadata is absent."""
    if not base_brain.is_dir():
        return None
    excluded = {conversation_id, ".system_generated"}
    if exclude:
        excluded.update(exclude)
    try:
        dated: List[Tuple[float, Path, Path]] = []
        for d in base_brain.iterdir():
            if d.is_dir() and d.name not in excluded:
                t_log, _ = find_transcript_path(d)
                if t_log and t_log.is_file():
                    try:
                        dated.append((t_log.stat().st_mtime, d, t_log))
                    except OSError:
                        continue
        dated.sort(key=lambda item: item[0], reverse=True)
        for _, d, t_log in dated[:30]:
            try:
                with open(t_log, "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if _line_spawns_conversation(line, conversation_id, d.name):
                            return d.name
            except OSError:
                continue
    except OSError:
        return None
    return None


def _resolve_lineage_and_subagents(
    conversation_id: str,
    raw_steps: List[Dict[str, Any]],
    base_brain: Path,
    parent_id: Optional[str],
) -> Tuple[Optional[str], List[str], List[Dict[str, Any]]]:
    """Resolves parent ID and backslash-free child subagent metadata via SSOT extractor."""
    spawned = extract_spawned_subagents(raw_steps, parent_cid=conversation_id)
    details_by_sid = _collect_subagent_details(raw_steps, conversation_id, spawned)
    subagents: List[str] = []
    subagent_infos: List[Dict[str, Any]] = []

    for sid, default_role in spawned.items():
        clean_sid = sid.strip("\"' \t\r\n")
        if clean_sid != conversation_id and "\\" not in clean_sid and (base_brain / clean_sid).is_dir() and clean_sid not in subagents:
            subagents.append(clean_sid)
            name, summary = details_by_sid.get(clean_sid, (default_role or f"Subagent {clean_sid[:8]}", ""))
            subagent_infos.append({"id": clean_sid, "name": name, "summary": summary})

    meta_parent, _ = _load_meta_parent(base_brain / conversation_id)
    resolved_parent = parent_id or meta_parent
    if resolved_parent is None:
        excluded_ids = {sid.strip("\"' \t\r\n") for sid in spawned} | set(subagents)
        resolved_parent = _scan_parent_from_brain(base_brain, conversation_id, exclude=excluded_ids)
    return resolved_parent, subagents, subagent_infos


def _resolve_session_metadata(
    convo_dir: Path,
    raw_steps: List[Dict[str, Any]],
    db_metrics: TrajectoryMetrics,
) -> Tuple[str, int]:
    """Resolves active model identifier and authoritative max context capacity."""
    session_model = ""
    meta_json: Dict[str, Any] = {}
    meta_path = convo_dir / "meta.json"
    if meta_path.is_file():
        try:
            parsed = json.loads(meta_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(parsed, dict):
                meta_json = parsed
                session_model = str(meta_json.get("model") or meta_json.get("responseModel") or "")
        except (json.JSONDecodeError, OSError, ValueError):
            pass

    for raw in raw_steps:
        raw_meta = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
        content_str = str(raw.get("content") or "")
        if "<USER_SETTINGS_CHANGE>" in content_str:
            m_set = re.search(r"(?:Model Selection|Model)[:\s]+([a-zA-Z0-9_\-\.]+)", content_str, re.I)
            if m_set:
                session_model = m_set.group(1).strip()
        m_cand = (
            raw.get("model") or raw.get("response_model") or raw.get("responseModel")
            or raw_meta.get("model") or raw_meta.get("responseModel")
            or (raw_meta.get("modelUsage") if isinstance(raw_meta.get("modelUsage"), dict) else {}).get("model")
        )
        if isinstance(m_cand, str) and m_cand.strip():
            session_model = m_cand.strip()
    if not session_model and db_metrics.model_name:
        session_model = db_metrics.model_name
    if not session_model:
        for raw in reversed(raw_steps):
            if not isinstance(raw, dict):
                continue
            content_str = str(raw.get("content") or "")
            if content_str:
                m_id = MODEL_ID_PATTERN.search(content_str)
                if m_id:
                    session_model = m_id.group(1).strip()
                    break

    for raw in reversed(raw_steps):
        if isinstance(raw, dict):
            mct = _extract_cwm(raw).get("maxContextTokens") or _extract_cwm(raw).get("max_context_tokens")
            if isinstance(mct, (int, float)) and mct > 0:
                return session_model, int(mct)

    mct_meta = meta_json.get("maxContextTokens") or (
        meta_json.get("contextWindowMetadata") if isinstance(meta_json.get("contextWindowMetadata"), dict) else {}
    ).get("maxContextTokens")
    if isinstance(mct_meta, (int, float)) and mct_meta > 0:
        return session_model, int(mct_meta)

    if db_metrics.has_explicit_max_context and db_metrics.max_context_tokens > 0:
        return session_model, int(db_metrics.max_context_tokens)
    if session_model:
        return session_model, infer_model_context_window(session_model)
    max_ctx = int(db_metrics.max_context_tokens) if db_metrics.max_context_tokens > 0 else DEFAULT_CONTEXT_WINDOW_TOKENS
    return session_model, max_ctx


MAX_INLINE_SUBAGENTS = 8
MAX_INLINE_SUBAGENT_BYTES = 8 * 1024 * 1024


def load_conversation_trajectory(
    conversation_id: str,
    brain_dir: Optional[Path] = None,
    _visited: Optional[Set[str]] = None,
    parent_id: Optional[str] = None,
    max_inline_subagents: int = MAX_INLINE_SUBAGENTS,
    max_inline_bytes: int = MAX_INLINE_SUBAGENT_BYTES,
) -> Dict[str, Any]:
    """Loads trajectory steps, SSOT metrics, and direct child subagents from disk & SQLite."""
    clean_cid = str(conversation_id or "").strip()
    if (
        not clean_cid
        or clean_cid in (".", "..")
        or "/" in clean_cid
        or "\\" in clean_cid
        or "\x00" in clean_cid
        or ".." in clean_cid
    ):
        raise ValueError(f"Invalid conversation_id: {conversation_id!r}")

    base_brain = get_active_brain_dir(brain_dir)
    resolved_base = base_brain.resolve()
    convo_dir = base_brain / clean_cid
    resolved_convo = convo_dir.resolve()
    if resolved_convo == resolved_base or not resolved_convo.is_relative_to(resolved_base):
        raise ValueError(f"Conversation path escapes brain directory: {conversation_id!r}")

    visited = _visited if _visited is not None else set()
    visited.add(clean_cid)

    transcript_path, _ = find_transcript_path(convo_dir)
    raw_steps, raw_line_sizes, ts_map = load_transcript_steps(transcript_path) if transcript_path else ([], [], {})
    db_metrics = read_db_trajectory_state(clean_cid, transcript_timestamps=ts_map)

    resolved_parent_id, subagents, subagent_infos = _resolve_lineage_and_subagents(clean_cid, raw_steps, base_brain, parent_id)
    session_model, max_context_tokens = _resolve_session_metadata(convo_dir, raw_steps, db_metrics)
    steps, explicit_in_positions = _enrich_and_sort_steps(raw_steps, raw_line_sizes, session_model)
    cp_indices = [i for i, s in enumerate(steps) if s.get("type") == "CHECKPOINT"]
    checkpoints_list = _partition_checkpoints(steps, cp_indices)

    total_tokens, cache_tokens, is_provisional, breakdown, sys_slices, tool_slices = _compute_honest_breakdown(
        steps, cp_indices, explicit_in_positions, raw_steps, db_metrics, checkpoints=checkpoints_list, max_context_tokens=max_context_tokens
    )

    burn_rate = db_metrics.burn_rate_tokens_per_min
    if burn_rate <= 0.0:
        active_steps = steps[cp_indices[-1]:] if cp_indices else steps
        samples = [
            (parse_step_timestamp(s.get("created_at") or s.get("timestamp")) or ts_map.get(int(s["step_index"])), int(s.get("input_tokens", 0) + s.get("cache_read_tokens", 0)) or int(s.get("cumulative_tokens", 0)))
            for s in active_steps
        ]
        valid = [(t, tok) for t, tok in samples if t is not None and tok > 0]
        if len(valid) >= 2 and valid[-1][0] > valid[0][0] and valid[-1][1] > valid[0][1]:
            burn_rate = ((valid[-1][1] - valid[0][1]) / (valid[-1][0] - valid[0][0])) * 60.0

    subagent_trajectories: Dict[str, Any] = {}
    if parent_id is None and subagents:
        ranked_sids: List[Tuple[float, int, str]] = []
        for idx, sid in enumerate(subagents):
            if sid in visited:
                continue
            t_path, _ = find_transcript_path(base_brain / sid)
            mtime = 0.0
            if t_path and t_path.is_file():
                try:
                    mtime = t_path.stat().st_mtime
                except OSError:
                    mtime = 0.0
            ranked_sids.append((mtime, idx, sid))
        ranked_sids.sort(key=lambda item: (item[0], item[1]), reverse=True)

        inline_bytes = 0
        for _, _, sid in ranked_sids:
            if len(subagent_trajectories) >= max_inline_subagents:
                break
            try:
                child_traj = load_conversation_trajectory(
                    sid,
                    brain_dir=base_brain,
                    _visited=visited,
                    parent_id=clean_cid,
                )
            except (OSError, ValueError, KeyError, json.JSONDecodeError):
                continue
            child_size = len(json.dumps(child_traj, default=str).encode("utf-8"))
            if inline_bytes + child_size > max_inline_bytes:
                continue
            subagent_trajectories[sid] = child_traj
            inline_bytes += child_size

    return {
        "conversation_id": clean_cid,
        "transcript_path": str(transcript_path or (convo_dir / ".system_generated" / "logs" / "transcript.jsonl")),
        "summary": _extract_conversation_summary(convo_dir, transcript_path or (convo_dir / "transcript.jsonl")),
        "model": session_model,
        "steps": steps,
        "step_count": len(steps),
        "checkpoints": checkpoints_list,
        "checkpoint_index": max(0, len(checkpoints_list) - 1),
        "checkpoint_steps": len(steps) - cp_indices[-1] if cp_indices else len(steps),
        "checkpoint_count": len(cp_indices),
        "parent_id": resolved_parent_id,
        "subagents": subagents,
        "subagent_infos": subagent_infos,
        "subagent_trajectories": subagent_trajectories,
        "total_tokens": total_tokens,
        "max_context_tokens": max_context_tokens,
        "utilization_pct": round(min(100.0, (total_tokens / max_context_tokens) * 100.0), 1) if max_context_tokens > 0 else 0.0,
        "cache_tokens": cache_tokens,
        "is_provisional": is_provisional,
        "burn_rate_tokens_per_min": round(float(burn_rate), 1),
        "velocity_tier": db_metrics.velocity_tier,
        "token_breakdown": breakdown,
        "system_prompt_slices": sys_slices,
        "tool_def_slices": tool_slices,
    }


def _load_hud_template() -> str:
    """Dynamically composes the HUD in-situ JS/CSS template from modular assets (PSL-INV-008)."""
    assets = importlib.resources.files("harness.gui.assets")
    return (
        assets.joinpath("hud.js").read_text(encoding="utf-8")
        .replace("/* __HUD_STYLES__ */", assets.joinpath("hud_styles.css").read_text(encoding="utf-8"), 1)
        .replace("/* __HUD_THEME__ */", assets.joinpath("hud_theme.js").read_text(encoding="utf-8"), 1)
        .replace("/* __HUD_UTILS__ */", assets.joinpath("hud_utils.js").read_text(encoding="utf-8"), 1)
        .replace("/* __HUD_HEADER__ */", assets.joinpath("hud_header.js").read_text(encoding="utf-8"), 1)
        .replace("/* __HUD_CONTEXT_BAR__ */", assets.joinpath("hud_context_bar.js").read_text(encoding="utf-8"), 1)
        .replace("/* __HUD_TIMELINE__ */", assets.joinpath("hud_timeline.js").read_text(encoding="utf-8"), 1)
        .replace("/* __HUD_INSPECTOR__ */", assets.joinpath("hud_inspector.js").read_text(encoding="utf-8"), 1)
        .replace("/* __HUD_DECK__ */", assets.joinpath("hud_deck.js").read_text(encoding="utf-8"), 1)
        .replace("/* __HUD_STREAM__ */", assets.joinpath("hud_stream.js").read_text(encoding="utf-8"), 1)
        .replace("/* __HUD_RPC__ */", assets.joinpath("hud_rpc.js").read_text(encoding="utf-8"), 1)
        .replace("/* __HOTKEY__ */", assets.joinpath("hotkey.js").read_text(encoding="utf-8"), 1)
    )


def build_trajectory_hud_script(
    convo_id: str,
    trajectory_data: Dict[str, Any],
    conversations: List[Dict[str, Any]],
    open_view: bool = True,
    toggle: bool = False,
    connect_rpc_port: Optional[int] = None,
    connect_rpc_url: Optional[str] = None,
) -> str:
    """Builds the complete self-contained in-situ DOM injection script for the Trajectory Debug View HUD."""
    payload = {
        "initialData": trajectory_data,
        "conversationList": conversations,
        "shouldOpen": open_view,
        "isToggle": toggle,
        "connectRpcPort": connect_rpc_port,
        "connectRpcUrl": connect_rpc_url,
        **build_hud_runtime_payload(),
    }
    return _load_hud_template().replace("const __PAYLOAD__ = null;", f"const __PAYLOAD__ = {json.dumps(payload)};", 1)
