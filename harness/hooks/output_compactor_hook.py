#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
PSL Harness: PostToolUse Output Compactor & Telemetry Analyzer

Implements a smart 2KB compaction algorithm for tool execution outputs:
- Passes outputs <= 2048 chars unmodified.
- For outputs > 2048 chars:
  - If tool failed (exit_code != 0 or error present), preserves full diagnostic output.
  - If tool succeeded (exit_code == 0), preserves:
    1. First 500 characters (head context)
    2. Last 1,000 characters (tail/completion status)
    3. All lines in omitted middle containing exit code, fatal, error, or failure keywords.
- Caches compacted output and compaction metadata in /tmp/agyis_harness_state_{uid} (per harness/utils/state.py).
- Emits valid JSON `{}` on stdout per the official Antigravity PostToolUse contract.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

from harness.utils.state import atomic_write_json, atomic_write_text, get_state_dir, sanitize_conv_id

# Configuration Constants
MAX_OUTPUT_CHARS = 2048
READ_FILE_MAX_OUTPUT_CHARS = 32768
HEAD_CHARS = 500
TAIL_CHARS = 1000
READ_FILE_HEAD_CHARS = 16000
READ_FILE_TAIL_CHARS = 16000
PRESLICE_THRESHOLD = 200_000
PRESLICE_CHUNK_SIZE = 100_000
MAX_PRESERVED_DIAGNOSTIC_LINES = 50
MAX_DIAGNOSTICS_LOG_BYTES = 262_144
ERROR_KEYWORDS = ("exit code", "exit_code", "fatal", "error", "failure", "failed")

_NESTED_RESPONSE_KEYS = (
    "toolResponse",
    "tool_response",
    "toolResult",
    "tool_result",
    "toolOutput",
    "tool_output",
    "response",
    "result",
)
_OUTPUT_KEYS = (
    "output",
    "toolOutput",
    "tool_output",
    "content",
    "toolResponse",
    "tool_response",
    "toolResult",
    "tool_result",
    "response",
    "result",
    "stdout",
)


def compact_output(
    output: Optional[str],
    exit_code: int = 0,
    is_error: bool = False,
    max_chars: int = MAX_OUTPUT_CHARS,
    head_chars: int = HEAD_CHARS,
    tail_chars: int = TAIL_CHARS,
) -> str:
    """
    Compacts tool output if it exceeds max_chars and the tool invocation succeeded.

    If exit_code != 0 or is_error is True, the full output is preserved unmodified.
    If len(output) <= max_chars, output is preserved unmodified.

    Returns:
        Compacted output string (or original string if not compacted).
    """
    if output is None:
        return ""
    if not isinstance(output, str):
        output = str(output)

    # Invariant: Failing output (non-zero exit code) -> full error preserved
    if exit_code != 0 or is_error:
        return output

    # Small output (<2KB) -> passed unmodified
    if len(output) <= max_chars:
        return output

    # If output is too short for head + tail separation, return unmodified
    if len(output) <= (head_chars + tail_chars):
        return output

    head = output[:head_chars]
    tail = output[-tail_chars:]
    middle = output[head_chars:-tail_chars]

    # Pre-slice character chunks before splitlines if middle exceeds threshold (DEFECT-001 / DEF-04)
    if len(middle) > PRESLICE_THRESHOLD:
        head_chunk = middle[:PRESLICE_CHUNK_SIZE]
        tail_chunk = middle[-PRESLICE_CHUNK_SIZE:]
        candidate_lines = head_chunk.splitlines() + tail_chunk.splitlines()
    else:
        candidate_lines = middle.splitlines()

    # Preserve lines in candidate chunks containing error, fatal, failure, or exit code keywords (max 50 lines)
    preserved_diagnostic_lines: List[str] = [
        line.strip()
        for line in candidate_lines
        if line.strip() and any(kw in line.lower() for kw in ERROR_KEYWORDS)
    ][:MAX_PRESERVED_DIAGNOSTIC_LINES]

    omitted_chars = len(middle)

    if preserved_diagnostic_lines:
        diagnostic_block = "\n".join(preserved_diagnostic_lines)
        separator = (
            f"\n\n[... AGYIS Compactor: {omitted_chars:,} characters truncated | "
            f"{len(preserved_diagnostic_lines)} diagnostic lines preserved ...]\n"
            f"{diagnostic_block}\n"
            f"[... End preserved diagnostics ...]\n\n"
        )
    else:
        separator = f"\n\n[... AGYIS Compactor: {omitted_chars:,} characters truncated ...]\n\n"

    compacted = f"{head}{separator}{tail}"

    # Preserve outer structural JSON syntax brackets if original had them
    stripped_orig = output.strip()
    if stripped_orig.startswith("{") and stripped_orig.endswith("}"):
        if not compacted.strip().startswith("{"):
            compacted = "{\n" + compacted
        if not compacted.strip().endswith("}"):
            compacted = compacted + "\n}"
    elif stripped_orig.startswith("[") and stripped_orig.endswith("]"):
        if not compacted.strip().startswith("["):
            compacted = "[\n" + compacted
        if not compacted.strip().endswith("]"):
            compacted = compacted + "\n]"

    return compacted


def _coerce_int(val: Any) -> Optional[int]:
    """Safely coerces ints or digit strings to int, rejecting booleans."""
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (ValueError, TypeError):
        return None


def _collect_status_containers(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Collects top-level payload plus nested response/result dicts (max depth 3)."""
    containers: List[Dict[str, Any]] = []
    queue: List[Tuple[Dict[str, Any], int]] = [(payload, 0)]
    seen: set[int] = set()
    while queue:
        cur, depth = queue.pop(0)
        obj_id = id(cur)
        if obj_id in seen:
            continue
        seen.add(obj_id)
        containers.append(cur)
        if depth >= 3:
            continue
        for key in (*_NESTED_RESPONSE_KEYS, "data", "error"):
            sub = cur.get(key)
            if isinstance(sub, dict):
                queue.append((sub, depth + 1))
            elif isinstance(sub, str) and sub.lstrip().startswith("{"):
                try:
                    parsed = json.loads(sub)
                    if isinstance(parsed, dict):
                        queue.append((parsed, depth + 1))
                except (json.JSONDecodeError, ValueError):
                    pass
    return containers


_COMMAND_TOOL_NAMES: frozenset[str] = frozenset({
    "run_command",
    "execute_command",
    "bash",
    "shell",
    "terminal",
    "exec_command",
})


def extract_output_and_status(payload: Dict[str, Any], tool_name: Optional[str] = None) -> Tuple[str, int, bool]:
    """
    Extracts output string, exit code, and error status from a PostToolUse payload.
    Supports payload and nested response wrappers:
      - output, toolOutput, tool_output, content, toolResponse, tool_response,
        toolResult, tool_result, response, result, stdout
      - error string or object, isError/is_error, status
      - exitCode, exit_code, returncode, return_code
      - transcriptPath fallback
    """
    raw_output = ""
    for key in _OUTPUT_KEYS:
        val = payload.get(key)
        if val is not None:
            if isinstance(val, dict):
                text = (
                    val.get("content")
                    or val.get("output")
                    or val.get("stdout")
                    or val.get("stderr")
                    or (val.get("result") if isinstance(val.get("result"), str) else None)
                    or val.get("text")
                )
                raw_output = str(text) if text is not None else json.dumps(val)
            else:
                raw_output = str(val)
            if raw_output:
                break

    # If output not directly in payload, attempt transcript lookup
    if not raw_output and payload.get("transcriptPath"):
        t_path = Path(payload["transcriptPath"])
        raw_step_idx = payload.get("stepIdx")
        if raw_step_idx is None:
            raw_step_idx = payload.get("step_index")
        step_idx = _coerce_int(raw_step_idx)
        if t_path.exists() and step_idx is not None:
            try:
                with open(t_path, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if not line.strip():
                            continue
                        step_data = json.loads(line)
                        s_idx = _coerce_int(step_data.get("step_index"))
                        # Tool output is either at step_idx or step_idx + 1
                        if s_idx in (step_idx, step_idx + 1) and step_data.get("content"):
                            raw_output = str(step_data["content"])
                            break
            except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
                sys.stderr.write(f"[AGYIS COMPACTOR] Warning: Failed reading transcript '{t_path}': {exc}\n")

    # Status and exit code detection across top-level and nested response containers
    exit_code = 0
    is_error = False
    for container in _collect_status_containers(payload):
        if container.get("isError") is True or container.get("is_error") is True:
            is_error = True
            if exit_code == 0:
                exit_code = 1

        for code_key in ("exitCode", "exit_code", "returncode", "return_code"):
            parsed_code = _coerce_int(container.get(code_key))
            if parsed_code is not None and parsed_code != 0:
                exit_code = parsed_code
                is_error = True

        error_val = container.get("error")
        if error_val:
            is_error = True
            if isinstance(error_val, dict):
                sub_code = _coerce_int(
                    error_val.get("exitCode")
                    if error_val.get("exitCode") is not None
                    else (
                        error_val.get("exit_code")
                        if error_val.get("exit_code") is not None
                        else error_val.get("code")
                    )
                )
                if sub_code is not None and sub_code != 0:
                    exit_code = sub_code
                elif exit_code == 0:
                    exit_code = 1
            else:
                m = re.search(r"(?:exit status|exit code|code)\s*[:=]?\s*(\d+)", str(error_val), re.I)
                if m:
                    exit_code = int(m.group(1))
                elif exit_code == 0:
                    exit_code = 1

        status = str(container.get("status", "")).strip().upper()
        if status in ("ERROR", "FAILED", "FAIL", "FAILURE"):
            is_error = True
            if exit_code == 0:
                exit_code = 1

    # 4. Content-based exit code detection (strictly gated to command-execution tools)
    eff_tool = tool_name
    tc_obj = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    if eff_tool is None:
        eff_tool = tc_obj.get("name") or payload.get("tool_name") or ""
    tc_args = tc_obj.get("args") if isinstance(tc_obj.get("args"), dict) else {}
    has_cmd_args = bool(
        tc_args.get("CommandLine")
        or tc_args.get("command")
        or payload.get("CommandLine")
        or payload.get("command")
    )
    eff_tool_lower = str(eff_tool or "").strip().lower()
    is_command_tool = eff_tool_lower in _COMMAND_TOOL_NAMES or (
        eff_tool_lower in ("", "unknown") and has_cmd_args
    )

    if raw_output and is_command_tool:
        m_exit = re.search(r"(?:failed with exit code|exited with code)\s*[:=]?\s*(\d+)", raw_output, re.I)
        if m_exit:
            code = int(m_exit.group(1))
            if code != 0:
                exit_code = code
                is_error = True
        elif "Encountered error in tool execution:" in raw_output:
            is_error = True
            if exit_code == 0:
                exit_code = 1

    return raw_output, exit_code, is_error


def process_payload(payload: Dict[str, Any], state_dir: Optional[Path] = None) -> Dict[str, Any]:
    """
    Processes the hook payload, executes compaction, caches state, and returns metrics.
    """
    target_state_dir = state_dir or get_state_dir()
    conv_id = sanitize_conv_id(payload.get("conversationId") or payload.get("conversation_id"), default="default")
    raw_step = payload.get("stepIdx")
    if raw_step is None:
        raw_step = payload.get("step_index")
    step_idx = _coerce_int(raw_step)
    if step_idx is None:
        step_idx = 0
    tool_call = payload.get("toolCall", {})
    tool_name = tool_call.get("name", "unknown") if isinstance(tool_call, dict) else "unknown"

    raw_output, exit_code, is_error = extract_output_and_status(payload, tool_name=tool_name)
    if tool_name in ("read_file", "view_file"):
        compacted = compact_output(
            raw_output,
            exit_code=exit_code,
            is_error=is_error,
            max_chars=READ_FILE_MAX_OUTPUT_CHARS,
            head_chars=READ_FILE_HEAD_CHARS,
            tail_chars=READ_FILE_TAIL_CHARS,
        )
    else:
        compacted = compact_output(
            raw_output,
            exit_code=exit_code,
            is_error=is_error,
            max_chars=MAX_OUTPUT_CHARS,
        )

    was_compacted = len(compacted) < len(raw_output)
    saved_chars = max(0, len(raw_output) - len(compacted))

    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "conversationId": conv_id,
        "stepIdx": step_idx,
        "toolName": tool_name,
        "originalChars": len(raw_output),
        "compactedChars": len(compacted),
        "savedChars": saved_chars,
        "wasCompacted": was_compacted,
        "exitCode": exit_code,
        "isError": is_error,
        "compactedOutput": compacted,
    }

    # Cache state and diagnostics safely
    try:
        target_state_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        sys.stderr.write(f"[AGYIS COMPACTOR] Warning: Failed creating state dir '{target_state_dir}': {exc}\n")

    try:
        # Write latest compaction metadata
        atomic_write_json(target_state_dir / f"compactor_{conv_id}.json", record, indent=2)
        atomic_write_json(target_state_dir / "last_compaction.json", record, indent=2)

        # Write compacted output if compacted or needed for inspection
        if was_compacted:
            atomic_write_text(target_state_dir / f"compacted_{conv_id}_{step_idx}.txt", compacted, encoding="utf-8")
            atomic_write_text(target_state_dir / "last_compacted_output.txt", compacted, encoding="utf-8")

        # Append to bounded diagnostic log (rotate at MAX_DIAGNOSTICS_LOG_BYTES)
        log_path = target_state_dir / "compactor_diagnostics.log"
        if log_path.is_file() and log_path.stat().st_size >= MAX_DIAGNOSTICS_LOG_BYTES:
            os.replace(log_path, target_state_dir / "compactor_diagnostics.log.1")
        log_line = (
            f"[{record['timestamp']}] [{conv_id}] Step {step_idx} ({tool_name}): "
            f"{len(raw_output)} -> {len(compacted)} chars (saved {saved_chars}, "
            f"exit={exit_code}, compacted={was_compacted})\n"
        )
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(log_line)
    except Exception as exc:
        sys.stderr.write(f"[AGYIS COMPACTOR] Warning: Failed persisting compactor state: {exc}\n")

    return record


def main() -> None:
    """CLI hook entrypoint adhering to the official PostToolUse contract."""
    try:
        raw_stdin = sys.stdin.read()
        if not raw_stdin.strip():
            print(json.dumps({}))
            return
        payload = json.loads(raw_stdin)
        if not isinstance(payload, dict):
            print(json.dumps({}))
            return
        record = process_payload(payload)
        if record.get("wasCompacted"):
            print(json.dumps({"overwriteResult": record["compactedOutput"]}))
            return
    except Exception as exc:
        sys.stderr.write(f"[AGYIS COMPACTOR] Warning: Unhandled exception in compactor main: {exc}\n")

    # PostToolUse contract expects an empty JSON object when not modifying output
    print(json.dumps({}))


if __name__ == "__main__":
    main()
