# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Trajectory Error & Output Safety Classifier Detector (Issue #152).

Pure-stdlib leaf module (plus `estimate_tokens`) that classifies transcript steps
into output safety classifier blocks/streaks, 429/quota errors, pre-tool hook
denials, and other model errors without false positives on ordinary prose.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from harness.utils.tokens import estimate_tokens

_SAFETY_FILTER_RE = re.compile(r"(?:blocked\s+by\s+|triggered\s+)?content\s+safety\s+filters?", re.IGNORECASE)
_RETRIES_REMAINING_RE = re.compile(r"Retries\s+remaining:\s*(\d+)", re.IGNORECASE)
_QUOTA_429_RE = re.compile(
    r"(?:RESOURCE_EXHAUSTED|\bHTTP\s*429\b|\bcode\s*429\b|\bstatus\s*429\b"
    r"|quota\s+exceeded|individual\s+quota|exhausted\s+your\s+capacity|rate\s+limit)",
    re.IGNORECASE,
)
_QUOTA_RECOVERY_RETRY_RE = re.compile(
    r"\b(?:continue|retry|try\s+again|resume|proceed|go\s+ahead|keep\s+going)\b",
    re.IGNORECASE,
)
_QUOTA_RECOVERY_CUE_RE = re.compile(
    r"\b(?:429|quota|rate[\s_-]?limit|too\s+many\s+requests|resource_exhausted|capacity|cooldown)\b",
    re.IGNORECASE,
)
_PRE_TOOL_DENIED_NEEDLE = "tool call denied by pre-tool hook:"
_PRE_TOOL_BENIGN_NEEDLE = "a pre-tool hook changed the arguments of this tool call before it ran"
_SDK_PREFIXES = (
    "<system_message>",
    "the following is a <system_message>",
    "the following system message was injected by a preinvocation hook:",
    "injected by a preinvocation hook:",
    "[agyis ",
)
_TOOL_STEP_TYPES = frozenset({
    "TOOL_CALL", "RUN_COMMAND", "VIEW_FILE", "CODE_ACTION", "GREP_SEARCH",
    "FIND_FILES", "REPLACE_FILE_CONTENT", "WRITE_FILE", "SEND_MESSAGE", "INVOKE_SUBAGENT",
})


@dataclass(frozen=True)
class TrajectoryErrorClassification:
    """Structured error classification summary for a conversation trajectory."""

    safety_filter_blocks: int = 0
    safety_filter_episodes: int = 0
    safety_max_consecutive_streak: int = 0
    safety_trailing_streak: int = 0
    safety_retries_remaining: Optional[int] = None
    safety_retries_exhausted_episodes: int = 0
    safety_discarded_output_tokens: int = 0
    safety_discarded_thinking_tokens: int = 0
    quota_429_errors: int = 0
    pre_tool_hook_denials: int = 0
    other_model_errors: int = 0

    def to_dict(self) -> Dict[str, Any]:
        """Serializes classification metrics to a plain JSON-safe dictionary."""
        return asdict(self)


def _norm_step_type(step: Dict[str, Any]) -> str:
    raw = str(step.get("type") or step.get("stepType") or "").strip().upper()
    if raw.startswith("CORTEX_STEP_TYPE_"):
        raw = raw[len("CORTEX_STEP_TYPE_") :]
    return raw


def _coerce_nonneg_int(val: Any) -> int:
    if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
        return int(val)
    return 0


def _extract_error_text(step: Dict[str, Any], step_type: str, status: str) -> str:
    parts: List[str] = []
    for key in ("error", "error_message", "errorMessage"):
        val = step.get(key)
        if isinstance(val, str) and val.strip():
            parts.append(val)
        elif isinstance(val, dict):
            msg = val.get("message") or val.get("error")
            if isinstance(msg, str) and msg.strip():
                parts.append(msg)
            else:
                parts.append(json.dumps(val))
    if step_type in ("ERROR_MESSAGE", "SYSTEM_MESSAGE") or status == "ERROR":
        content = step.get("content")
        if isinstance(content, str) and content.strip():
            parts.append(content)
    return "\n".join(parts)


def _is_sdk_system_step(step: Dict[str, Any], step_type: str) -> bool:
    if step_type != "SYSTEM_MESSAGE":
        return False
    source = str(step.get("source") or "").strip().lower()
    if source == "system_sdk":
        return True
    content = str(step.get("content") or "").lstrip().lower()
    return any(content.startswith(p) for p in _SDK_PREFIXES)


def _compute_discarded_tokens(step: Dict[str, Any]) -> Tuple[int, int]:
    """Computes (output_tokens, thinking_tokens) discarded on a safety-blocked PLANNER_RESPONSE."""
    out_tok = _coerce_nonneg_int(step.get("output_tokens") or step.get("outputTokens"))
    th_tok = _coerce_nonneg_int(step.get("thought_tokens") or step.get("thoughtTokens"))
    content = str(step.get("content") or "")
    thinking = str(step.get("thinking") or "")

    if out_tok > 0 and th_tok > 0 and content.strip():
        return out_tok + th_tok, th_tok
    if out_tok > 0 or th_tok > 0:
        total = max(out_tok, th_tok) if not content.strip() else (out_tok + th_tok)
        think_est = th_tok if th_tok > 0 else (estimate_tokens(thinking) if thinking.strip() else 0)
        return total, think_est
    est_think = estimate_tokens(thinking)
    est_content = estimate_tokens(content)
    return est_think + est_content, est_think


def _has_tool_activity(step: Dict[str, Any], step_type: str) -> bool:
    return bool(step.get("tool_calls") or step.get("toolCalls")) or step_type in _TOOL_STEP_TYPES


def _step_has_pre_tool_denial(step: Dict[str, Any], step_type: str, status: str) -> bool:
    if step_type == "USER_INPUT" or (step_type == "PLANNER_RESPONSE" and status == "DONE"):
        return False
    candidates: List[str] = []
    for key in ("error", "error_message", "errorMessage", "content"):
        val = step.get(key)
        if isinstance(val, str) and val:
            candidates.append(val)
    for tc in step.get("tool_calls") or step.get("toolCalls") or ():
        if isinstance(tc, dict):
            for k in ("error", "result", "output"):
                v = tc.get(k)
                if isinstance(v, str) and v:
                    candidates.append(v)
    joined = "\n".join(candidates).lower()
    if _PRE_TOOL_BENIGN_NEEDLE in joined and _PRE_TOOL_DENIED_NEEDLE not in joined:
        return False
    return _PRE_TOOL_DENIED_NEEDLE in joined


def _is_quota_recovery_user_step(step: Dict[str, Any]) -> bool:
    """Returns True when a USER_INPUT step represents a QUOTA_RECOVERY retry."""
    if str(step.get("intervention_type") or "").upper() == "QUOTA_RECOVERY":
        return True
    user_txt = str(step.get("content") or "")
    return bool(_QUOTA_RECOVERY_CUE_RE.search(user_txt)) and bool(_QUOTA_RECOVERY_RETRY_RE.search(user_txt))


def classify_transcript_errors(steps: Sequence[Dict[str, Any]]) -> TrajectoryErrorClassification:
    """Classifies trajectory steps into safety blocks/streaks, 429s, hook denials, and other errors."""
    safety_blocks = 0
    safety_episodes = 0
    max_streak = 0
    cur_streak = 0
    cur_ep_retries: Optional[int] = None
    cur_ep_saw_zero = False
    cur_ep_exhausted = False
    exhausted_episodes = 0
    discarded_out = 0
    discarded_think = 0
    quota_429 = 0
    pre_tool_denials = 0
    other_errors = 0

    pending_safety_planner = False
    pending_other_planner = False
    saw_429_in_turn = False

    def _close_episode(recovered: bool) -> None:
        nonlocal cur_streak, cur_ep_retries, cur_ep_saw_zero, cur_ep_exhausted
        nonlocal exhausted_episodes, pending_safety_planner
        if cur_streak > 0 and not recovered and (cur_ep_exhausted or cur_ep_saw_zero):
            exhausted_episodes += 1
        cur_streak = 0
        cur_ep_retries = None
        cur_ep_saw_zero = False
        cur_ep_exhausted = False
        pending_safety_planner = False

    for step in steps:
        if not isinstance(step, dict):
            continue
        stype = _norm_step_type(step)
        status = str(step.get("status") or "").strip().upper()

        if _step_has_pre_tool_denial(step, stype, status):
            pre_tool_denials += 1

        # Guard: never classify prose inside successful responses or user inputs as model/quota errors
        if stype == "USER_INPUT":
            if not saw_429_in_turn and _is_quota_recovery_user_step(step):
                quota_429 += 1
            saw_429_in_turn = False
            _close_episode(recovered=False)
            pending_other_planner = False
            continue
        if stype == "PLANNER_RESPONSE" and status != "ERROR":
            _close_episode(recovered=True)
            pending_other_planner = False
            continue

        is_error_surface = (
            stype == "ERROR_MESSAGE"
            or status == "ERROR"
            or (stype == "SYSTEM_MESSAGE" and not _is_sdk_system_step(step, stype))
        )
        err_text = _extract_error_text(step, stype, status) if is_error_surface else ""

        if is_error_surface and _SAFETY_FILTER_RE.search(err_text):
            m_ret = _RETRIES_REMAINING_RE.search(err_text)
            ret_val = int(m_ret.group(1)) if m_ret else None

            if stype == "ERROR_MESSAGE" and pending_safety_planner:
                # Paired with immediately preceding PLANNER_RESPONSE(ERROR)
                pending_safety_planner = False
            else:
                if cur_streak == 0:
                    safety_episodes += 1
                cur_streak += 1
                if cur_streak > max_streak:
                    max_streak = cur_streak
                if cur_ep_saw_zero:
                    cur_ep_exhausted = True
                safety_blocks += 1
                pending_safety_planner = stype == "PLANNER_RESPONSE"

            if stype == "PLANNER_RESPONSE":
                d_out, d_th = _compute_discarded_tokens(step)
                discarded_out += d_out
                discarded_think += d_th

            if ret_val is not None:
                cur_ep_retries = ret_val
                if ret_val == 0:
                    cur_ep_saw_zero = True
            elif cur_ep_saw_zero:
                cur_ep_retries = 0
            pending_other_planner = False
            continue

        # Any non-safety tool call breaks a safety episode
        if _has_tool_activity(step, stype):
            _close_episode(recovered=True)
            pending_other_planner = False
            continue

        pending_safety_planner = False

        if is_error_surface and err_text:
            if _QUOTA_429_RE.search(err_text):
                if not (stype == "ERROR_MESSAGE" and pending_other_planner):
                    quota_429 += 1
                    saw_429_in_turn = True
                pending_other_planner = stype == "PLANNER_RESPONSE"
                continue
            if _PRE_TOOL_DENIED_NEEDLE in err_text.lower():
                pending_other_planner = False
                continue
            if stype in ("ERROR_MESSAGE", "PLANNER_RESPONSE"):
                if not (stype == "ERROR_MESSAGE" and pending_other_planner):
                    other_errors += 1
                    if cur_streak > 0 and cur_ep_saw_zero:
                        cur_ep_exhausted = True
                pending_other_planner = stype == "PLANNER_RESPONSE"
                continue

        pending_other_planner = False

    tail_streak = cur_streak
    tail_retries = (0 if cur_ep_saw_zero else cur_ep_retries) if tail_streak > 0 else None
    if tail_streak > 0 and (cur_ep_exhausted or cur_ep_saw_zero):
        exhausted_episodes += 1

    return TrajectoryErrorClassification(
        safety_filter_blocks=safety_blocks,
        safety_filter_episodes=safety_episodes,
        safety_max_consecutive_streak=max_streak,
        safety_trailing_streak=tail_streak,
        safety_retries_remaining=tail_retries,
        safety_retries_exhausted_episodes=exhausted_episodes,
        safety_discarded_output_tokens=discarded_out,
        safety_discarded_thinking_tokens=discarded_think,
        quota_429_errors=quota_429,
        pre_tool_hook_denials=pre_tool_denials,
        other_model_errors=other_errors,
    )


def inspect_safety_retry_tail_text(tail_text: str) -> Dict[str, Any]:
    """Parses JSONL tail text and returns active safety retry streak telemetry."""
    steps: List[Dict[str, Any]] = []
    for raw in tail_text.splitlines():
        s = raw.strip("\x00 \t\r\n")
        if not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj, dict):
            steps.append(obj)

    cls = classify_transcript_errors(steps)
    last_err_idx: Optional[int] = None
    if cls.safety_trailing_streak > 0:
        for pos in range(len(steps) - 1, -1, -1):
            st = steps[pos]
            stype = _norm_step_type(st)
            status = str(st.get("status") or "").strip().upper()
            if stype == "ERROR_MESSAGE" or status == "ERROR":
                err_txt = _extract_error_text(st, stype, status)
                if _SAFETY_FILTER_RE.search(err_txt):
                    raw_idx = st.get("step_index", st.get("stepIndex", st.get("index")))
                    last_err_idx = int(raw_idx) if isinstance(raw_idx, int) and not isinstance(raw_idx, bool) else pos
                    break

    return {
        "safety_retry_streak": cls.safety_trailing_streak,
        "safety_retries_remaining": cls.safety_retries_remaining,
        "safety_warning": cls.safety_trailing_streak >= 2,
        "last_error_step_index": last_err_idx,
    }


def inspect_safety_retry_tail(transcript_path: Path, tail_bytes: int = 65536) -> Dict[str, Any]:
    """O(1) bounded tail reader detecting active output safety classifier retry streaks."""
    empty = {"safety_retry_streak": 0, "safety_retries_remaining": None, "safety_warning": False, "last_error_step_index": None}
    p = Path(transcript_path)
    if not p.is_file():
        return empty
    try:
        with open(p, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            if size <= 0:
                return empty
            offset = max(0, size - max(1024, int(tail_bytes)))
            f.seek(offset, os.SEEK_SET)
            chunk = f.read().decode("utf-8", errors="replace")
    except OSError:
        return empty

    if offset > 0:
        lines = chunk.splitlines()
        if len(lines) > 1:
            chunk = "\n".join(lines[1:])
    return inspect_safety_retry_tail_text(chunk)


__all__ = ["TrajectoryErrorClassification", "classify_transcript_errors", "inspect_safety_retry_tail", "inspect_safety_retry_tail_text"]
