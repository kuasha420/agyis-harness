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
import sqlite3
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
    is_native_slash_command,
    load_sticky_role_state,
    resolve_cid_state_dir,
)
from harness.hooks.wire_compat import build_system_message_step
from harness.trajectory import (
    CONTEXT_WINDOW_TOKENS,
    ROLE_DEEP_EXECUTION,
    get_scaled_step_horizon,
    get_scaled_thresholds,
    infer_model_context_window,
    normalize_cid,
    read_db_trajectory_state,
    resolve_checkpoint_invocation_count,
    resolve_checkpoint_step_count,
)
from harness.utils.sqlite import open_readonly_sqlite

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


def _sqlite_has_indexed_re_data(db_path: Path) -> bool:
    """Fast (<0.3ms) read-only check that a dirtyroom SQLite DB holds real indexed RE records."""
    conn: Optional[sqlite3.Connection] = None
    try:
        if db_path.is_symlink() or not db_path.is_file():
            return False
        if db_path.stat().st_size < 512:
            return False
        with db_path.open("rb") as fh:
            if fh.read(16) != b"SQLite format 3\x00":
                return False
        conn = open_readonly_sqlite(db_path, timeout=0.2, row_factory=False)
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        for tbl in ("functions", "strings", "rtti_classes", "annotations", "structs", "working_set", "packets"):
            if tbl in tables and conn.execute(f"SELECT 1 FROM {tbl} LIMIT 1").fetchone() is not None:
                return True
        if "unknowns" in tables and conn.execute(
            "SELECT 1 FROM unknowns WHERE status != 'resolved' LIMIT 1"
        ).fetchone() is not None:
            return True
    except (sqlite3.Error, OSError):
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    return False


def _has_indexed_re_workspace(workspace_dir: Optional[Path]) -> bool:
    """Workspace-scoped (<0.5ms) check for an active `.dirtyroom/` with real Ghidra `.gpr` or indexed SQLite RE data."""
    roots: List[Path] = []
    seen: set[str] = set()

    def _add_root(cand: Path) -> None:
        key = str(cand)
        if key not in seen:
            seen.add(key)
            roots.append(cand)

    ws_res: Optional[Path] = None
    if workspace_dir is not None:
        try:
            ws_res = Path(workspace_dir).resolve()
        except OSError:
            ws_res = Path(workspace_dir)
        _add_root(ws_res / ".dirtyroom")
        sym_dr = ws_res / "dirtyroom"
        if sym_dr.is_symlink() and sym_dr.is_dir():
            _add_root(sym_dr)

    for env_k in ("AGYIS_DIRTYROOM", "REA_DIRTYROOM"):
        val = os.environ.get(env_k, "").strip()
        if not val:
            continue
        env_p = Path(os.path.expanduser(val))
        if ws_res is None:
            _add_root(env_p)
        else:
            try:
                env_res = env_p.resolve()
                sym_dr = ws_res / "dirtyroom"
                if env_res.is_relative_to(ws_res) or (sym_dr.is_dir() and sym_dr.resolve() == env_res):
                    _add_root(env_res)
            except OSError:
                continue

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
                    for e in it:
                        if e.name.endswith((".db", ".sqlite")) and e.is_file() and _sqlite_has_indexed_re_data(Path(e.path)):
                            return True
            for fname in ("symbols.db", "symbols.sqlite"):
                fpath = root_p / fname
                if _sqlite_has_indexed_re_data(fpath):
                    return True
        except OSError:
            continue
    return False


def _sanitize_wakeup_envelope_for_workspace(
    envelope: Optional[Dict[str, Any]],
    workspace_dir: Optional[Path],
) -> Optional[Dict[str, Any]]:
    """Strips empty or non-RE-workspace `re_working_set` entries before prompt injection."""
    if not isinstance(envelope, dict) or not envelope:
        return envelope
    re_ws = envelope.get("re_working_set")
    if not isinstance(re_ws, dict):
        return envelope
    raw_open = re_ws.get("last_open_binary")
    has_open = bool(raw_open and str(raw_open).strip() and str(raw_open).strip().lower() != "none")
    has_meaningful = bool(
        int(re_ws.get("analyzed_total") or 0) > 0
        or int(re_ws.get("structs_count") or 0) > 0
        or int(re_ws.get("open_unknowns_count") or 0) > 0
        or bool(re_ws.get("items"))
        or has_open
    )
    if not has_meaningful or (workspace_dir is not None and not _has_indexed_re_workspace(workspace_dir)):
        cleaned = dict(envelope)
        cleaned.pop("re_working_set", None)
        return cleaned
    return envelope


def _maybe_emit_horizon_advisory(
    *,
    inject_steps: List[Dict[str, Any]],
    prompt_state: Dict[str, Any],
    role: str = ROLE_DEEP_EXECUTION,
    conv_id: str,
    cp_idx: int,
    max_ctx: int,
    step_count: int,
    state_dir: Optional[Path],
) -> bool:
    """Single canonical executioner checkpoint-horizon advisory with CID cooldown and monotonic max_step_seen."""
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
    if role == ROLE_DEEP_EXECUTION and not regressed and effective_step >= horizon:
        if conv_id == "default" or state_dir is None:
            emit_horizon = (
                effective_step == horizon
                or (effective_step - horizon) % horizon_cadence == 0
            )
        else:
            emit_horizon = _should_emit_horizon_advisory(
                state_dir, conv_id, cp_idx, effective_step, horizon, horizon_cadence
            )

    if emit_horizon:
        inject_steps.append(
            build_system_message_step(
                f"[AGYIS:HORIZON step={effective_step}/{horizon} action=verify_diff_and_checkpoint]",
                user_markdown=f"> **Agyis Horizon**: `{effective_step}/{horizon}` — verify diff & checkpoint.",
            )
        )

    if state_dir and conv_id != "default" and (emit_horizon or max_step_changed):
        _save_role_prompt_state(state_dir, conv_id, prompt_state)
    return emit_horizon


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
    role_source: str = "",
    state_dir: Optional[Path],
    alert_file: Optional[Path],
    existing_alert: Dict[str, Any],
    workspace_dir: Optional[Path] = None,
) -> Tuple[List[Dict[str, Any]], bool, bool]:
    """Builds explicit Turn-0 role pin, single post-/compact restore, and deduplicated horizon steps."""
    inject_steps: List[Dict[str, Any]] = []
    prompt_state = _load_role_prompt_state(state_dir, conv_id, cp_idx)
    pinning_or_post_compaction_emitted = False
    horizon_emitted = False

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
        wakeup_envelope = _sanitize_wakeup_envelope_for_workspace(wakeup_envelope, workspace_dir)
        cp_badge = f" · `{cp_rel}`" if cp_rel else ""
        if not is_fallback:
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
        elif wakeup_envelope:
            try:
                from harness.trajectory.wakeup_envelope import format_wakeup_prompt_block

                wakeup_block = format_wakeup_prompt_block(wakeup_envelope)
                if wakeup_block:
                    inject_steps.append(
                        build_system_message_step(
                            wakeup_block,
                            user_markdown=f"> **Agyis Wake-Up Envelope Restored**{cp_badge}",
                        )
                    )
                    pinning_or_post_compaction_emitted = True
            except Exception as exc:
                sys.stderr.write(f"[AGYIS PRE-INVOCATION HOOK] Failed formatting wake-up envelope: {exc}\n")
        if state_dir and conv_id != "default":
            raw_prev_max = prompt_state.get("max_step_seen")
            prev_max = int(raw_prev_max) if isinstance(raw_prev_max, (int, float)) and not isinstance(raw_prev_max, bool) else 0
            eff_step = max(prev_max, step_count if step_count is not None else 0)
            prompt_state.update({
                "pinned_prompt_emitted": bool(prompt_state.get("pinned_prompt_emitted") or not is_fallback),
                "deferred": False,
                "max_step_seen": eff_step,
            })
            _save_role_prompt_state(state_dir, conv_id, prompt_state)
            existing_alert.setdefault("session_id", conv_id)
            existing_alert.setdefault("checkpoint", cp_idx)
            existing_alert.setdefault("active", False)
            existing_alert["compacted_checkpoint_ack"] = cp_idx
            _save_compaction_alert_state(alert_file, existing_alert)
    elif has_explicit_step and step_count == 0:
        if is_fallback:
            if defer_fallback_step0 and state_dir and conv_id != "default":
                prompt_state.update({"pinned_prompt_emitted": False, "deferred": True})
                _save_role_prompt_state(state_dir, conv_id, prompt_state)
        elif conv_id == "default" or state_dir is None or not prompt_state.get("pinned_prompt_emitted"):
            inject_steps.append(build_system_message_step(build_role_persona_prompt(role)))
            pinning_or_post_compaction_emitted = True
            if state_dir and conv_id != "default":
                prompt_state.update({"pinned_prompt_emitted": True, "deferred": False})
                _save_role_prompt_state(state_dir, conv_id, prompt_state)
    elif (
        state_dir is not None
        and conv_id != "default"
        and not is_fallback
        and not prompt_state.get("pinned_prompt_emitted")
        and (prompt_state.get("deferred") or (step_count == 1 and role_source == "crosstalk_role"))
    ):
        inject_steps.append(build_system_message_step(build_role_persona_prompt(role)))
        pinning_or_post_compaction_emitted = True
        prompt_state.update({
            "pinned_prompt_emitted": True,
            "deferred": False,
        })
        _save_role_prompt_state(state_dir, conv_id, prompt_state)
    elif has_explicit_step and step_count is not None and step_count > 0:
        horizon_emitted = _maybe_emit_horizon_advisory(
            inject_steps=inject_steps,
            prompt_state=prompt_state,
            role=role,
            conv_id=conv_id,
            cp_idx=cp_idx,
            max_ctx=max_ctx,
            step_count=step_count,
            state_dir=state_dir,
        )

    return inject_steps, pinning_or_post_compaction_emitted, horizon_emitted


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
