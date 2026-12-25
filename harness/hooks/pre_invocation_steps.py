# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Harness: PreInvocation Phase Helpers, Horizon Advisory & Pinning Steps.

Extracted from `pre_invocation_hook.py` for modular complexity and AFF compliance:
- Context budget & stage/step resolution (`_resolve_context_budget`, `_resolve_stage_and_step`)
- Compaction detection & `/compact` checkpoint refresh
- Role persona pinning, post-compaction anchor & cadence re-anchor builders
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

from harness.hooks.compaction_advisory import (
    load_role_prompt_state as _load_role_prompt_state,
    save_compaction_alert_state as _save_compaction_alert_state,
    save_role_prompt_state as _save_role_prompt_state,
    should_emit_horizon_advisory as _should_emit_horizon_advisory,
)
from harness.hooks.role_pinning import (
    build_post_compaction_persona_prompt,
    build_role_persona_prompt,
    build_role_reanchor_advisory,
    get_role_pinning_cadence,
    is_native_slash_command,
    load_sticky_role_state,
    resolve_cid_state_dir,
)
from harness.hooks.wire_compat import build_system_message_step
from harness.trajectory import (
    CONTEXT_WINDOW_TOKENS,
    get_scaled_step_horizon,
    get_scaled_thresholds,
    infer_model_context_window,
    normalize_cid,
    read_db_trajectory_state,
    resolve_checkpoint_invocation_count,
    resolve_checkpoint_step_count,
)

DEFAULT_COMPACTION_ADVISORY_THRESHOLD: int = 230_000
DEFAULT_SQLITE_TIMEOUT: float = 0.5
DEFAULT_CHECKPOINT_MAX_AGE_MINS: int = 30

_PROMPT_KEYS = (
    "lastUserInput", "last_user_input", "prompt", "user_prompt", "userPrompt",
    "message", "text", "query", "input", "initial_prompt", "task", "command",
    "slash_command", "slashCommand", "user_input", "content",
)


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
    env_thresh = os.environ.get("AGYIS_COMPACTION_THRESHOLD")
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
    """Resolves checkpoint invocation count and matching specialist stage-role metadata."""
    step_count = resolve_checkpoint_invocation_count(payload, conv_id=conv_id, db_metrics=db_metrics)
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
    """Evaluates soft checkpoint horizon and strict cadence-based periodic role re-anchoring."""
    raw_prev_max = prompt_state.get("max_step_seen")
    prev_max_seen = (
        max(0, int(raw_prev_max))
        if isinstance(raw_prev_max, (int, float)) and not isinstance(raw_prev_max, bool)
        else 0
    )
    regressed = step_count < prev_max_seen
    effective_step = max(step_count, prev_max_seen)
    max_step_changed = effective_step > prev_max_seen
    if max_step_changed:
        prompt_state["max_step_seen"] = effective_step

    horizon = get_scaled_step_horizon(max_ctx)
    horizon_cadence = max(25, horizon // 4)
    emit_horizon = False
    if not regressed and effective_step >= horizon:
        if conv_id == "default" or state_dir is None:
            emit_horizon = (effective_step == horizon or effective_step % cadence == 0)
        else:
            emit_horizon = _should_emit_horizon_advisory(
                state_dir, conv_id, cp_idx, effective_step, horizon, horizon_cadence
            )

    last_reanchor = prompt_state.get("last_reanchor_step")
    if regressed:
        should_reanchor = False
    elif conv_id == "default" or state_dir is None:
        should_reanchor = (effective_step > 0 and effective_step % cadence == 0)
    elif isinstance(last_reanchor, int) and not isinstance(last_reanchor, bool):
        should_reanchor = (
            effective_step > 0
            and effective_step % cadence == 0
            and effective_step > last_reanchor
        )
    else:
        should_reanchor = (effective_step > 0 and effective_step % cadence == 0)

    reanchor_emitted = False
    if emit_horizon:
        reanchor = build_role_reanchor_advisory(role, effective_step, cadence)
        soft_adv = f"[AGYIS CHECKPOINT HORIZON ADVISORY: Checkpoint step {effective_step}/{horizon} — consider verifying diff & checkpoints]"
        inject_steps.append(
            build_system_message_step(
                f"{soft_adv}\n\n{reanchor}",
                user_markdown=f"> **Agyis Horizon**: Checkpoint step `{effective_step}/{horizon}` — verify diff & checkpoints.",
            )
        )
        reanchor_emitted = True
    elif should_reanchor:
        inject_steps.append(build_system_message_step(build_role_reanchor_advisory(role, effective_step, cadence)))
        reanchor_emitted = True

    if state_dir and conv_id != "default" and (reanchor_emitted or max_step_changed):
        if reanchor_emitted:
            prompt_state["last_reanchor_step"] = effective_step
        _save_role_prompt_state(state_dir, conv_id, prompt_state)
    return reanchor_emitted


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
    defer_fallback_step0: bool = False,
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
        wakeup_envelope: Optional[Dict[str, Any]] = None
        if conv_id not in ("", "default", None):
            try:
                from harness.trajectory.wakeup_envelope import consume_wakeup_envelope

                wakeup_envelope = consume_wakeup_envelope(conv_id, consumed_by=conv_id)
                if wakeup_envelope is None and state_dir is not None:
                    wakeup_envelope = consume_wakeup_envelope(conv_id, consumed_by=conv_id, state_dir=state_dir)
            except Exception as exc:
                sys.stderr.write(f"[AGYIS PRE-INVOCATION HOOK] Failed consuming wake-up envelope: {exc}\n")
        cp_badge = f" · `{cp_rel}`" if cp_rel else ""
        inject_steps.append(
            build_system_message_step(
                build_post_compaction_persona_prompt(
                    role,
                    checkpoint_path=cp_rel,
                    re_workspace_active=_has_indexed_re_workspace(workspace_dir),
                    checkpoint_stale=checkpoint_stale,
                    wakeup_envelope=wakeup_envelope,
                ),
                user_markdown=f"> **Agyis Post-Compaction Anchor**: Role `{role}` restored{cp_badge}",
            )
        )
        pinning_or_post_compaction_emitted = True
        if state_dir and conv_id != "default":
            raw_prev_max = prompt_state.get("max_step_seen")
            prev_max = int(raw_prev_max) if isinstance(raw_prev_max, (int, float)) and not isinstance(raw_prev_max, bool) else 0
            eff_step = max(prev_max, step_count if step_count is not None else 0)
            prompt_state.update({
                "pinned_prompt_emitted": True,
                "deferred": False,
                "last_reanchor_step": eff_step,
                "max_step_seen": eff_step,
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
    """Best-effort fail-open checkpoint and wake-up envelope refresh triggered when `/compact` is invoked."""
    if eff_ws is None or not conv_id or conv_id == "default":
        return
    try:
        from harness.trajectory.wakeup_envelope import (
            read_wakeup_envelope,
            write_wakeup_envelope,
        )

        cp_target = eff_ws / ".agents" / "artifacts" / "checkpoints" / f"{conv_id}.md"
        fresh_cp = cp_target.is_file() and (time.time() - cp_target.stat().st_mtime) < 2.0
        state_dir = resolve_cid_state_dir(conv_id, eff_ws, payload) or (brain_path / ".agyis" if brain_path else None)
        sticky = load_sticky_role_state(state_dir, conv_id)
        raw_role = (
            (sticky.get("pinned_role") or sticky.get("role"))
            if isinstance(sticky, dict)
            else None
        ) or payload.get("role") or "coordinator"
        eff_role = str(raw_role).strip() or "coordinator"

        if fresh_cp:
            if (
                not _has_indexed_re_workspace(eff_ws)
                and read_wakeup_envelope(conv_id, include_consumed=False) is not None
            ):
                return
            from harness.trajectory.compaction_checkpoint import CheckpointResult

            cp_res = CheckpointResult(content="", output_path=cp_target, latest_path=cp_target)
        else:
            from harness.trajectory.compaction_checkpoint import generate_compaction_checkpoint

            cp_res = generate_compaction_checkpoint(
                workspace_dir=eff_ws,
                session_id=conv_id,
                orchestrator_role=eff_role,
                trigger_tokens=_parse_int_field(payload, ("tokens", "token_count", "tokenCount", "num_tokens", "numTokens")),
                brain_dir=brain_path,
            )

        try:
            write_wakeup_envelope(
                workspace_dir=eff_ws,
                conv_id=conv_id,
                preserve_existing_note=True,
                checkpoint_result=cp_res,
                orchestrator_role=eff_role,
                brain_dir=brain_path,
            )
        except Exception as exc:
            sys.stderr.write(f"[AGYIS PRE-INVOCATION HOOK] Failed writing wake-up envelope on /compact: {exc}\n")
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
