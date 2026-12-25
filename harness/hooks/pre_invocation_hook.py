# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Harness: PreInvocation Lifecycle Hook & Role-Tailored Compaction Advisory (#83, #109, #110).

Fail-Open Invariants:
- Read-only SQLite access delegated to `harness.trajectory` SSOT.
- Emits valid protojson: `{"injectSteps": []}` or nested `{"systemMessage": {"systemMessage": ..., "metadata": {}}}`.
- Process always exits 0.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
import sqlite3
import sys
import time
import traceback
from typing import Any, Dict, List, Optional, Tuple, Union

from harness.hooks.compaction_advisory import (
    evaluate_red_zone_advisory,
    evaluate_safety_retry_advisory,
    load_compaction_alert_state as _load_compaction_alert_state,
    load_role_prompt_state as _load_role_prompt_state,
    save_compaction_alert_state as _save_compaction_alert_state,
    save_role_prompt_state as _save_role_prompt_state,
    should_emit_horizon_advisory as _should_emit_horizon_advisory,
)
from harness.hooks.pre_invocation_steps import (  # noqa: F401 - re-exported for test contracts
    DEFAULT_CHECKPOINT_MAX_AGE_MINS,
    DEFAULT_COMPACTION_ADVISORY_THRESHOLD,
    DEFAULT_SQLITE_TIMEOUT,
    _PROMPT_KEYS,
    _build_pinning_and_reanchor_steps,
    _detect_post_compaction,
    _has_indexed_re_workspace,
    _has_native_compaction_marker,
    _is_checkpoint_stale,
    _is_compact_slash_command,
    _maybe_emit_horizon_advisory,
    _parse_int_field,
    _refresh_checkpoint_on_compact,
    _resolve_context_budget,
    _resolve_stage_and_step,
    _sanitize_wakeup_envelope_for_workspace,
    extract_prompt_text,
    get_compaction_advisory_threshold,
    get_compaction_sqlite_timeout,
)
from harness.hooks.role_pinning import (  # noqa: F401 - re-exported for test contracts
    NATIVE_SYSTEM_SLASH_COMMANDS,
    build_compaction_advisory,
    build_post_compaction_persona_prompt,
    build_role_persona_prompt,
    check_pillar_1_intent,
    check_pillar_2_behavior,
    check_pillar_3_explicit_role,
    classify_agent_role,
    classify_agent_role_details,
    has_parent_conversation,
    is_native_slash_command,
    load_sticky_role_state,
    resolve_cid_state_dir,
    resolve_conv_and_brain,
    save_sticky_role_state,
)
from harness.hooks.session_start_hook import (
    MAX_PAYLOAD_BYTES,
    _build_update_notice_step,
    _drain_cid_pending_steps,
    _parse_payload,
    _resolve_workspace,
    evaluate_session_start,
    is_session_start_event,
)
from harness.hooks.wire_compat import (
    build_system_message_step,
    build_user_only_strip_step,
    format_regent_status_strip,
    read_hook_stdin,
    read_mcp_pruner_totals,
)
from harness.trajectory import (  # noqa: F401 - re-exported for test contracts
    CONTEXT_WINDOW_TOKENS,
    ROLE_DEEP_EXECUTION,
    ROLE_FLIGHT_DIRECTOR,
    ROLE_FORENSIC_AUDITOR,
    ROLE_SWARM_ORCHESTRATOR,
    SOFT_CHECKPOINT_STEP_ADVISORY,
    get_scaled_step_horizon,
    get_scaled_thresholds,
    infer_model_context_window,
    normalize_cid,
    normalize_role_str,
    read_db_trajectory_state,
    resolve_checkpoint_invocation_count,
    resolve_checkpoint_step_count,
)
from harness.utils.context import extract_payload_root_conversation_id, is_child_from_root_conversation_id
from harness.utils.sqlite import get_db_connection
from harness.utils.state import atomic_write_json, get_state_dir, sanitize_conv_id

MCP_MILESTONE_BUCKET_BYTES: int = 51_200

EXECUTIONER_HORIZON_STEPS: int = SOFT_CHECKPOINT_STEP_ADVISORY

CALIBRATION_METADATA: Dict[str, Any] = {
    "calibrated_threshold": 230_000,
    "compaction_trigger_min": 227_529,
    "compaction_trigger_max": 262_127,
    "compaction_trigger_avg": 245_941,
    "safety_runway_tokens": 15_941,
    "estimated_runway_turns": "3-6 turns",
    "danger_zone_velocity_per_turn": "2,500 - 4,800 tokens",
}

_ORIG_CLASSIFY_AGENT_ROLE = classify_agent_role
_normalize_role_str = normalize_role_str


def _build_mcp_savings_milestone_strip(
    conv_id: str,
    state_dir: Optional[Path],
    *,
    is_subagent: bool = False,
) -> Optional[Dict[str, Any]]:
    """Emits a zero-token strip whenever cumulative saved_chars crosses a 50 KiB bucket."""
    if is_subagent or not conv_id or conv_id == "default":
        return None
    eff_state = state_dir if state_dir is not None else get_state_dir()
    saved_chars, orig_chars, spills = read_mcp_pruner_totals(state_dir=eff_state)
    global_state = get_state_dir()
    if saved_chars == 0 and global_state != eff_state:
        saved_chars, orig_chars, spills = read_mcp_pruner_totals(state_dir=global_state)
    bucket = saved_chars // MCP_MILESTONE_BUCKET_BYTES
    if bucket <= 0:
        return None
    marker = eff_state / f".regent_mcp_milestone_{sanitize_conv_id(conv_id)}.json"
    last_bucket = 0
    if marker.is_file():
        try:
            raw = json.loads(marker.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(raw, dict):
                last_bucket = int(raw.get("bucket") or 0)
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            last_bucket = 0
    if bucket <= last_bucket:
        return None
    pct = (saved_chars / orig_chars * 100.0) if orig_chars > 0 else 0.0
    strip = format_regent_status_strip(
        mcp_saved_bytes=saved_chars,
        mcp_saved_pct=pct,
        spills_prevented=spills,
    )
    if not strip:
        return None
    try:
        atomic_write_json(marker, {
            "bucket": bucket,
            "saved_chars": saved_chars,
            "updated_at": time.time(),
        })
    except OSError:
        return None
    return build_user_only_strip_step(strip)


def _build_fleet_status_strip(
    conv_id: str,
    payload: Dict[str, Any],
    state_dir: Optional[Path],
    workspace_dir: Optional[Path],
    *,
    is_subagent: bool = False,
) -> Optional[Dict[str, Any]]:
    """Emits a zero-token Fleet status pill when an active fleet matches conv_id with unread/harvest events."""
    if is_subagent or not conv_id or conv_id == "default":
        return None
    try:
        from harness.fleet.board_db import resolve_board_db_path
        from harness.fleet.mcp_tools import OPEN_BOARD_PILL, is_fleet_board_enabled

        if not is_fleet_board_enabled(workspace_root=workspace_dir):
            return None
        db_path = resolve_board_db_path()
        if not db_path.is_file():
            return None

        eff_state = state_dir if state_dir is not None else get_state_dir()
        marker = eff_state / f".regent_fleet_strip_{sanitize_conv_id(conv_id)}.json"
        last_fleet_id, last_seq, last_hid, shown_init = "", 0, 0, False
        if marker.is_file():
            try:
                raw = json.loads(marker.read_text(encoding="utf-8", errors="ignore"))
                if isinstance(raw, dict):
                    last_fleet_id = str(raw.get("fleet_id") or "")
                    last_seq = int(raw.get("last_seq") or 0)
                    last_hid = int(raw.get("last_harvest_id") or 0)
                    shown_init = bool(raw.get("shown_initial", False))
            except (OSError, json.JSONDecodeError, ValueError, TypeError):
                last_fleet_id, last_seq, last_hid, shown_init = "", 0, 0, False

        with contextlib.closing(
            get_db_connection(db_path, timeout=0.5, row_factory=True, read_only=True, wal_mode=False)
        ) as conn:
            f_row = conn.execute(
                "SELECT fleet_id FROM fleets WHERE status = 'active' AND coordinator_cid = ? ORDER BY updated_at DESC LIMIT 1",
                (conv_id,),
            ).fetchone()
            if f_row is None:
                return None
            fid = str(f_row["fleet_id"])
            if last_fleet_id != fid:
                last_seq, last_hid, shown_init = 0, 0, False

            c_row = conn.execute(
                "SELECT last_read_seq FROM fleet_members WHERE fleet_id = ? AND lower(name) = 'coordinator' LIMIT 1",
                (fid,),
            ).fetchone()
            base_seq = max(last_seq, int(c_row["last_read_seq"] or 0) if c_row is not None else 0)
            msg_rows = conn.execute(
                "SELECT seq, kind, mentions_json FROM fleet_messages "
                "WHERE fleet_id = ? AND seq > ? AND lower(agent) != 'coordinator' ORDER BY seq DESC LIMIT 50",
                (fid, base_seq),
            ).fetchall()
            h_rows = conn.execute(
                "SELECT id FROM fleet_harvests "
                "WHERE fleet_id = ? AND id > ? AND lower(status) IN ('landed', 'failed') ORDER BY id ASC LIMIT 20",
                (fid, last_hid),
            ).fetchall()

        unread_cnt, max_seq = 0, base_seq
        for m in msg_rows:
            seq = int(m["seq"] or 0)
            kind = str(m["kind"] or "").lower()
            parsed: Dict[str, Any] = {}
            try:
                raw_m = json.loads(str(m["mentions_json"] or "{}"))
                if isinstance(raw_m, dict):
                    parsed = raw_m
            except json.JSONDecodeError:
                parsed = {}
            mentions = {str(x).lower() for x in (parsed.get("mentions") or ())}
            ch_mentions = [str(c).lower() for c in (parsed.get("channel_mentions") or ()) if str(c).lower() != "main"]
            if kind in {"done", "stall"} or "coordinator" in mentions or bool(parsed.get("broadcast")) or bool(ch_mentions):
                unread_cnt += 1
                max_seq = max(max_seq, seq)

        harvest_cnt = len(h_rows)
        max_hid = max((int(r["id"] or 0) for r in h_rows), default=last_hid)
        inv_num = _parse_int_field(payload, ("invocationNum", "invocation_num"))
        emit_initial = inv_num == 0 and not shown_init
        if unread_cnt == 0 and harvest_cnt == 0 and not emit_initial:
            return None

        parts: List[str] = [f"Fleet `{fid}`"]
        if unread_cnt > 0:
            parts.append(f"`{unread_cnt}` unread `@coordinator`")
        if harvest_cnt > 0:
            parts.append(f"`{harvest_cnt}` Gate 2 harvest(s)")
        if unread_cnt == 0 and harvest_cnt == 0:
            parts.append("active")
        strip = "> **Agyis Fleet** · " + " · ".join(parts) + f" · {OPEN_BOARD_PILL}"
        atomic_write_json(
            marker,
            {
                "fleet_id": fid,
                "last_seq": max_seq,
                "last_harvest_id": max_hid,
                "shown_initial": True,
                "updated_at": time.time(),
            },
        )
        return build_user_only_strip_step(strip)
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return None


def _classify_and_persist_role(
    payload: Dict[str, Any],
    conv_id: str,
    db_dir: Optional[Path],
    eff_ws: Optional[Path],
    tokens: int,
    timeout: float,
    db_metrics: Optional[Any],
    is_post_compaction: bool,
    sticky: Optional[Dict[str, Any]],
    state_dir: Optional[Path],
    cp_idx: int,
    has_explicit_step: bool,
    step_count: Optional[int],
    prompt_text: str,
) -> Tuple[str, Optional[str], bool, bool, str]:
    """Classifies agent role (honoring monkeypatched classify_agent_role) and persists sticky state."""
    if classify_agent_role is not _ORIG_CLASSIFY_AGENT_ROLE:
        role = classify_agent_role(
            payload, conversation_id=conv_id, db_dir=db_dir, workspace_dir=eff_ws,
            tokens=tokens, timeout=timeout, db_metrics=db_metrics, is_post_compaction=is_post_compaction,
        )
        role_meta: Dict[str, Any] = {"agent_name": None, "parent_conversation_id": None, "source": "custom", "is_fallback": False}
    else:
        role, role_meta = classify_agent_role_details(
            payload, conversation_id=conv_id, db_dir=db_dir, workspace_dir=eff_ws,
            tokens=tokens, timeout=timeout, db_metrics=db_metrics, is_post_compaction=is_post_compaction,
        )

    agent_name = role_meta.get("agent_name")
    parent_cid = role_meta.get("parent_conversation_id")
    role_source = str(role_meta.get("source") or "unknown")
    sticky_origin = str(
        role_meta.get("sticky_origin")
        or (sticky.get("sticky_origin") or sticky.get("source") if isinstance(sticky, dict) and role_source == "sticky" else role_source)
        or role_source
    )
    is_fallback = bool(role_meta.get("is_fallback", False))
    eff_has_delegated = bool(
        not role_meta.get("is_child")
        and (
            role_meta.get("has_delegated")
            or (isinstance(sticky, dict) and sticky.get("has_delegated"))
            or payload.get("has_delegated")
        )
    )
    eff_crosstalk_role = role_meta.get("crosstalk_role") or (
        sticky.get("crosstalk_role") if isinstance(sticky, dict) else None
    )

    # Only promptless child_fallback (TypeName="self") writes deferred Step-0 state for Turn-1 migration;
    # unpinned fallback sessions emit 0 tokens and do not persist fallback roles into role_state_<cid>.json.
    defer_fallback_step0 = bool(
        has_explicit_step
        and step_count == 0
        and is_fallback
        and role_source == "child_fallback"
        and not prompt_text
        and (db_metrics is None or db_metrics.total_steps == 0)
    )

    if state_dir and conv_id != "default" and not defer_fallback_step0:
        if is_fallback:
            # Never persist fallback guesses into role_state_<cid>.json, except healing poisoned sticky state
            if isinstance(sticky, dict) and normalize_role_str(sticky.get("role")) != role:
                merged_sticky = dict(sticky)
                merged_sticky.update({
                    "conversation_id": conv_id,
                    "checkpoint": cp_idx,
                    "role": role,
                    "pinned_role": role,
                    "agent_name": agent_name,
                    "parent_conversation_id": parent_cid,
                    "source": role_source,
                    "sticky_origin": sticky_origin,
                    "is_fallback": True,
                    "has_delegated": eff_has_delegated,
                    "pinned_at": time.time(),
                })
                save_sticky_role_state(state_dir, merged_sticky)
            return role, parent_cid, is_fallback, defer_fallback_step0, role_source
        needs_persist = (
            not sticky
            or int(sticky.get("checkpoint", sticky.get("epoch", -1))) != cp_idx
            or normalize_role_str(sticky.get("role")) != role
            or (agent_name is not None and sticky.get("agent_name") != agent_name)
            or (parent_cid is not None and sticky.get("parent_conversation_id") != parent_cid)
            or (bool(sticky.get("is_fallback")) and not is_fallback)
            or (eff_has_delegated and not bool(sticky.get("has_delegated")))
            or ("source" not in sticky)
            or ("sticky_origin" not in sticky)
        )
        if needs_persist:
            merged_sticky = dict(sticky) if isinstance(sticky, dict) else {}
            merged_sticky.update({
                "conversation_id": conv_id,
                "checkpoint": cp_idx,
                "role": role,
                "pinned_role": role,
                "agent_name": agent_name,
                "parent_conversation_id": parent_cid,
                "source": role_source,
                "sticky_origin": sticky_origin,
                "is_fallback": is_fallback,
                "has_delegated": eff_has_delegated,
                "pinned_at": time.time(),
            })
            if eff_crosstalk_role is not None:
                merged_sticky["crosstalk_role"] = eff_crosstalk_role
            save_sticky_role_state(state_dir, merged_sticky)

    return role, parent_cid, is_fallback, defer_fallback_step0, role_source


def evaluate_pre_invocation(
    payload_str: Union[str, bytes, bytearray, Dict[str, Any]] = "",
    threshold: Optional[int] = None,
    db_dir: Optional[Path] = None,
    workspace_dir: Optional[Path] = None,
    sqlite_timeout: Optional[float] = None,
) -> Dict[str, Any]:
    """Evaluates PreInvocation (and SessionStart) events for handover banners, role pinning, and compaction alerts."""
    payload = _parse_payload(payload_str)
    if is_session_start_event(payload):
        return evaluate_session_start(
            payload,
            db_dir=db_dir,
            workspace_dir=workspace_dir,
            sqlite_timeout=sqlite_timeout,
        )
    try:
        conv_id, brain_path = resolve_conv_and_brain(payload, str(payload.get("conversationId") or payload.get("conversation_id") or ""))
        eff_ws = _resolve_workspace(payload, workspace_dir)
        to = get_compaction_sqlite_timeout(sqlite_timeout)
        db_metrics = read_db_trajectory_state(conv_id, db_dir=db_dir, timeout=to) if conv_id != "default" else None

        prompt_text = extract_prompt_text(
            payload, conversation_id=conv_id, db_dir=db_dir, timeout=to, db_metrics=db_metrics
        )
        state_dir = resolve_cid_state_dir(conv_id, eff_ws, payload) or (brain_path / ".agyis" if brain_path else None)
        sticky = load_sticky_role_state(state_dir, conv_id)
        payload_cp_idx = _parse_int_field(payload, ("checkpoint_index", "checkpointIndex"))
        cp_idx = (
            db_metrics.checkpoint_index
            if (db_metrics and db_metrics.total_steps > 0)
            else (payload_cp_idx if payload_cp_idx is not None else 0)
        )
        alert_file = state_dir / f".compaction_alert_{sanitize_conv_id(conv_id)}.json" if state_dir and conv_id != "default" else None
        existing_alert = _load_compaction_alert_state(alert_file)

        is_post_compaction = _detect_post_compaction(
            payload, prompt_text, db_metrics, sticky, cp_idx, conv_id, existing_alert
        )
        if is_native_slash_command(prompt_text):
            if not (_is_compact_slash_command(prompt_text) and is_post_compaction):
                if _is_compact_slash_command(prompt_text):
                    _refresh_checkpoint_on_compact(
                        payload=payload,
                        conv_id=conv_id,
                        eff_ws=eff_ws,
                        brain_path=brain_path,
                    )
                return {"injectSteps": []}

        max_ctx, eff_thresh, tokens = _resolve_context_budget(payload, db_metrics, threshold)
        step_count, has_explicit_step, stage_role_data, stage_num, stage_cid = _resolve_stage_and_step(
            payload, conv_id, eff_ws, db_metrics
        )
        role, parent_cid, is_fallback, defer_fallback_step0, role_source = _classify_and_persist_role(
            payload, conv_id, db_dir, eff_ws, tokens, to, db_metrics, is_post_compaction,
            sticky, state_dir, cp_idx, has_explicit_step, step_count, prompt_text,
        )

        cp_rel = f".agents/artifacts/checkpoints/{conv_id}.md" if conv_id != "default" else ".agents/artifacts/checkpoints/session.md"
        inject_steps, pinning_or_post_compaction_emitted, reanchor_emitted = _build_pinning_and_reanchor_steps(
            role=role,
            conv_id=conv_id,
            cp_idx=cp_idx,
            cp_rel=cp_rel,
            max_ctx=max_ctx,
            has_explicit_step=has_explicit_step,
            step_count=step_count,
            is_post_compaction=is_post_compaction,
            is_fallback=is_fallback,
            defer_fallback_step0=defer_fallback_step0,
            role_source=role_source,
            state_dir=state_dir,
            alert_file=alert_file,
            existing_alert=existing_alert,
            workspace_dir=eff_ws,
        )

        is_specialist_stage = bool(stage_role_data and stage_num > 0 and conv_id != "default" and stage_cid == conv_id)
        eff_brain_parent = brain_path.parent if (brain_path is not None and brain_path.name == conv_id) else None
        root_child = is_child_from_root_conversation_id(
            payload,
            conv_id if conv_id != "default" else "",
            env={} if conv_id == "default" else None,
        )
        has_explicit_root = extract_payload_root_conversation_id(payload) is not None
        is_subagent = bool(parent_cid) or is_specialist_stage or (
            True if root_child is True else (
                False if (root_child is False and has_explicit_root)
                else has_parent_conversation(payload, conv_id, brain_dir=eff_brain_parent, db_dir=db_dir)
            )
        )
        inject_steps.extend(
            evaluate_red_zone_advisory(
                conv_id=conv_id,
                cp_idx=cp_idx,
                role=role,
                tokens=tokens,
                eff_thresh=eff_thresh,
                max_ctx=max_ctx,
                cp_rel=cp_rel,
                is_subagent=is_subagent,
                suppress_red_gauge=bool(pinning_or_post_compaction_emitted or reanchor_emitted),
                step_count=step_count,
                state_dir=state_dir,
                alert_file=alert_file,
                existing_alert=existing_alert,
                eff_ws=eff_ws,
                brain_path=brain_path,
            )
        )
        inject_steps.extend(
            evaluate_safety_retry_advisory(
                conv_id=conv_id,
                brain_path=brain_path,
                state_dir=state_dir,
            )
        )
        upd_step = _build_update_notice_step(conv_id, state_dir, is_child=is_subagent)
        if upd_step is not None:
            inject_steps.append(upd_step)
        milestone_step = _build_mcp_savings_milestone_strip(conv_id, state_dir, is_subagent=is_subagent)
        if milestone_step is not None:
            inject_steps.append(milestone_step)
        fleet_step = _build_fleet_status_strip(
            conv_id,
            payload,
            state_dir,
            eff_ws,
            is_subagent=is_subagent,
        )
        if fleet_step is not None:
            inject_steps.append(fleet_step)
        inject_steps.extend(_drain_cid_pending_steps(conv_id, state_dir))
        return {"injectSteps": inject_steps}
    except Exception as exc:
        sys.stderr.write(f"[AGYIS PRE-INVOCATION HOOK] Unexpected evaluation error: {exc}\n")
        return {"injectSteps": []}


def main(argv: Optional[List[str]] = None) -> int:
    """Fail-open CLI entrypoint for PreInvocation lifecycle hook."""
    try:
        raw_stdin = read_hook_stdin(MAX_PAYLOAD_BYTES, label="AGYIS PRE-INVOCATION HOOK")
        res = evaluate_pre_invocation(raw_stdin)
    except Exception as exc:
        sys.stderr.write(f"[AGYIS PRE-INVOCATION HOOK] Error: {exc}\n")
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()
        res = {"injectSteps": []}
    try:
        sys.stdout.write(json.dumps(res) + "\n")
        sys.stdout.flush()
    except OSError as exc:
        sys.stderr.write(f"[AGYIS PRE-INVOCATION HOOK] Failed writing stdout: {exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
