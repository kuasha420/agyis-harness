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

import json
import math
import os
from pathlib import Path
import re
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
from harness.hooks.role_pinning import (  # noqa: F401 - re-exported for test contracts
    DEFAULT_ROLE_PINNING_CADENCE,
    NATIVE_SYSTEM_SLASH_COMMANDS,
    build_compaction_advisory,
    build_post_compaction_persona_prompt,
    build_role_persona_prompt,
    build_role_reanchor_advisory,
    check_pillar_1_intent,
    check_pillar_2_behavior,
    check_pillar_3_explicit_role,
    classify_agent_role,
    classify_agent_role_details,
    get_role_pinning_cadence,
    has_parent_conversation,
    is_native_slash_command,
    load_sticky_role_state,
    resolve_cid_state_dir,
    resolve_conv_and_brain,
    save_sticky_role_state,
)
from harness.hooks.session_start_hook import (
    MAX_PAYLOAD_BYTES,
    _drain_cid_pending_steps,
    _parse_payload,
    _resolve_workspace,
    evaluate_session_start,
    is_session_start_event,
)
from harness.hooks.wire_compat import build_system_message_step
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
    resolve_checkpoint_step_count,
)
from harness.utils.state import sanitize_conv_id

DEFAULT_COMPACTION_ADVISORY_THRESHOLD: int = 230_000
DEFAULT_SQLITE_TIMEOUT: float = 0.5
DEFAULT_CHECKPOINT_MAX_AGE_MINS: int = 30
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
_PROMPT_KEYS = ("lastUserInput", "last_user_input", "prompt", "user_prompt", "userPrompt",
                "message", "text", "query", "input", "initial_prompt", "task", "command",
                "slash_command", "slashCommand", "user_input", "content")


def get_compaction_sqlite_timeout(override: Optional[float] = None) -> float:
    """Returns the effective SQLite connection timeout in seconds (strictly <= 0.5s)."""
    for cand in (override, os.environ.get("AGYIS_SQLITE_TIMEOUT")):
        if cand is not None:
            try:
                val = float(str(cand).strip())
                if val > 0:
                    return min(val, DEFAULT_SQLITE_TIMEOUT)
            except (ValueError, TypeError):
                pass
    return DEFAULT_SQLITE_TIMEOUT


def get_compaction_advisory_threshold(max_context_tokens: Optional[int] = None) -> int:
    """Returns effective compaction advisory threshold with env override and dynamic scaling."""
    env_thresh = os.environ.get("AGYIS_COMPACTION_THRESHOLD") or os.environ.get("PSL_COMPACTION_THRESHOLD")
    if env_thresh:
        try:
            val = int(env_thresh.strip())
            if val > 0:
                return val
        except (ValueError, TypeError):
            pass
    _, red_t = get_scaled_thresholds(max_context_tokens)
    return red_t


def _has_native_compaction_marker(text: str) -> bool:
    """Detects manual /compact resume headers and Antigravity native auto-compaction <CONTEXT_SUMMARY> frames."""
    if not text or not isinstance(text, str):
        return False
    if re.search(r"#\s*Resuming from a compaction", text, re.IGNORECASE):
        return True
    if "<CONTEXT_SUMMARY>" in text and (
        text.lstrip().startswith("<CONTEXT_SUMMARY>")
        or "RESUMING MY OWN TASK" in text
        or "summary of the conversation history" in text.lower()
    ):
        return True
    return False


def extract_prompt_text(
    payload: Dict[str, Any],
    conversation_id: Optional[str] = None,
    db_dir: Optional[Path] = None,
    timeout: Optional[float] = None,
    *,
    db_metrics: Optional[Any] = None,
) -> str:
    """Extracts raw user prompt from incoming payload, payload steps, or DB slash/compaction prompt."""
    for k in _PROMPT_KEYS:
        v = payload.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    steps = payload.get("steps")
    if isinstance(steps, list):
        for s in reversed(steps):
            if isinstance(s, dict):
                for sk in _PROMPT_KEYS:
                    sv = s.get(sk)
                    if isinstance(sv, str) and sv.strip():
                        return sv.strip()
    norm_cid = normalize_cid(conversation_id or "")
    metrics = db_metrics
    if metrics is None and norm_cid and norm_cid != "default":
        metrics = read_db_trajectory_state(norm_cid, db_dir=db_dir, timeout=get_compaction_sqlite_timeout(timeout))
    latest = getattr(metrics, "latest_user_prompt", "") if metrics is not None else ""
    if latest and (is_native_slash_command(latest) or _has_native_compaction_marker(latest)):
        return latest
    return ""


def _parse_int_field(payload: Dict[str, Any], keys: Tuple[str, ...]) -> Optional[int]:
    for k in keys:
        if k in payload:
            v = payload[k]
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return int(v)
            if isinstance(v, str) and v.strip().isdigit():
                return int(v.strip())
    return None


def _resolve_context_budget(
    payload: Dict[str, Any],
    db_metrics: Optional[Any],
    threshold: Optional[int],
) -> Tuple[int, int, int]:
    """Resolves active context window limit, effective red threshold, and token count."""
    csm = payload.get("chatStartMetadata") if isinstance(payload.get("chatStartMetadata"), dict) else {}
    cwm = payload.get("contextWindowMetadata") or csm.get("contextWindowMetadata") or {}
    payload_mct = _parse_int_field(payload, ("maxContextTokens", "max_context_tokens")) or (
        _parse_int_field(cwm, ("maxContextTokens", "max_context_tokens")) if isinstance(cwm, dict) else None
    )
    payload_model = str(
        payload.get("model")
        or payload.get("modelName")
        or payload.get("model_name")
        or csm.get("model")
        or csm.get("modelName")
        or ""
    ).strip()
    if payload_mct:
        max_ctx = payload_mct
    elif db_metrics and db_metrics.has_explicit_max_context:
        max_ctx = db_metrics.max_context_tokens
    elif payload_model and not (db_metrics and db_metrics.model_name):
        max_ctx = infer_model_context_window(payload_model)
    elif db_metrics:
        max_ctx = db_metrics.max_context_tokens
    else:
        max_ctx = CONTEXT_WINDOW_TOKENS
    eff_thresh = int(threshold) if threshold is not None else get_compaction_advisory_threshold(max_ctx)
    payload_tokens = _parse_int_field(payload, ("tokens", "token_count", "tokenCount", "num_tokens", "numTokens")) or 0
    tokens = max(db_metrics.tokens if db_metrics else 0, payload_tokens)
    return max_ctx, eff_thresh, tokens


def _resolve_stage_and_step(
    payload: Dict[str, Any],
    conv_id: str,
    eff_ws: Optional[Path],
    db_metrics: Optional[Any],
) -> Tuple[Optional[int], bool, Optional[Dict[str, Any]], int, str]:
    """Resolves checkpoint step count and matching specialist stage-role metadata."""
    step_count = resolve_checkpoint_step_count(payload, conv_id=conv_id, db_metrics=db_metrics)
    has_explicit_step = step_count is not None

    stage_role_data = None
    if eff_ws is not None or conv_id != "default":
        try:
            from harness.subagents.stage_role import read_stage_role
            stage_role_data = read_stage_role(
                eff_ws,
                conversation_id=conv_id if conv_id != "default" else None,
            )
        except Exception as exc:
            sys.stderr.write(f"[AGYIS PRE-INVOCATION HOOK] Failed reading stage role: {exc}\n")
    stage_num = int(stage_role_data.get("stage", 0) or 0) if stage_role_data else -1
    stage_cid = str(stage_role_data.get("conversation_id") or "").strip() if stage_role_data else ""
    stage_matches_cid = stage_role_data is not None and (conv_id == "default" or stage_cid == conv_id)
    if not has_explicit_step and stage_matches_cid:
        step_count = 0
        has_explicit_step = True
    return step_count, has_explicit_step, stage_role_data, stage_num, stage_cid


def _detect_post_compaction(
    payload: Dict[str, Any],
    prompt_text: str,
    db_metrics: Optional[Any],
    sticky: Optional[Dict[str, Any]],
    cp_idx: int,
    conv_id: str,
    existing_alert: Dict[str, Any],
) -> bool:
    """Returns True when the current invocation is an unacknowledged post-compaction resume."""
    raw_is_post_compaction = bool(
        _has_native_compaction_marker(prompt_text)
        or (db_metrics and _has_native_compaction_marker(db_metrics.latest_user_prompt))
        or payload.get("isPostCompaction")
        or payload.get("resumedFromCompaction")
        or (
            db_metrics
            and db_metrics.checkpoint_count > 0
            and (
                (sticky is not None and int(sticky.get("checkpoint", sticky.get("epoch", -1))) < cp_idx)
                or (sticky is None and db_metrics.checkpoint_steps == 0)
            )
        )
    )
    acked_cp = existing_alert.get("compacted_checkpoint_ack")
    already_acked_cp = (
        conv_id != "default"
        and isinstance(acked_cp, int)
        and not isinstance(acked_cp, bool)
        and acked_cp == cp_idx
    )
    return bool(raw_is_post_compaction and not already_acked_cp)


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
) -> Tuple[str, Optional[str], bool, bool]:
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

    defer_fallback_step0 = bool(
        has_explicit_step
        and step_count == 0
        and is_fallback
        and role_source in ("root_fallback", "child_fallback")
        and not prompt_text
        and (db_metrics is None or db_metrics.total_steps == 0)
    )

    if state_dir and conv_id != "default" and not defer_fallback_step0:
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

    return role, parent_cid, is_fallback, defer_fallback_step0


def _has_indexed_re_workspace(workspace_dir: Optional[Path]) -> bool:
    """Fast (<0.5ms) check for an indexed RE dirtyroom/ghidra workspace without SQLite or rglob."""
    roots: List[Path] = []
    for env_k in ("AGYIS_DIRTYROOM", "REA_DIRTYROOM"):
        val = os.environ.get(env_k, "").strip()
        if val:
            roots.append(Path(val))
    if workspace_dir is not None:
        roots.extend([workspace_dir / ".dirtyroom", workspace_dir / "dirtyroom", workspace_dir])
    for root_p in roots:
        try:
            if not os.path.isdir(root_p):
                continue
            ghidra_p = root_p / "ghidra"
            if os.path.isdir(ghidra_p):
                with os.scandir(ghidra_p) as it:
                    if any(e.name.endswith(".gpr") and e.is_file() for e in it):
                        return True
            sym_p = root_p / "symbols"
            if os.path.isdir(sym_p):
                with os.scandir(sym_p) as it:
                    if any(e.name.endswith((".db", ".sqlite")) and e.is_file() and e.stat().st_size > 0 for e in it):
                        return True
            for fname in ("symbols.db", "symbols.sqlite"):
                fpath = root_p / fname
                if os.path.isfile(fpath) and os.stat(fpath).st_size > 0:
                    return True
        except OSError:
            continue
    return False


def _build_pinning_and_reanchor_steps(
    *,
    role: str,
    conv_id: str,
    cp_idx: int,
    cp_rel: str,
    max_ctx: int,
    has_explicit_step: bool,
    step_count: Optional[int],
    is_post_compaction: bool,
    is_fallback: bool,
    defer_fallback_step0: bool,
    state_dir: Optional[Path],
    alert_file: Optional[Path],
    existing_alert: Dict[str, Any],
    workspace_dir: Optional[Path] = None,
) -> Tuple[List[Dict[str, Any]], bool, bool]:
    """Builds role persona pinning, post-compaction anchor, and horizon/cadence re-anchor steps."""
    cadence = get_role_pinning_cadence()
    inject_steps: List[Dict[str, Any]] = []
    prompt_state = _load_role_prompt_state(state_dir, conv_id, cp_idx)
    pinning_or_post_compaction_emitted = False
    reanchor_emitted = False

    if is_post_compaction:
        checkpoint_stale = _is_checkpoint_stale(workspace_dir, cp_rel, state_dir, conv_id)
        inject_steps.append(
            build_system_message_step(
                build_post_compaction_persona_prompt(
                    role,
                    checkpoint_path=cp_rel,
                    re_workspace_active=_has_indexed_re_workspace(workspace_dir),
                    checkpoint_stale=checkpoint_stale,
                )
            )
        )
        pinning_or_post_compaction_emitted = True
        if state_dir and conv_id != "default":
            prompt_state.update({
                "pinned_prompt_emitted": True,
                "deferred": False,
                "last_reanchor_step": step_count if step_count is not None else 0,
            })
            _save_role_prompt_state(state_dir, conv_id, prompt_state)
            existing_alert.setdefault("session_id", conv_id)
            existing_alert.setdefault("checkpoint", cp_idx)
            existing_alert.setdefault("active", False)
            existing_alert["compacted_checkpoint_ack"] = cp_idx
            _save_compaction_alert_state(alert_file, existing_alert)
    elif has_explicit_step and step_count == 0:
        if defer_fallback_step0:
            if state_dir and conv_id != "default":
                prompt_state.update({"pinned_prompt_emitted": False, "deferred": True, "last_reanchor_step": 0})
                _save_role_prompt_state(state_dir, conv_id, prompt_state)
        elif conv_id == "default" or state_dir is None or not prompt_state.get("pinned_prompt_emitted"):
            inject_steps.append(build_system_message_step(build_role_persona_prompt(role)))
            pinning_or_post_compaction_emitted = True
            if state_dir and conv_id != "default":
                prompt_state.update({"pinned_prompt_emitted": True, "deferred": False, "last_reanchor_step": 0})
                _save_role_prompt_state(state_dir, conv_id, prompt_state)
    elif (
        state_dir is not None
        and conv_id != "default"
        and prompt_state.get("deferred")
        and not prompt_state.get("pinned_prompt_emitted")
        and not is_fallback
    ):
        inject_steps.append(build_system_message_step(build_role_persona_prompt(role)))
        pinning_or_post_compaction_emitted = True
        prompt_state.update({
            "pinned_prompt_emitted": True,
            "deferred": False,
            "last_reanchor_step": step_count if step_count is not None else 0,
        })
        _save_role_prompt_state(state_dir, conv_id, prompt_state)
    elif has_explicit_step and step_count is not None and step_count > 0:
        reanchor_emitted = _maybe_emit_reanchor(
            inject_steps=inject_steps,
            prompt_state=prompt_state,
            role=role,
            conv_id=conv_id,
            cp_idx=cp_idx,
            max_ctx=max_ctx,
            step_count=step_count,
            cadence=cadence,
            state_dir=state_dir,
        )

    return inject_steps, pinning_or_post_compaction_emitted, reanchor_emitted


def _maybe_emit_reanchor(
    *,
    inject_steps: List[Dict[str, Any]],
    prompt_state: Dict[str, Any],
    role: str,
    conv_id: str,
    cp_idx: int,
    max_ctx: int,
    step_count: int,
    cadence: int,
    state_dir: Optional[Path],
) -> bool:
    """Evaluates soft checkpoint horizon and cadence-based periodic role re-anchoring."""
    horizon = get_scaled_step_horizon(max_ctx)
    horizon_cadence = max(25, horizon // 4)
    emit_horizon = False
    if step_count >= horizon:
        if conv_id == "default" or state_dir is None:
            emit_horizon = (step_count == horizon or step_count % cadence == 0)
        else:
            emit_horizon = _should_emit_horizon_advisory(
                state_dir, conv_id, cp_idx, step_count, horizon, horizon_cadence
            )

    last_reanchor = prompt_state.get("last_reanchor_step")
    if conv_id == "default" or state_dir is None:
        should_reanchor = (step_count % cadence == 0)
    elif isinstance(last_reanchor, int) and not isinstance(last_reanchor, bool):
        should_reanchor = (step_count - last_reanchor) >= cadence
    else:
        should_reanchor = (step_count % cadence == 0)
        if not should_reanchor and not emit_horizon:
            prompt_state["last_reanchor_step"] = (step_count // cadence) * cadence
            _save_role_prompt_state(state_dir, conv_id, prompt_state)

    reanchor_emitted = False
    if emit_horizon:
        reanchor = build_role_reanchor_advisory(role, step_count, cadence)
        soft_adv = f"[AGYIS CHECKPOINT HORIZON ADVISORY: Checkpoint step {step_count}/{horizon} — consider verifying diff & checkpoints]"
        inject_steps.append(build_system_message_step(f"{soft_adv}\n\n{reanchor}"))
        reanchor_emitted = True
    elif should_reanchor:
        inject_steps.append(build_system_message_step(build_role_reanchor_advisory(role, step_count, cadence)))
        reanchor_emitted = True

    if reanchor_emitted and state_dir and conv_id != "default":
        prompt_state["last_reanchor_step"] = step_count
        _save_role_prompt_state(state_dir, conv_id, prompt_state)
    return reanchor_emitted


def _is_compact_slash_command(prompt_text: str) -> bool:
    """Returns True when `prompt_text` invokes the native `/compact` slash command."""
    if not prompt_text or not isinstance(prompt_text, str):
        return False
    cleaned = re.sub(r"</?USER_REQUEST>", "", prompt_text, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>", "", cleaned, flags=re.DOTALL | re.IGNORECASE).strip()
    return bool(re.match(r"^/compact(?=$|\s)", cleaned, re.IGNORECASE))


def _refresh_checkpoint_on_compact(
    *,
    payload: Dict[str, Any],
    conv_id: str,
    eff_ws: Optional[Path],
    brain_path: Optional[Path],
) -> None:
    """Best-effort fail-open checkpoint refresh triggered when `/compact` is invoked."""
    if eff_ws is None or not conv_id or conv_id == "default":
        return
    try:
        cp_target = eff_ws / ".agents" / "artifacts" / "checkpoints" / f"{conv_id}.md"
        if cp_target.is_file() and (time.time() - cp_target.stat().st_mtime) < 2.0:
            return
        state_dir = resolve_cid_state_dir(conv_id, eff_ws, payload) or (brain_path / ".agyis" if brain_path else None)
        sticky = load_sticky_role_state(state_dir, conv_id)
        raw_role = (
            (sticky.get("pinned_role") or sticky.get("role"))
            if isinstance(sticky, dict)
            else None
        ) or payload.get("role") or "coordinator"
        eff_role = str(raw_role).strip() or "coordinator"
        from harness.delivery.compaction_checkpoint import generate_compaction_checkpoint

        generate_compaction_checkpoint(
            workspace_dir=eff_ws,
            session_id=conv_id,
            orchestrator_role=eff_role,
            trigger_tokens=_parse_int_field(payload, ("tokens", "token_count", "tokenCount", "num_tokens", "numTokens")),
            brain_dir=brain_path,
        )
    except Exception as exc:
        sys.stderr.write(f"[AGYIS PRE-INVOCATION HOOK] Failed refreshing checkpoint on /compact: {exc}\n")


def _is_checkpoint_stale(
    eff_ws: Optional[Path],
    cp_rel: str,
    state_dir: Optional[Path],
    conv_id: str,
) -> bool:
    """Returns True when a post-compaction checkpoint file is missing or older than max age."""
    _ = (state_dir, conv_id)
    if eff_ws is None:
        return False
    max_age_mins: float = float(DEFAULT_CHECKPOINT_MAX_AGE_MINS)
    raw_env = os.environ.get("AGYIS_CHECKPOINT_MAX_AGE_MINS")
    if raw_env:
        try:
            parsed = float(raw_env.strip())
            if math.isfinite(parsed) and parsed >= 0:
                max_age_mins = parsed
        except (ValueError, TypeError):
            pass
    try:
        cp_path = eff_ws / cp_rel
        if not cp_path.is_file():
            return True
        return (time.time() - cp_path.stat().st_mtime) > (max_age_mins * 60.0)
    except OSError:
        return True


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
        if is_native_slash_command(prompt_text):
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
        role, parent_cid, is_fallback, defer_fallback_step0 = _classify_and_persist_role(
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
            state_dir=state_dir,
            alert_file=alert_file,
            existing_alert=existing_alert,
            workspace_dir=eff_ws,
        )

        is_specialist_stage = bool(stage_role_data and stage_num > 0 and conv_id != "default" and stage_cid == conv_id)
        eff_brain_parent = brain_path.parent if (brain_path is not None and brain_path.name == conv_id) else None
        is_subagent = bool(parent_cid) or has_parent_conversation(payload, conv_id, brain_dir=eff_brain_parent, db_dir=db_dir) or is_specialist_stage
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
        inject_steps.extend(_drain_cid_pending_steps(conv_id, state_dir))
        return {"injectSteps": inject_steps}
    except Exception as exc:
        sys.stderr.write(f"[AGYIS PRE-INVOCATION HOOK] Unexpected evaluation error: {exc}\n")
        return {"injectSteps": []}


def main(argv: Optional[List[str]] = None) -> int:
    """Fail-open CLI entrypoint for PreInvocation lifecycle hook."""
    try:
        if hasattr(sys.stdin, "isatty") and sys.stdin.isatty():
            raw_stdin = ""
        elif hasattr(sys.stdin, "buffer"):
            raw_stdin = sys.stdin.buffer.read(MAX_PAYLOAD_BYTES).decode("utf-8", errors="replace")
        else:
            raw_stdin = sys.stdin.read(MAX_PAYLOAD_BYTES)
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
