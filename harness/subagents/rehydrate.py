# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Subagent Session Rehydration (ADR-025).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional

from harness.trajectory.transcript_reader import (
    extract_role_from_text,
    find_transcript_path,
)
from harness.utils.context import get_active_brain_dir


class StepSummary(dict):
    """Step information that behaves as a dictionary and compares equal to its step_index."""

    def __int__(self) -> int:
        return int(self.get("step_index", 0))

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, int):
            return self.get("step_index", 0) == other
        return super().__eq__(other)


def _load_transcript_steps(t_path: Path) -> List[Dict[str, Any]]:
    steps: List[Dict[str, Any]] = []
    try:
        with open(t_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                s_line = line.strip()
                if not s_line:
                    continue
                try:
                    steps.append(json.loads(s_line))
                except (json.JSONDecodeError, ValueError):
                    continue
    except OSError as exc:
        raise FileNotFoundError(f"Failed to read transcript at {t_path}: {exc}") from exc
    return steps


def _extract_session_artifacts_from_steps(
    steps: List[Dict[str, Any]],
) -> Tuple[str, str, List[str], List[str], int, bool]:
    detected_role = ""
    prompt_text = ""
    completed_files: List[str] = []
    diffs: List[str] = []
    total_tool_calls = 0
    has_send_message = False

    for s in steps:
        content = str(s.get("content", ""))

        if not detected_role:
            r_val = s.get("role") or s.get("Role") or ""
            if str(r_val).strip().lower() not in ("user", "assistant", "system", "tool", "model"):
                detected_role = str(r_val).strip()
            if not detected_role:
                detected_role = extract_role_from_text(content) or ""

        if not prompt_text:
            s_type = str(s.get("type", ""))
            s_source = str(s.get("source", ""))
            if "<USER_REQUEST>" in content:
                m_req = re.search(r"<USER_REQUEST>([\s\S]*?)</USER_REQUEST>", content)
                if m_req:
                    prompt_text = m_req.group(1).strip()
            elif s_type == "USER_INPUT" or s_source == "USER_EXPLICIT":
                clean_p = re.sub(
                    r"<ADDITIONAL_METADATA>[\s\S]*?</ADDITIONAL_METADATA>",
                    "",
                    content,
                ).strip()
                if clean_p and not clean_p.startswith("<subagent_reminder>"):
                    prompt_text = clean_p

        raw_tools = s.get("tool_calls", [])
        if isinstance(raw_tools, list):
            for tc in raw_tools:
                if not isinstance(tc, dict):
                    continue
                total_tool_calls += 1
                t_name = str(tc.get("name", ""))
                t_args = tc.get("args", {})
                if not isinstance(t_args, dict):
                    t_args = {}

                if t_name in ("send_message", "post_message", "finish"):
                    has_send_message = True

                if t_name in ("write_to_file", "replace_file_content", "edit_file", "write_file"):
                    tf = str(
                        t_args.get("Path")
                        or t_args.get("TargetFile")
                        or t_args.get("file_path")
                        or t_args.get("path")
                        or ""
                    ).strip()
                    if tf and tf not in completed_files:
                        completed_files.append(tf)

                    if t_name in ("replace_file_content", "edit_file"):
                        target_c = str(t_args.get("Target") or t_args.get("TargetContent") or "")
                        repl_c = str(t_args.get("Replacement") or t_args.get("ReplacementContent") or "")
                        diffs.append(f"--- {tf}\n+++ {tf}\n- {target_c}\n+ {repl_c}")
                    elif t_name in ("write_to_file", "write_file"):
                        diffs.append(f"+++ {tf} (created/written)")

    return detected_role, prompt_text, completed_files, diffs, total_tool_calls, has_send_message


def _determine_rehydration_status(
    steps: List[Dict[str, Any]],
    has_send_message: bool,
) -> Tuple[str, str, StepSummary, int]:
    last_dict = steps[-1]
    last_idx = int(last_dict.get("step_index", len(steps)))
    raw_status = str(last_dict.get("status", "")).strip().upper()
    content_last = str(last_dict.get("content", ""))
    error_msg = str(last_dict.get("error", "")).strip()
    status = "REHYDRATED_COMPLETED"

    if raw_status in ("FAILED", "ERROR", "REHYDRATED_FAILED"):
        status = "REHYDRATED_FAILED"
        if not error_msg:
            error_msg = f"Step status: {raw_status}"
    elif raw_status in ("INTERRUPTED", "CANCELLED", "ABORTED", "REHYDRATED_INTERRUPTED"):
        status = "REHYDRATED_INTERRUPTED"
    elif error_msg:
        status = "REHYDRATED_FAILED"
    elif "traceback (most recent call last)" in content_last.lower():
        status = "REHYDRATED_FAILED"
        error_msg = "Fatal exception traceback detected in last step"
    elif has_send_message or raw_status in ("COMPLETED", "SUCCESS", "REHYDRATED_COMPLETED"):
        status = "REHYDRATED_COMPLETED"
    elif last_dict.get("tool_calls") and not (
        last_dict.get("tool_result") or last_dict.get("output") or len(steps) > last_idx
    ):
        status = "REHYDRATED_INTERRUPTED"
    elif any(
        kw in content_last.lower()
        for kw in ("task complete", "execution complete", "all tests pass", "passed", "finished", "lgtm", "success")
    ):
        status = "REHYDRATED_COMPLETED"
    elif (len(steps) == 1 and not last_dict.get("tool_calls")) or raw_status in ("RUNNING", "IN_PROGRESS"):
        status = "REHYDRATED_INTERRUPTED"

    last_summary = StepSummary({
        "step_index": last_idx,
        "status": raw_status or status,
        "type": last_dict.get("type", "UNKNOWN"),
        "content": content_last[:500],
    })
    return status, error_msg, last_summary, last_idx


def rehydrate_subagent_session(
    conv_id: str,
    brain_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Inspects subagent session transcript to reconstruct state after crash or completion.

    Detects:
    - Status: REHYDRATED_COMPLETED, REHYDRATED_INTERRUPTED, or REHYDRATED_FAILED.
    - Role, prompt, completed files, diffs, and last step details.

    Args:
        conv_id: Conversation / session identifier, directory name, or transcript file path.
        brain_dir: Optional brain directory. Defaults to environment or ~/.gemini/antigravity/brain.

    Returns:
        Structured rehydration dictionary.
    """
    b_dir = get_active_brain_dir(brain_dir)
    t_path, target_conv_id = find_transcript_path(conv_id, brain_dir=b_dir)

    if not t_path or not t_path.is_file():
        raise FileNotFoundError(
            f"Session transcript not found for conversation '{conv_id}' in brain dir '{b_dir}'"
        )

    steps = _load_transcript_steps(t_path)
    if not steps:
        empty_last = StepSummary({"step_index": 0, "status": "EMPTY", "content": ""})
        return {
            "conversation_id": target_conv_id,
            "status": "REHYDRATED_FAILED",
            "role": "unknown",
            "prompt": "",
            "completed_files": [],
            "diffs": [],
            "last_step": empty_last,
            "last_step_index": 0,
            "step_count": 0,
            "tool_calls_count": 0,
            "error": "Empty transcript file",
        }

    detected_role, prompt_text, completed_files, diffs, total_tool_calls, has_send_message = (
        _extract_session_artifacts_from_steps(steps)
    )
    status, error_msg, last_summary, last_idx = _determine_rehydration_status(steps, has_send_message)

    return {
        "conversation_id": target_conv_id,
        "status": status,
        "role": detected_role or "subagent",
        "prompt": prompt_text,
        "completed_files": completed_files,
        "diffs": diffs,
        "last_step": last_summary,
        "last_step_index": last_idx,
        "step_count": len(steps),
        "tool_calls_count": total_tool_calls,
        "error": error_msg,
    }
