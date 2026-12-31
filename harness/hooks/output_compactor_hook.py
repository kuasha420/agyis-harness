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

from harness.hooks.ast_compactor import fold_code
from harness.hooks.mcp_compactor import (
    STRUCTURED_TOOL_NAMES,
    compact_structured_tool,
    prune_specialized_mcp_payload,
)
from harness.hooks.read_ledger import evaluate_read
from harness.policy.loader import load_policy_safe
from harness.policy.models import ReadCompactorPolicy
from harness.utils.state import atomic_write_json, atomic_write_text, get_state_dir, sanitize_conv_id

# Configuration Constants
MAX_OUTPUT_CHARS = 2048
RE_CLI_MAX_OUTPUT_CHARS = 8192
DIFF_MAX_OUTPUT_CHARS = 8192
READ_FILE_MAX_OUTPUT_CHARS = 32768
HEAD_CHARS = 500
TAIL_CHARS = 1000
RE_CLI_HEAD_CHARS = 3000
RE_CLI_TAIL_CHARS = 3000
DIFF_HEAD_CHARS = 2500
DIFF_TAIL_CHARS = 2500
READ_FILE_HEAD_CHARS = 16000
READ_FILE_TAIL_CHARS = 16000
PRESLICE_THRESHOLD = 200_000
PRESLICE_CHUNK_SIZE = 100_000
MAX_PRESERVED_DIAGNOSTIC_LINES = 50
MAX_DIAGNOSTICS_LOG_BYTES = 262_144
MAX_COMPACTED_FILES_PER_CONV = 5
ERROR_KEYWORDS = ("exit code", "exit_code", "fatal", "error", "failure", "failed")

_UNIFIED_DIFF_START_RE = re.compile(
    r"(?m)^(?:diff --git |Index: |@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@)"
)
_UNIFIED_DIFF_PAIR_RE = re.compile(r"(?m)^---\s+\S+.*\n\+\+\+\s+\S+")
_STATIC_MARKDOWN_OR_BULLET_RE = re.compile(r"^\s*(?:[-*+]\s|#{1,6}\s|>\s?)")
_STATIC_DIFF_LINE_RE = re.compile(r"^[+-](?:\s{2,}|[A-Za-z_#\"'{(\[])")
_STATIC_YAML_LITERAL_RE = re.compile(
    r"^\s*[a-zA-Z_][a-zA-Z0-9_-]*:\s+(?:['\"`|\[]|true\b|false\b|null\b)"
)
_STATIC_YAML_WORKFLOW_KEY_RE = re.compile(r"^\s*(?:if|run|uses|on|jobs|steps):\s+")
_STATIC_GHA_ANNOTATION_RE = re.compile(r"""(?:echo|printf)\s+.*['"]::(?:error|warning|notice)::""")
_RE_CLI_CMD_RE = re.compile(
    r"(?:agyis|psl|harness(?:\.cli)?)\b.*\bre\s+(?:disasm|find|scan|xrefs|read)\b",
    re.I,
)
_RE_CLI_FIND_RE = re.compile(
    r"(?:agyis|psl|harness(?:\.cli)?)\b.*\bre\s+find\b",
    re.I,
)
_READONLY_AGYIS_CLI_RE = re.compile(
    r"(?:^|[;&|(\n]\s*)(?:(?:export\s+[^;\n]+;\s*)|(?:[A-Za-z_][A-Za-z0-9_]*=[^\s]+\s+))*"
    r"(?:\./)?(?:agyis|psl|python3?(?:\.\d+)?\s+-m\s+harness(?:\.cli)?)\s+"
    r"(?:--[a-z0-9-]+(?:=[^\s]+)?\s+)*"
    r"(?:status\b|doctor\b(?![^;&|\n]*--heal\b)|audit\b|intel\s+audit\b|rules\s+(?:--lint|lint|list|show)\b"
    r"|crosstalk\s+(?:list|search|status|inspect)\b"
    r"|fleet\s+(?:read|board-status|status)\b"
    r"|regent\s+(?:probe|status|ledger|brief)\b"
    r"|ext\s+(?:list|status|info|show|inspect|audit|lint|check|verify)\b)",
    re.I,
)
_MD_HEADING_RE = re.compile(r"^\s*#{1,6}\s+\S")
_SUMMARY_VERDICT_RE = re.compile(
    r"(?i)(?:^\s*(?:summary|verdict|result|fitness\s+score|total|status)\s*[:=]"
    r"|\b(?:PASSED|FAILED|PASS|FAIL|REJECT|APPROVED)\b.*(?:exit\s+code|\d+/\d+|tests?|checks?))"
)
MAX_PRESERVED_STRUCTURE_LINES = 20
_RULE_BAR_LINE_RE = re.compile(r"^\s*[━─]{8,}\s*$")
_AG_HEADER_LINE_RE = re.compile(
    r"^(?:Created At:|Completed At:|Duration:|A pre-tool hook changed)",
    re.I,
)
_STEP_TOOL_ERR_PREFIX_RE = re.compile(r"^\s*Encountered error in (?:step|tool) execution:\s*")
_STEP_TOOL_ERR_RE = re.compile(r"Encountered error in (?:step|tool) execution:")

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


def _is_unified_diff_output(output: str) -> bool:
    """Returns True when output begins with or resembles unified / git diff output."""
    sample = output[:8192]
    return bool(_UNIFIED_DIFF_START_RE.search(sample) or _UNIFIED_DIFF_PAIR_RE.search(sample))


def _slice_head_lines(output: str, head_chars: int) -> str:
    """Slices head up to head_chars, snapping backward to a newline boundary when possible."""
    if head_chars <= 0:
        return ""
    if len(output) <= head_chars:
        return output
    if output[head_chars] == "\n":
        return output[:head_chars]
    raw_head = output[:head_chars]
    last_nl = raw_head.rfind("\n")
    return raw_head[:last_nl] if last_nl > 0 else raw_head


def _slice_tail_lines(output: str, tail_chars: int) -> str:
    """Slices tail up to tail_chars, snapping forward to a newline boundary when possible."""
    if tail_chars <= 0:
        return ""
    if len(output) <= tail_chars:
        return output
    if output[-tail_chars - 1] == "\n":
        return output[-tail_chars:]
    raw_tail = output[-tail_chars:]
    first_nl = raw_tail.find("\n")
    if 0 <= first_nl < len(raw_tail) - 1:
        return raw_tail[first_nl + 1:]
    return raw_tail


def _is_static_diagnostic_line(raw_line: str, *, is_diff: bool = False) -> bool:
    """Skips static diff/YAML/markdown lines so source snippets aren't re-emitted as runtime errors."""
    if not raw_line or not raw_line.strip():
        return True
    if is_diff and raw_line.startswith(("+", "-", "@@ ", "diff --git ", "index ")):
        return True
    if raw_line.startswith(("+++ ", "--- ", "@@ ", "diff --git ")):
        return True
    if _STATIC_MARKDOWN_OR_BULLET_RE.match(raw_line) or _STATIC_DIFF_LINE_RE.match(raw_line):
        return True
    if _STATIC_YAML_LITERAL_RE.match(raw_line) or _STATIC_YAML_WORKFLOW_KEY_RE.match(raw_line):
        return True
    return bool(_STATIC_GHA_ANNOTATION_RE.search(raw_line))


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

    is_diff = _is_unified_diff_output(output)
    eff_max_chars = max_chars
    eff_head_chars = head_chars
    eff_tail_chars = tail_chars
    if is_diff and max_chars == MAX_OUTPUT_CHARS:
        eff_max_chars = DIFF_MAX_OUTPUT_CHARS
        if head_chars == HEAD_CHARS and tail_chars == TAIL_CHARS:
            eff_head_chars = DIFF_HEAD_CHARS
            eff_tail_chars = DIFF_TAIL_CHARS

    # Small output (<2KB, or <8KB for diffs) -> passed unmodified
    if len(output) <= eff_max_chars:
        return output

    # If output is too short for head + tail separation, return unmodified
    if len(output) <= (eff_head_chars + eff_tail_chars):
        return output

    head = _slice_head_lines(output, eff_head_chars)
    tail = _slice_tail_lines(output, eff_tail_chars)
    middle = output[len(head):len(output) - len(tail)]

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
        if not _is_static_diagnostic_line(line, is_diff=is_diff)
        and any(kw in line.lower() for kw in ERROR_KEYWORDS)
    ][:MAX_PRESERVED_DIAGNOSTIC_LINES]

    preserved_structure_lines: List[str] = []
    if not is_diff:
        seen_struct = set(preserved_diagnostic_lines)
        for line in candidate_lines:
            stripped = line.strip()[:200]
            if not stripped or stripped in seen_struct:
                continue
            if _MD_HEADING_RE.match(stripped) or _SUMMARY_VERDICT_RE.search(stripped):
                seen_struct.add(stripped)
                preserved_structure_lines.append(stripped)
                if len(preserved_structure_lines) >= MAX_PRESERVED_STRUCTURE_LINES:
                    break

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

    if preserved_structure_lines:
        structure_block = "\n".join(preserved_structure_lines)
        separator = (
            f"{separator}[... Preserved headings & summary lines ({len(preserved_structure_lines)}) ...]\n"
            f"{structure_block}\n"
            f"[... End preserved headings & summary ...]\n\n"
        )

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

    return output if len(compacted) >= len(output) else compacted


def _coerce_int(val: Any) -> Optional[int]:
    """Safely coerces ints or digit strings to int, rejecting booleans."""
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (ValueError, TypeError):
        return None


def _strip_leading_headers(text: str) -> str:
    """Strips leading Antigravity metadata headers and step/tool error prefixes before JSON parsing."""
    cur = text.lstrip()
    for _ in range(8):
        m = _STEP_TOOL_ERR_PREFIX_RE.match(cur)
        if m:
            cur = cur[m.end():].lstrip()
            continue
        first_nl = cur.find("\n")
        head = cur if first_nl == -1 else cur[:first_nl]
        if _AG_HEADER_LINE_RE.match(head):
            cur = "" if first_nl == -1 else cur[first_nl + 1:].lstrip()
            continue
        break
    return cur


def _unpack_content_list(val: Any) -> Optional[str]:
    """Unpacks MCP CallToolResult content list `[{'type': 'text', 'text': '...'}]` into joined text."""
    if not isinstance(val, list):
        return None
    texts = [
        item["text"]
        for item in val
        if isinstance(item, dict) and isinstance(item.get("text"), str)
    ]
    return "\n".join(texts) if texts else None


def _collect_status_containers(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Collects top-level payload plus nested response/result/output/content dicts (max depth 3)."""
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
        for key in (*_NESTED_RESPONSE_KEYS, "output", "content", "data", "error"):
            sub = cur.get(key)
            if isinstance(sub, dict):
                queue.append((sub, depth + 1))
            elif isinstance(sub, str):
                cleaned = _strip_leading_headers(sub)
                if cleaned.startswith("{"):
                    try:
                        parsed = json.loads(cleaned)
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


def _extract_raw_output_and_step(payload: Dict[str, Any]) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Extracts raw tool output text (and optional matched transcript step dict)."""
    for key in _OUTPUT_KEYS:
        val = payload.get(key)
        if val is None:
            continue
        if isinstance(val, dict):
            text = (
                val.get("content")
                or val.get("output")
                or val.get("stdout")
                or val.get("stderr")
                or (val.get("result") if isinstance(val.get("result"), str) else None)
                or val.get("text")
            )
            unpacked = _unpack_content_list(text)
            if unpacked is not None:
                raw_output = unpacked
            elif text is not None:
                raw_output = str(text)
            else:
                raw_output = json.dumps(val)
        elif isinstance(val, list):
            unpacked = _unpack_content_list(val)
            raw_output = unpacked if unpacked is not None else str(val)
        else:
            raw_output = str(val)
        if raw_output:
            return raw_output, None

    if not payload.get("transcriptPath"):
        return "", None
    t_path = Path(payload["transcriptPath"])
    if t_path.name == "transcript.jsonl":
        full_cand = t_path.with_name("transcript_full.jsonl")
        if full_cand.is_file():
            t_path = full_cand
    raw_step_idx = payload.get("stepIdx")
    if raw_step_idx is None:
        raw_step_idx = payload.get("step_index")
    step_idx = _coerce_int(raw_step_idx)
    if not t_path.exists() or step_idx is None:
        return "", None
    try:
        with open(t_path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line.strip():
                    continue
                step_data = json.loads(line)
                if not isinstance(step_data, dict):
                    continue
                s_idx = _coerce_int(step_data.get("step_index"))
                if s_idx in (step_idx, step_idx + 1) and (
                    step_data.get("content")
                    or step_data.get("error")
                    or str(step_data.get("status", "")).strip().upper() == "ERROR"
                ):
                    return str(step_data.get("content") or step_data.get("error") or ""), step_data
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
        sys.stderr.write(f"[AGYIS COMPACTOR] Warning: Failed reading transcript '{t_path}': {exc}\n")
    return "", None


def _extract_raw_output(payload: Dict[str, Any]) -> str:
    """Extracts raw tool output text from direct payload keys or transcriptPath fallback."""
    raw_output, _ = _extract_raw_output_and_step(payload)
    return raw_output


def _scan_container_status(
    container: Dict[str, Any],
    exit_code: int,
    is_error: bool,
) -> Tuple[int, bool]:
    """Updates (exit_code, is_error) from a single payload or nested response container."""
    if container.get("isError") is True or container.get("is_error") is True or container.get("ok") is False:
        is_error = True
        exit_code = exit_code or 1

    for code_key in ("exitCode", "exit_code", "returncode", "return_code"):
        parsed_code = _coerce_int(container.get(code_key))
        if parsed_code is not None and parsed_code != 0:
            exit_code = parsed_code
            is_error = True

    error_val = container.get("error")
    if error_val:
        is_error = True
        if isinstance(error_val, dict):
            raw_sub = next(
                (error_val.get(k) for k in ("exitCode", "exit_code", "code") if error_val.get(k) is not None),
                None,
            )
            sub_code = _coerce_int(raw_sub)
            if sub_code is not None and sub_code != 0:
                exit_code = sub_code
            else:
                exit_code = exit_code or 1
        else:
            m = re.search(r"(?:exit status|exit code|code)\s*[:=]?\s*(\d+)", str(error_val), re.I)
            if m:
                exit_code = int(m.group(1))
            else:
                exit_code = exit_code or 1

    status = str(container.get("status", "")).strip().upper()
    if status in ("ERROR", "FAILED", "FAIL", "FAILURE"):
        is_error = True
        exit_code = exit_code or 1
    return exit_code, is_error


def _detect_command_tool_failure(
    payload: Dict[str, Any],
    raw_output: str,
    tool_name: Optional[str],
    exit_code: int,
    is_error: bool,
) -> Tuple[int, bool]:
    """Detects step/tool execution errors across all tools and command-exit failures."""
    if not raw_output:
        return exit_code, is_error
    if _STEP_TOOL_ERR_RE.search(raw_output):
        return (exit_code or 1), True

    tc_obj = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    eff_tool = tool_name if tool_name is not None else (tc_obj.get("name") or payload.get("tool_name") or "")
    tc_args = tc_obj.get("args") if isinstance(tc_obj.get("args"), dict) else {}
    has_cmd_args = any(
        d.get(k) for d in (tc_args, payload) for k in ("CommandLine", "command")
    )
    eff_tool_lower = str(eff_tool or "").strip().lower()
    if eff_tool_lower not in _COMMAND_TOOL_NAMES and not (eff_tool_lower in ("", "unknown") and has_cmd_args):
        return exit_code, is_error

    m_exit = re.search(r"(?:failed with exit code|exited with code)\s*[:=]?\s*(\d+)", raw_output, re.I)
    if m_exit:
        code = int(m_exit.group(1))
        if code != 0:
            return code, True
    return exit_code, is_error


def _extract_command_line(payload: Dict[str, Any]) -> str:
    """Extracts CommandLine/command string from toolCall.args or top-level payload."""
    tc_obj = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    tc_args = tc_obj.get("args") if isinstance(tc_obj.get("args"), dict) else {}
    for src in (tc_args, payload):
        for key in ("CommandLine", "command"):
            val = src.get(key)
            if isinstance(val, str) and val.strip():
                return val
    return ""


def extract_output_and_status(payload: Dict[str, Any], tool_name: Optional[str] = None) -> Tuple[str, int, bool]:
    """
    Extracts output string, exit code, and error status from a PostToolUse payload.
    Supports payload and nested response wrappers:
      - output, toolOutput, tool_output, content, toolResponse, tool_response,
        toolResult, tool_result, response, result, stdout
      - error string or object, isError/is_error, ok: false, status
      - exitCode, exit_code, returncode, return_code
      - transcriptPath fallback (preferring sibling transcript_full.jsonl)
    """
    raw_output, step_data = _extract_raw_output_and_step(payload)
    exit_code = 0
    is_error = False
    for container in _collect_status_containers(payload):
        exit_code, is_error = _scan_container_status(container, exit_code, is_error)
    if step_data is not None:
        exit_code, is_error = _scan_container_status(step_data, exit_code, is_error)
    exit_code, is_error = _detect_command_tool_failure(payload, raw_output, tool_name, exit_code, is_error)
    return raw_output, exit_code, is_error


def _extract_workspace_dir(payload: Dict[str, Any]) -> Optional[Path]:
    """Extracts workspace root directory from common PostToolUse payload keys."""
    for key in ("workspaceDir", "workspace_dir", "cwd"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return Path(val.strip())
    paths = payload.get("workspacePaths")
    if isinstance(paths, list) and paths and isinstance(paths[0], str) and paths[0].strip():
        return Path(paths[0].strip())
    return None


def _compact_read_file_v22(
    payload: Dict[str, Any],
    *,
    raw_output: str,
    conv_id: str,
    step_idx: int,
    state_dir: Path,
    workspace_dir: Optional[Path],
    read_policy: Optional[ReadCompactorPolicy],
    db_dir: Optional[Path],
    db_path: Optional[Path],
) -> Tuple[str, str]:
    """Executes the 3-layer zero-token read compactor (dedup, diff, unsliced AST fold)."""
    eff_policy = read_policy if read_policy is not None else load_policy_safe(workspace_root=workspace_dir).read_compactor
    legacy = lambda: compact_output(raw_output, max_chars=READ_FILE_MAX_OUTPUT_CHARS, head_chars=READ_FILE_HEAD_CHARS, tail_chars=READ_FILE_TAIL_CHARS)
    if not eff_policy.enabled:
        return legacy(), "legacy_read"

    ev = evaluate_read(
        payload, raw_output=raw_output, conv_id=conv_id, step_idx=step_idx,
        policy=eff_policy, state_dir=state_dir, workspace_dir=workspace_dir,
        db_dir=db_dir, db_path=db_path,
    )
    if ev.action in ("dedup", "diff"):
        return ev.output, f"read_{ev.action}"
    if ev.action == "force_hydrate":
        return (raw_output if len(raw_output) <= READ_FILE_MAX_OUTPUT_CHARS else legacy()), "force_hydrate"

    if (
        ev.action == "pass"
        and ev.request is not None
        and not ev.request.is_sliced
        and len(raw_output) > eff_policy.ast_fold_threshold_chars
    ):
        folded = fold_code(raw_output, file_path=ev.request.raw_path, display_path=ev.request.display_path)
        if folded is not None and len(folded) < len(raw_output):
            return folded, "ast_fold"
    return legacy(), "head_tail"


def _dispatch_mcp_compaction(
    payload: Dict[str, Any],
    *,
    raw_output: str,
    exit_code: int,
    is_error: bool,
    state_dir: Path,
    workspace_dir: Optional[Path],
) -> Tuple[str, Optional[Tuple[bool, int, int]], str]:
    """Dispatches MCP responses to v2.2 specialized pruners first, falling back lazily to mcp_pruner."""
    spec = prune_specialized_mcp_payload(
        payload, raw_output=raw_output, exit_code=exit_code, is_error=is_error, workspace_dir=workspace_dir
    )
    if spec.get("handled"):
        out = str(spec.get("output", raw_output))
        orig = int(spec.get("orig_chars", len(raw_output)))
        return out, (bool(spec.get("was_pruned")), orig, int(spec.get("saved_chars", max(0, orig - len(out))))), f"mcp_{spec.get('server', 'specialized')}"
    try:
        from harness.hooks.mcp_pruner import prune_mcp_payload
        pruned = prune_mcp_payload(payload, raw_output=raw_output, exit_code=exit_code, is_error=is_error, state_dir=state_dir)
        out = str(pruned.get("output", raw_output))
        orig = int(pruned.get("orig_chars", len(raw_output)))
        return out, (bool(pruned.get("was_pruned")), orig, int(pruned.get("saved_chars", max(0, orig - len(out))))), "mcp_pruner"
    except ImportError:
        return raw_output, None, "mcp_passthrough"


def process_payload(
    payload: Dict[str, Any],
    state_dir: Optional[Path] = None,
    *,
    read_policy: Optional[ReadCompactorPolicy] = None,
    db_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Processes the hook payload, executes compaction, caches state, and returns metrics."""
    target_state_dir = state_dir or get_state_dir()
    conv_id = sanitize_conv_id(payload.get("conversationId") or payload.get("conversation_id"), default="default")
    raw_step = payload.get("stepIdx") if payload.get("stepIdx") is not None else payload.get("step_index")
    step_idx = _coerce_int(raw_step) or 0
    tool_call = payload.get("toolCall", {})
    tool_name = tool_call.get("name", "unknown") if isinstance(tool_call, dict) else "unknown"

    raw_output, exit_code, is_error = extract_output_and_status(payload, tool_name=tool_name)
    if payload.get("error"):
        is_error, exit_code = True, (exit_code or 1)
    cmd_line = _extract_command_line(payload)
    workspace_dir = _extract_workspace_dir(payload)
    mcp_metrics: Optional[Tuple[bool, int, int]] = None
    compaction_mode = "default"

    if is_error or exit_code != 0:
        compacted, compaction_mode = raw_output, "error_passthrough"
    elif tool_name == "call_mcp_tool" or tool_name.startswith("mcp_"):
        compacted, mcp_metrics, compaction_mode = _dispatch_mcp_compaction(
            payload, raw_output=raw_output, exit_code=exit_code, is_error=is_error,
            state_dir=target_state_dir, workspace_dir=workspace_dir,
        )
    elif tool_name in ("read_file", "view_file"):
        compacted, compaction_mode = _compact_read_file_v22(
            payload, raw_output=raw_output, conv_id=conv_id, step_idx=step_idx,
            state_dir=target_state_dir, workspace_dir=workspace_dir,
            read_policy=read_policy, db_dir=db_dir, db_path=db_path,
        )
    elif tool_name in STRUCTURED_TOOL_NAMES:
        compacted, _ = compact_structured_tool(
            tool_name, raw_output, conv_id=conv_id, step_idx=step_idx, state_dir=target_state_dir
        )
        compaction_mode = f"structured_{tool_name}"
    elif cmd_line and (_RE_CLI_CMD_RE.search(cmd_line) or _READONLY_AGYIS_CLI_RE.search(cmd_line)):
        eff_input = (
            "".join(ln for ln in raw_output.splitlines(keepends=True) if not _RULE_BAR_LINE_RE.match(ln))
            if (not is_error and _RE_CLI_FIND_RE.search(cmd_line))
            else raw_output
        )
        compacted = compact_output(
            eff_input, exit_code=exit_code, is_error=is_error,
            max_chars=RE_CLI_MAX_OUTPUT_CHARS, head_chars=RE_CLI_HEAD_CHARS, tail_chars=RE_CLI_TAIL_CHARS,
        )
    else:
        compacted = compact_output(raw_output, exit_code=exit_code, is_error=is_error, max_chars=MAX_OUTPUT_CHARS)

    if mcp_metrics is not None:
        was_compacted, orig_chars, saved_chars = mcp_metrics
    else:
        orig_chars = len(raw_output)
        was_compacted = len(compacted) < orig_chars
        saved_chars = max(0, orig_chars - len(compacted))

    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "conversationId": conv_id,
        "stepIdx": step_idx,
        "toolName": tool_name,
        "originalChars": orig_chars,
        "compactedChars": len(compacted),
        "savedChars": saved_chars,
        "wasCompacted": was_compacted,
        "exitCode": exit_code,
        "isError": is_error,
        "compactionMode": compaction_mode,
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
            _prune_conv_compacted_files(target_state_dir, conv_id, keep=MAX_COMPACTED_FILES_PER_CONV)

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


def _prune_conv_compacted_files(state_dir: Path, conv_id: str, keep: int = MAX_COMPACTED_FILES_PER_CONV) -> None:
    """Retains at most the newest `keep` compacted_{conv_id}_*.txt files per conversation."""
    prefix = f"compacted_{conv_id}_"
    try:
        matches = [
            entry for entry in state_dir.iterdir()
            if entry.name.startswith(prefix) and entry.name.endswith(".txt") and entry.is_file()
        ]
    except OSError:
        return
    if len(matches) <= keep:
        return
    scored: List[Tuple[float, str, Path]] = []
    for entry in matches:
        try:
            scored.append((entry.stat().st_mtime, entry.name, entry))
        except OSError:
            continue
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    for _, _, old_entry in scored[keep:]:
        try:
            old_entry.unlink(missing_ok=True)
        except (FileNotFoundError, OSError):
            pass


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
        if record.get("wasCompacted") and not record.get("isError") and not payload.get("error"):
            print(json.dumps({"overwriteResult": record["compactedOutput"]}))
            return
    except Exception as exc:
        sys.stderr.write(f"[AGYIS COMPACTOR] Warning: Unhandled exception in compactor main: {exc}\n")

    # PostToolUse contract expects an empty JSON object when not modifying output
    print(json.dumps({}))


if __name__ == "__main__":
    main()
