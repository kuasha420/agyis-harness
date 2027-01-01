#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Harness: PostToolUse Zero-Token-on-Pass Edit Guard & Fuzzy Mismatch Recovery (v2.2 Wave 1).

- On PASS (`error == ""`): runs fast deterministic syntax validation by file extension
  (`.py` ast.parse + opportunistic ruff E9/F, `.json`, `.toml`, `.xml`/`.svg`,
  opportunistic `.sh`/`.bash` `bash -n`, opportunistic `.js`/`.mjs`/`.cjs` `node --check`).
  Emits strictly `{}` (0 tokens) when valid or unsupported; appends a compact 3-6 line
  `[AGYIS:SYNTAX_ERR ...]` block via `overwriteResult` ONLY on syntax failure.
- On FAIL (`error != ""`): per Probe 1 (#57), Antigravity ignores `overwriteResult` on
  `status=7` error steps. Instead locates the closest matching disk block via bounded
  sliding-window `difflib.SequenceMatcher` and enqueues a compact one-shot `±3`-line
  `[AGYIS:EDIT_HINT ...]` snippet (<=800 chars) via `wire_compat.enqueue_pending_advisory()`,
  returning `{}` to `PostToolUse`.

Zero LLM tokens, <15ms hot path, pure CPython >=3.12 stdlib, fail-open `{}` on error.
"""

from __future__ import annotations

import ast
import difflib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib
from typing import Any, Dict, List, Mapping, Optional, Tuple
import xml.etree.ElementTree as ET

from harness.hooks.wire_compat import (
    MAX_HOOK_PAYLOAD_BYTES,
    emit_stderr_diagnostic,
    enqueue_pending_advisory,
    normalize_hook_payload,
    read_hook_stdin,
)
from harness.policy.loader import load_policy_safe
from harness.policy.models import AgyisPolicy

EDIT_GUARD_TOOLS: frozenset[str] = frozenset({
    "edit_file",
    "write_file",
    "replace_file_content",
    "write_to_file",
    "multi_replace_file_content",
})
MAX_SYNTAX_CHECK_BYTES: int = 2_097_152
MAX_FUZZY_FILE_BYTES: int = 524_288
MAX_EDIT_HINT_CHARS: int = 800
SUBPROCESS_TIMEOUT_S: float = 1.5 if sys.platform == "win32" else 0.15
FUZZY_MIN_SCORE: float = 0.35
MAX_CANDIDATE_WINDOWS: int = 64
MAX_TARGET_COMPARE_LINES: int = 40

_TOML_LINE_RE = re.compile(r"\bline\s+(\d+)\b", re.IGNORECASE)
_BASH_LINE_RE = re.compile(r"\bline\s+(\d+)\s*:", re.IGNORECASE)
_NODE_LINE_RE = re.compile(r":(\d+)\s*$")
_RUFF_LINE_RE = re.compile(r":(\d+):\d+:\s*(.+)$")
_WORD_RE = re.compile(r"[A-Za-z0-9_]{2,}")


def _extract_workspace_root(payload: Mapping[str, Any]) -> Optional[Path]:
    ws_paths = payload.get("workspacePaths")
    if isinstance(ws_paths, list):
        for item in ws_paths:
            if isinstance(item, str) and item.strip():
                return Path(item.strip())
    for key in ("workspace_dir", "workspaceDir", "workspaceRoot", "cwd"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return Path(val.strip())
    return None


def _extract_target_path(args: Mapping[str, Any], ws_root: Optional[Path]) -> Optional[Path]:
    for key in ("Path", "path", "TargetFile", "target_file", "file_path", "filePath", "AbsolutePath", "absolute_path"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            p = Path(val.strip()).expanduser()
            if not p.is_absolute() and ws_root is not None:
                p = ws_root / p
            return p
    return None


def _extract_error_and_result(payload: Mapping[str, Any]) -> Tuple[str, str]:
    """Returns (error_text, result_text) from a normalized PostToolUse payload."""
    error_text = ""
    raw_err = payload.get("error")
    if isinstance(raw_err, str) and raw_err.strip():
        error_text = raw_err.strip()
    elif isinstance(raw_err, dict) and raw_err:
        error_text = str(raw_err.get("message") or raw_err.get("error") or json.dumps(raw_err)).strip()

    if not error_text:
        if payload.get("isError") is True or payload.get("is_error") is True:
            error_text = "tool error"
        elif str(payload.get("status", "")).strip().upper() in ("ERROR", "FAILED", "FAIL", "FAILURE"):
            error_text = "tool error"
        else:
            for key in ("toolResponse", "toolOutput", "toolResult", "response", "result"):
                sub = payload.get(key)
                if isinstance(sub, Mapping):
                    sub_err = sub.get("error")
                    if sub_err:
                        error_text = str(sub_err).strip()
                        break
                    if sub.get("isError") is True or sub.get("is_error") is True:
                        error_text = "tool error"
                        break

    result_text = ""
    for key in ("result", "toolOutput", "toolResponse", "output", "content"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            result_text = val
            break
        if isinstance(val, Mapping):
            for inner_k in ("output", "content", "text", "result"):
                inner = val.get(inner_k)
                if isinstance(inner, str) and inner.strip():
                    result_text = inner
                    break
            if result_text:
                break
    return error_text, result_text


def _run_bounded_checker(cmd: List[str], timeout_s: float = SUBPROCESS_TIMEOUT_S) -> Optional[Tuple[int, str, str]]:
    """Runs an opportunistic external syntax checker with strict timeout; returns None on timeout/OSError."""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except (OSError, subprocess.SubprocessError):
        return None


def _check_python_syntax(path: Path, text: str) -> Optional[Tuple[int, str]]:
    try:
        ast.parse(text, filename=str(path))
    except (SyntaxError, ValueError) as exc:
        line_no = int(getattr(exc, "lineno", None) or 1)
        msg = (getattr(exc, "msg", None) or str(exc)).strip()
        return line_no, msg

    ruff_bin = shutil.which("ruff")
    if ruff_bin:
        res = _run_bounded_checker([ruff_bin, "check", "--select", "E9,F", "--no-fix", str(path)])
        if res is not None and res[0] != 0:
            combined = (res[1] or res[2]).strip()
            for raw_ln in combined.splitlines():
                ln = raw_ln.strip()
                if not ln or ln.startswith("Found "):
                    continue
                m = _RUFF_LINE_RE.search(ln)
                if m:
                    return int(m.group(1)), m.group(2).strip()
                return 1, ln[:160]
    return None


def _check_shell_or_js(path: Path, suffix: str) -> Optional[Tuple[int, str]]:
    if suffix in (".sh", ".bash"):
        bash_bin = shutil.which("bash")
        if not bash_bin:
            return None
        res = _run_bounded_checker([bash_bin, "-n", str(path)])
        if res is None or res[0] == 0:
            return None
        err_lines = [ln.strip() for ln in (res[2] or res[1]).splitlines() if ln.strip()]
        first = err_lines[0] if err_lines else "bash syntax error"
        m = _BASH_LINE_RE.search(first)
        line_no = int(m.group(1)) if m else 1
        return line_no, first[:180]

    node_bin = shutil.which("node")
    if not node_bin:
        return None
    res = _run_bounded_checker([node_bin, "--check", str(path)])
    if res is None or res[0] == 0:
        return None
    err_lines = [ln.strip() for ln in (res[2] or res[1]).splitlines() if ln.strip()]
    line_no = 1
    msg = "JavaScript syntax error"
    for ln in err_lines:
        if line_no == 1:
            m = _NODE_LINE_RE.search(ln)
            if m:
                line_no = int(m.group(1))
        if "SyntaxError:" in ln or "Error:" in ln:
            msg = ln[:180]
            break
    else:
        if err_lines:
            msg = err_lines[-1][:180]
    return line_no, msg


def check_file_syntax(path: Path) -> Optional[Tuple[int, str, List[str]]]:
    """Runs fast deterministic syntax check by extension. Returns (line, msg, file_lines) or None on pass."""
    suffix = path.suffix.lower()
    if suffix not in (".py", ".json", ".toml", ".xml", ".svg", ".sh", ".bash", ".js", ".mjs", ".cjs"):
        return None
    try:
        st = path.stat()
        if not path.is_file() or st.st_size > MAX_SYNTAX_CHECK_BYTES:
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    err: Optional[Tuple[int, str]] = None
    if suffix == ".py":
        err = _check_python_syntax(path, text)
    elif suffix == ".json":
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            err = (int(exc.lineno or 1), exc.msg.strip())
    elif suffix == ".toml":
        try:
            tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raw_msg = str(exc).strip()
            m = _TOML_LINE_RE.search(raw_msg)
            err = (int(m.group(1)) if m else 1, raw_msg[:180])
    elif suffix in (".xml", ".svg"):
        try:
            ET.fromstring(text)
        except ET.ParseError as exc:
            pos = getattr(exc, "position", None)
            line_no = int(pos[0]) if isinstance(pos, tuple) and pos else 1
            err = (line_no, str(exc).strip()[:180])
    else:
        err = _check_shell_or_js(path, suffix)

    if err is None:
        return None
    return err[0], err[1], text.splitlines()


def format_syntax_error(path: Path, line_no: int, msg: str, file_lines: List[str]) -> str:
    """Formats a compact 3-6 line [AGYIS:SYNTAX_ERR ...] diagnostic block."""
    clean_msg = " ".join(msg.split())[:160]
    lines: List[str] = [f"[AGYIS:SYNTAX_ERR path={path} line={line_no} msg={clean_msg}]"]
    total = len(file_lines)
    if total > 0:
        idx = max(0, min(total - 1, line_no - 1))
        lo = max(0, idx - 1)
        hi = min(total, idx + 2)
        for i in range(lo, hi):
            marker = ">" if i == idx else " "
            snippet = file_lines[i][:120]
            lines.append(f"{marker} {i + 1}: {snippet}")
    if len(lines) < 3:
        lines.append(f"  detail: {clean_msg}")
    lines.append("Fix the syntax error before running tests or moving on.")
    return "\n".join(lines[:6])


def _extract_mismatch_target(args: Mapping[str, Any], file_text: str) -> str:
    for key in ("Target", "target", "TargetContent", "target_content", "old_string", "oldString"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val
    edits = args.get("Edits") or args.get("edits") or args.get("ReplacementChunks")
    if isinstance(edits, list):
        for item in edits:
            if not isinstance(item, Mapping):
                continue
            cand = item.get("Target") or item.get("target") or item.get("TargetContent") or item.get("target_content")
            if isinstance(cand, str) and cand.strip() and cand not in file_text:
                return cand
    return ""


def _select_candidate_starts(
    file_lines: List[str],
    target_lines: List[str],
    win_len: int,
) -> List[int]:
    """Selects up to MAX_CANDIDATE_WINDOWS promising start indices for sliding-window matching."""
    n_lines = len(file_lines)
    max_start = max(0, n_lines - win_len)
    if max_start <= 120:
        return list(range(0, max_start + 1))

    non_empty = [ln.strip() for ln in target_lines if ln.strip()]
    anchor_line = non_empty[0] if non_empty else ""
    target_words = set(_WORD_RE.findall("\n".join(non_empty[:10]).lower()))

    scored: List[Tuple[float, int]] = []
    for idx, line in enumerate(file_lines):
        stripped = line.strip()
        if not stripped:
            continue
        score = 0.0
        if anchor_line and (anchor_line in stripped or stripped in anchor_line):
            score += 3.0
        if target_words:
            line_words = set(_WORD_RE.findall(stripped.lower()))
            overlap = len(line_words & target_words)
            if overlap:
                score += overlap / max(1, len(line_words))
        if score > 0.0:
            scored.append((score, min(idx, max_start)))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    starts: List[int] = []
    seen: set[int] = set()
    for _, idx in scored:
        for delta in (0, -1, 1, -2):
            cand = max(0, min(max_start, idx + delta))
            if cand not in seen:
                seen.add(cand)
                starts.append(cand)
                if len(starts) >= MAX_CANDIDATE_WINDOWS:
                    return starts

    stride = max(1, max_start // max(1, MAX_CANDIDATE_WINDOWS - len(starts)))
    for cand in range(0, max_start + 1, stride):
        if cand not in seen:
            seen.add(cand)
            starts.append(cand)
            if len(starts) >= MAX_CANDIDATE_WINDOWS:
                break
    return starts


def build_fuzzy_edit_hint(path: Path, target: str, file_text: str) -> Optional[str]:
    """Finds closest matching disk block via bounded SequenceMatcher and builds a <=800 char ±3-line hint."""
    file_lines = file_text.splitlines()
    target_lines = target.splitlines()
    if not file_lines or not target_lines:
        return None

    win_len = max(1, min(len(target_lines), MAX_TARGET_COMPARE_LINES, len(file_lines)))
    target_chunk = "\n".join(target_lines[:win_len])
    candidates = _select_candidate_starts(file_lines, target_lines[:win_len], win_len)

    best_score = 0.0
    best_start = 0
    for start in candidates:
        cand_chunk = "\n".join(file_lines[start : start + win_len])
        matcher = difflib.SequenceMatcher(None, target_chunk, cand_chunk, autojunk=False)
        if matcher.quick_ratio() < max(FUZZY_MIN_SCORE, best_score - 0.05):
            continue
        ratio = matcher.ratio()
        if ratio > best_score:
            best_score = ratio
            best_start = start

    if best_score < FUZZY_MIN_SCORE:
        return None

    ctx_start = max(0, best_start - 3)
    ctx_end = min(len(file_lines), best_start + win_len + 3)
    l_start = ctx_start + 1
    l_end = ctx_end
    header = f"[AGYIS:EDIT_HINT path={path} lines=L{l_start}-L{l_end}]"
    anchor_tip = f"Anchor: if read_file was AST-folded, re-read StartLine={l_start} EndLine={l_end}."

    out_lines: List[str] = [header, anchor_tip]
    used = len(header) + 1 + len(anchor_tip)
    for idx in range(ctx_start, ctx_end):
        entry = f"{idx + 1}: {file_lines[idx]}"
        if len(entry) > 160:
            entry = entry[:157] + "..."
        needed = 1 + len(entry)
        if used + needed > MAX_EDIT_HINT_CHARS:
            remaining = MAX_EDIT_HINT_CHARS - used - 4
            if remaining > 12:
                out_lines.append(entry[:remaining] + "...")
            break
        out_lines.append(entry)
        used += needed

    hint = "\n".join(out_lines)
    return hint[:MAX_EDIT_HINT_CHARS]


def evaluate_edit_guard(
    payload: Mapping[str, Any],
    *,
    policy: Optional[AgyisPolicy] = None,
    state_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Evaluates PostToolUse edit_guard: 0-token pass, syntax error overwrite, or mismatch advisory queue."""
    norm = normalize_hook_payload(payload, alias_tools=True)
    if not norm:
        return {}
    tool_name = str(norm.get("toolName") or "").strip()
    if tool_name not in EDIT_GUARD_TOOLS:
        return {}

    ws_root = _extract_workspace_root(norm)
    eff_policy = policy if policy is not None else load_policy_safe(workspace_root=ws_root)
    eg_cfg = eff_policy.edit_guard
    if not eg_cfg.enabled:
        return {}

    tc = norm.get("toolCall") if isinstance(norm.get("toolCall"), Mapping) else {}
    args = tc.get("args") if isinstance(tc.get("args"), Mapping) else {}
    target_path = _extract_target_path(args, ws_root)
    if target_path is None:
        return {}

    error_text, result_text = _extract_error_and_result(norm)
    if not error_text:
        if not eg_cfg.syntax_check_on_pass:
            return {}
        syntax_err = check_file_syntax(target_path)
        if syntax_err is None:
            return {}
        line_no, msg, file_lines = syntax_err
        err_block = format_syntax_error(target_path, line_no, msg, file_lines)
        combined = f"{result_text.rstrip()}\n\n{err_block}" if result_text.strip() else err_block
        return {"overwriteResult": combined}

    # On FAIL (error != ""): Antigravity does not apply overwriteResult to status=7 error steps (#57 Probe 1).
    if eg_cfg.fuzzy_recovery_on_mismatch:
        try:
            if target_path.is_file() and 0 < target_path.stat().st_size <= MAX_FUZZY_FILE_BYTES:
                file_text = target_path.read_text(encoding="utf-8", errors="replace")
                target_str = _extract_mismatch_target(args, file_text)
                if target_str and target_str not in file_text:
                    hint = build_fuzzy_edit_hint(target_path, target_str, file_text)
                    if hint:
                        conv_id = str(norm.get("conversationId") or "default").strip() or "default"
                        enqueue_pending_advisory(conv_id, hint, state_dir=state_dir)
        except OSError:
            pass
    return {}


def main() -> None:
    """CLI entrypoint for PostToolUse edit_guard hook (fail-open `{}`)."""
    try:
        raw_stdin = read_hook_stdin(MAX_HOOK_PAYLOAD_BYTES, label="AGYIS EDIT GUARD")
        if not raw_stdin.strip():
            sys.stdout.write("{}\n")
            sys.stdout.flush()
            return
        parsed = json.loads(raw_stdin)
        if not isinstance(parsed, dict):
            sys.stdout.write("{}\n")
            sys.stdout.flush()
            return
        result = evaluate_edit_guard(parsed)
        sys.stdout.write(json.dumps(result) + "\n")
        sys.stdout.flush()
    except Exception as exc:
        emit_stderr_diagnostic(f"[AGYIS EDIT GUARD] Fail-open error: {exc}")
        sys.stdout.write("{}\n")
        sys.stdout.flush()


__all__ = [
    "EDIT_GUARD_TOOLS",
    "MAX_EDIT_HINT_CHARS",
    "MAX_FUZZY_FILE_BYTES",
    "build_fuzzy_edit_hint",
    "check_file_syntax",
    "evaluate_edit_guard",
    "format_syntax_error",
    "main",
]


if __name__ == "__main__":
    main()
