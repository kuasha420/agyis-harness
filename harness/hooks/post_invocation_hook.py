# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Harness: Bounded Active PostInvocation Lifecycle Hook (Wave 5.2, Q8).

Emits strictly `{"injectSteps": [...], "terminationBehavior": "force_continue" | "terminate" | ""}`
using nested `build_system_message_step(...)` entries. Active by default (Q8) unless disabled
by `AGYIS_POST_INVOCATION_ENABLED=0` or `[post_invocation].enabled = false` in `.agyis/policy.toml`.
Enforces a strict 2-attempt per-turn anti-deadlock valve and always fails open (exit 0).
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import tomllib
import traceback
from typing import Any, Dict, List, Optional, Tuple, Union

from harness.hooks.pre_invocation_steps import _has_indexed_re_workspace
from harness.hooks.wire_compat import MAX_HOOK_PAYLOAD_BYTES, build_system_message_step, emit_stderr_diagnostic, parse_hook_payload, read_hook_stdin
from harness.trajectory import infer_model_context_window, read_db_trajectory_state
from harness.trajectory.safety_classifier import inspect_safety_retry_tail
from harness.utils.state import atomic_write_json, get_state_dir, sanitize_conv_id

HARD_MAX_FORCE_CONTINUE: int = 2
MAX_TRANSCRIPT_TAIL_BYTES: int = 65_536
MAX_SPEC_FILE_BYTES, MAX_SPEC_FILES_SCANNED, MAX_SPEC_HITS_DISPLAY = 262_144, 50, 10
DEFAULT_SEND_MESSAGE_BYTES, DEFAULT_RE_MATERIALIZE_STEPS, DEFAULT_RE_MATERIALIZE_CTX_PCT, MIN_RE_CTX_STEP_DELTA = 4096, 50, 60, 15
MIN_RE_MATERIALIZE_CTX_GATE_PCT: float = 40.0
_DIRTYROOM_LEAK_RE = re.compile(r"(?:\.dirtyroom[/\\]|dirtyroom\.db|dirtyroom\.env)")
_ALLOW_MARKER = "# agyis: allow-dirtyroom-ref"
_DISABLE_VALUES, _ENABLE_VALUES = frozenset({"0", "false", "no", "off"}), frozenset({"1", "true", "yes", "on"})
_SEND_MSG_NAMES, _SEND_MSG_ARG_KEYS = frozenset({"send_message", "default_api:send_message"}), ("Message", "message", "text", "content")
_SPEC_WRITE_TOOLS = frozenset({"write_file", "write_to_file", "edit_file", "replace_file_content", "multi_replace_file_content"})
_SPEC_PATH_KEYS = ("Path", "path", "TargetFile", "target_file", "targetFile", "file_path", "filePath", "AbsolutePath", "absolute_path")
_CMD_KEYS = ("CommandLine", "command_line", "command", "cmd")
_RE_FILE_TOOLS = frozenset({
    "read_file", "view_file", "write_file", "write_to_file", "edit_file",
    "replace_file_content", "multi_replace_file_content",
})
_RE_ROLE_RE = re.compile(r"(?<![`\"'\\])\[AGYIS-ROLE:\s*(?:investigator|re[_-]?investigator)\s*\](?![`\"'])", re.IGNORECASE)
_RE_CMD_RE = re.compile(
    r"(?:^|[;&|]\s*)(?:(?:[A-Za-z_][A-Za-z0-9_]*=[^\s]+\s+)*)(?:(?:\./)?(?:agyis|psl)\s+re\b|python3?(?:\.\d+)?\s+-m\s+harness\.cli\s+re\b|objdump\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _PostInvocationConfig:
    enabled: bool = True
    max_force_continue_per_turn: int = HARD_MAX_FORCE_CONTINUE
    block_dirtyroom_leak_in_specs: bool = True
    safety_one_strike_recovery: bool = True
    max_send_message_bytes: int = DEFAULT_SEND_MESSAGE_BYTES
    re_materialize_cadence: bool = True
    materialize_every_steps: int = DEFAULT_RE_MATERIALIZE_STEPS
    materialize_ctx_pct: int = DEFAULT_RE_MATERIALIZE_CTX_PCT


def _empty_result() -> Dict[str, Any]:
    return {"injectSteps": [], "terminationBehavior": ""}


def _parse_int(val: Any, default: int = 0) -> int:
    if isinstance(val, bool):
        return default
    if isinstance(val, (int, float)):
        return int(val)
    if isinstance(val, str) and val.strip().lstrip("-").isdigit():
        return int(val.strip())
    return default


def _as_bool(val: Any, default: bool = True) -> bool:
    return val if isinstance(val, bool) else default


def _resolve_workspace(payload: Dict[str, Any], explicit_ws: Optional[Path]) -> Optional[Path]:
    if explicit_ws is not None:
        return Path(explicit_ws)
    for key in ("workspacePaths", "workspacePath", "workspace", "activeWorkspaces", "cwd"):
        raw = payload.get(key)
        cand = raw if isinstance(raw, str) else (
            raw[0] if isinstance(raw, (list, tuple)) and raw and isinstance(raw[0], str) else (
                raw[0].get("path") if isinstance(raw, (list, tuple)) and raw and isinstance(raw[0], dict) else None
            )
        )
        if isinstance(cand, str) and cand.strip():
            return Path(os.path.expanduser(cand.strip()))
    return None


def _load_toml_policy_fallback(ws: Optional[Path]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Reads [post_invocation]/[re] via stdlib tomllib when policy.loader is absent."""
    candidates: List[Path] = []
    if env_path := os.environ.get("AGYIS_POLICY_PATH", "").strip():
        candidates.append(Path(os.path.expanduser(env_path)))
    if ws is not None:
        candidates.append(ws / ".agyis" / "policy.toml")
    for path in candidates:
        try:
            if path.is_file():
                data = tomllib.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    pi = data.get("post_invocation") if isinstance(data.get("post_invocation"), dict) else {}
                    re_cfg = data.get("re") if isinstance(data.get("re"), dict) else {}
                    return pi, re_cfg
        except (OSError, tomllib.TOMLDecodeError, ValueError):
            emit_stderr_diagnostic(f"[AGYIS POST-INVOCATION] Invalid policy file ignored: {path}")
            return {}, {}
    return {}, {}


def _load_config(ws: Optional[Path]) -> _PostInvocationConfig:
    """Resolves effective config: env override > policy.loader (if present) > tomllib > Q8 defaults."""
    env_val = (os.environ.get("AGYIS_POST_INVOCATION_ENABLED") or "").strip().lower()
    if env_val in _DISABLE_VALUES:
        return _PostInvocationConfig(enabled=False)
    env_override: Optional[bool] = True if env_val in _ENABLE_VALUES else None
    try:
        from harness.policy.loader import load_policy_safe  # type: ignore[import-not-found]
        policy = load_policy_safe(ws)
        pi_obj, re_obj = policy.post_invocation, policy.re
        pi_raw = vars(pi_obj) if hasattr(pi_obj, "__dict__") else {k: getattr(pi_obj, k) for k in ("enabled", "max_force_continue_per_turn", "block_dirtyroom_leak_in_specs", "safety_one_strike_recovery", "max_send_message_bytes", "re_materialize_cadence") if hasattr(pi_obj, k)}
        re_raw = vars(re_obj) if hasattr(re_obj, "__dict__") else {k: getattr(re_obj, k) for k in ("materialize_every_steps", "materialize_ctx_pct") if hasattr(re_obj, k)}
    except ImportError:
        pi_raw, re_raw = _load_toml_policy_fallback(ws)
    except Exception as exc:
        emit_stderr_diagnostic(f"[AGYIS POST-INVOCATION] Policy loader fallback: {exc}")
        pi_raw, re_raw = _load_toml_policy_fallback(ws)

    max_fc = _parse_int(pi_raw.get("max_force_continue_per_turn"), HARD_MAX_FORCE_CONTINUE)
    return _PostInvocationConfig(
        enabled=True if env_override is True else _as_bool(pi_raw.get("enabled"), True),
        max_force_continue_per_turn=min(HARD_MAX_FORCE_CONTINUE, max(0, max_fc)),
        block_dirtyroom_leak_in_specs=_as_bool(pi_raw.get("block_dirtyroom_leak_in_specs"), True),
        safety_one_strike_recovery=_as_bool(pi_raw.get("safety_one_strike_recovery"), True),
        max_send_message_bytes=max(512, _parse_int(pi_raw.get("max_send_message_bytes"), DEFAULT_SEND_MESSAGE_BYTES)),
        re_materialize_cadence=_as_bool(pi_raw.get("re_materialize_cadence"), True),
        materialize_every_steps=max(1, _parse_int(re_raw.get("materialize_every_steps"), DEFAULT_RE_MATERIALIZE_STEPS)),
        materialize_ctx_pct=min(95, max(10, _parse_int(re_raw.get("materialize_ctx_pct"), DEFAULT_RE_MATERIALIZE_CTX_PCT))),
    )


def _state_file_path(conv_id: str, state_dir: Optional[Path] = None) -> Path:
    base = Path(state_dir) if state_dir is not None else get_state_dir()
    return base / f".post_invocation_{sanitize_conv_id(conv_id or 'default')}.json"


def _load_state(path: Path, conv_id: str, turn_key: str) -> Tuple[Dict[str, Any], bool]:
    """Loads per-conversation state, resetting per-turn counters on turn transition."""
    prev: Dict[str, Any] = {}
    try:
        if path.is_file() and 0 < path.stat().st_size <= 65_536:
            parsed = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(parsed, dict):
                prev = parsed
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        prev = {}

    same_turn = prev.get("turn_key") == turn_key
    prev_fired = prev.get("fired_triggers") if same_turn and isinstance(prev.get("fired_triggers"), list) else []
    state: Dict[str, Any] = {
        "conversation_id": conv_id, "turn_key": turn_key,
        "force_continue_count": max(0, _parse_int(prev.get("force_continue_count"), 0)) if same_turn else 0,
        "fired_triggers": [str(x) for x in prev_fired if isinstance(x, str)],
        "last_safety_step_idx": prev.get("last_safety_step_idx"),
        "last_re_materialize_step": prev.get("last_re_materialize_step"),
        "re_active": bool(prev.get("re_active", False)),
        "last_payload_guard_sig": prev.get("last_payload_guard_sig"),
        "last_payload_guard_step_idx": prev.get("last_payload_guard_step_idx"),
        "last_cleanroom_leak_sig": prev.get("last_cleanroom_leak_sig"),
        "last_cleanroom_leak_turn": prev.get("last_cleanroom_leak_turn"),
        "updated_at": float(prev.get("updated_at") or 0.0),
    }
    return state, bool(prev and not same_turn)


def _read_transcript_tail_steps(transcript_path: Optional[Path], tail_bytes: int = MAX_TRANSCRIPT_TAIL_BYTES) -> List[Dict[str, Any]]:
    """O(1) bounded JSONL tail reader returning parsed step dicts."""
    if transcript_path is None:
        return []
    try:
        p = Path(transcript_path)
        if not p.is_file():
            return []
        with open(p, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            if (size := fh.tell()) <= 0:
                return []
            offset = max(0, size - max(1024, int(tail_bytes)))
            fh.seek(offset, os.SEEK_SET)
            chunk = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return []

    lines = chunk.splitlines()
    if offset > 0 and len(lines) > 1:
        lines = lines[1:]
    steps: List[Dict[str, Any]] = []
    for raw in lines:
        s = raw.strip("\x00 \t\r\n")
        if s.startswith("{"):
            try:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    steps.append(obj)
            except (json.JSONDecodeError, ValueError):
                continue
    return steps


def _list_git_modified_spec_files(ws: Path) -> List[str]:
    """Lists git-modified/untracked files under docs/specs/** excluding CLEANROOM_POLICY.md."""
    if not (ws / "docs" / "specs").is_dir():
        return []
    try:
        proc = subprocess.run(
            ["git", "-C", str(ws), "status", "--porcelain=v1", "-z", "-uall", "--", "docs/specs"],
            capture_output=True, text=True, timeout=2.0, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0 or not proc.stdout:
        return []

    entries = proc.stdout.split("\0")
    rel_paths: List[str] = []
    idx = 0
    while idx < len(entries) and len(rel_paths) < MAX_SPEC_FILES_SCANNED:
        entry = entries[idx]
        idx += 1
        if len(entry) < 4:
            continue
        status, rel = entry[:2], entry[3:].replace("\\", "/")
        if "R" in status or "C" in status:
            idx += 1
        if "D" in status or not rel.startswith("docs/specs/") or Path(rel).name == "CLEANROOM_POLICY.md":
            continue
        rel_paths.append(rel)
    return rel_paths


def _parse_tool_args(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return {}
    return raw if isinstance(raw, dict) else {}


def _iter_step_tool_calls(step: Dict[str, Any]) -> List[Tuple[str, Dict[str, Any], Dict[str, Any]]]:
    """Yields `(normalized_name, args_dict, raw_tc)` from tool_calls/toolCalls/toolCall and flat step types."""
    out: List[Tuple[str, Dict[str, Any], Dict[str, Any]]] = []
    raw_tcs = step.get("tool_calls") or step.get("toolCalls")
    if isinstance(raw_tcs, list):
        for tc in raw_tcs:
            if isinstance(tc, dict):
                name = str(tc.get("name") or "").strip().strip("\"'").lower()
                args = _parse_tool_args(tc.get("args") or tc.get("arguments") or tc.get("Arguments") or tc.get("input"))
                out.append((name, args, tc))
    single_tc = step.get("toolCall")
    if isinstance(single_tc, dict):
        name = str(single_tc.get("name") or "").strip().strip("\"'").lower()
        args = _parse_tool_args(single_tc.get("args") or single_tc.get("arguments") or single_tc.get("Arguments") or single_tc.get("input"))
        out.append((name, args, single_tc))
    stype = str(step.get("type") or step.get("stepType") or "").strip().strip("\"'").upper()
    if stype.startswith("CORTEX_STEP_TYPE_"):
        stype = stype[len("CORTEX_STEP_TYPE_"):]
    if stype:
        flat_args = _parse_tool_args(step.get("args") or step.get("arguments") or step.get("Arguments") or step)
        out.append((stype.lower(), flat_args, step))
    return out


def _session_touched_docs_specs(tail_steps: List[Dict[str, Any]]) -> bool:
    """Returns True when the transcript tail shows this session wrote/mutated docs/specs/."""
    for step in tail_steps:
        for raw_name, args, _ in _iter_step_tool_calls(step):
            name = raw_name.removeprefix("default_api:").strip().strip("\"'")
            if name in _SPEC_WRITE_TOOLS:
                for key in _SPEC_PATH_KEYS:
                    val = args.get(key)
                    if isinstance(val, str):
                        norm = val.strip().strip("\"'").replace("\\", "/")
                        if "docs/specs/" in norm or norm.endswith("docs/specs"):
                            return True
            elif name == "run_command":
                for key in _CMD_KEYS:
                    val = args.get(key)
                    if isinstance(val, str) and "docs/specs" in val.strip().strip("\"'").replace("\\", "/"):
                        return True
    return False


def _is_dirtyroom_file_path(raw: str) -> bool:
    """Returns True only when a file-access path actually points inside a `.dirtyroom/` directory."""
    norm = raw.strip().strip("\"'").replace("\\", "/")
    return norm == ".dirtyroom" or norm.startswith(".dirtyroom/") or "/.dirtyroom/" in norm or norm.endswith("/.dirtyroom")


def _has_open_rea_handle(conv_id: str, state_dir: Optional[Path]) -> bool:
    """Returns True when this conversation has a live open REA binary handle on disk."""
    if not conv_id or conv_id == "default":
        return False
    try:
        from harness.hooks.rea_autopilot import load_rea_session_state

        sess = load_rea_session_state(conv_id=conv_id, state_dir=state_dir)
        raw_open = sess.get("last_open_binary") if isinstance(sess, dict) else None
        return isinstance(raw_open, str) and bool(raw_open.strip()) and Path(raw_open.strip()).is_file()
    except Exception:
        return False


def _has_active_re_signal(
    tail_steps: List[Dict[str, Any]],
    payload: Dict[str, Any],
    *,
    conv_id: str = "",
    state_dir: Optional[Path] = None,
) -> bool:
    """Returns True when live session evidence indicates active RE work (never latching on prose/grep `.dirtyroom` mentions)."""
    if (os.environ.get("AGYIS_RE_ACTIVE") or "").strip().lower() in _ENABLE_VALUES:
        return True
    if str(payload.get("role") or "").strip().strip("\"'").lower() in ("investigator", "re_investigator", "reverse_engineer"):
        return True
    if _has_open_rea_handle(conv_id, state_dir):
        return True
    for k in ("prompt", "userPrompt", "user_prompt", "lastUserInput", "last_user_input", "task", "message", "content"):
        v = payload.get(k)
        if isinstance(v, str) and _RE_ROLE_RE.search(v):
            return True
    for step in tail_steps:
        stype = str(step.get("type") or step.get("stepType") or "").strip().upper()
        if stype in ("USER_INPUT", "SYSTEM_MESSAGE", "") or stype.endswith("USER_INPUT"):
            for k in ("content", "message", "text", "prompt", "user_input"):
                v = step.get(k)
                if isinstance(v, str) and _RE_ROLE_RE.search(v):
                    return True
        for raw_name, args, tc in _iter_step_tool_calls(step):
            name = raw_name.removeprefix("default_api:").strip().strip("\"'")
            if name.startswith(("mcp_rea_", "rea:")) or name == "rea":
                return True
            server = next(
                (
                    cand
                    for raw_srv in (args.get("ServerName"), args.get("server_name"), args.get("serverName"), tc.get("ServerName"), tc.get("server"))
                    if (cand := str(raw_srv or "").strip().strip("\"'").lower())
                ),
                "",
            )
            if server == "rea":
                return True
            if name in ("run_command", "execute_command", "bash"):
                for key in _CMD_KEYS:
                    val = args.get(key)
                    if isinstance(val, str) and _RE_CMD_RE.search(val.strip().strip("\"'")):
                        return True
            if name in _RE_FILE_TOOLS:
                for key in _SPEC_PATH_KEYS:
                    val = args.get(key)
                    if isinstance(val, str) and _is_dirtyroom_file_path(val):
                        return True
    return False


def _check_t1_dirtyroom_leak(
    ws: Optional[Path],
    cfg: _PostInvocationConfig,
    *,
    tail_steps: Optional[List[Dict[str, Any]]] = None,
    state: Optional[Dict[str, Any]] = None,
    dedup_across_turns: bool = True,
) -> Optional[Dict[str, Any]]:
    """T1: Detects .dirtyroom/ / dirtyroom.db / dirtyroom.env references in modified docs/specs/**."""
    if not cfg.block_dirtyroom_leak_in_specs or ws is None:
        return None
    if tail_steps and not _session_touched_docs_specs(tail_steps):
        return None
    hits: List[str] = []
    file_sigs: List[str] = []
    for rel in _list_git_modified_spec_files(ws):
        fpath = ws / rel
        try:
            if not fpath.is_file():
                continue
            st = fpath.stat()
            if st.st_size > MAX_SPEC_FILE_BYTES:
                continue
            text = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        file_had_hit = False
        for lineno, line in enumerate(text.splitlines(), start=1):
            if _ALLOW_MARKER not in line and _DIRTYROOM_LEAK_RE.search(line):
                hits.append(f"{rel}:{lineno}")
                file_had_hit = True
                if len(hits) >= MAX_SPEC_HITS_DISPLAY:
                    break
        if file_had_hit:
            file_sigs.append(f"{rel}:{st.st_mtime_ns}:{st.st_size}")
        if len(hits) >= MAX_SPEC_HITS_DISPLAY:
            break
    if not hits:
        return None
    if state is not None:
        leak_sig = hashlib.sha256("|".join([*file_sigs, *hits]).encode("utf-8")).hexdigest()[:16]
        cur_turn = str(state.get("turn_key") or "")
        prev_sig = state.get("last_cleanroom_leak_sig")
        prev_turn = state.get("last_cleanroom_leak_turn")
        if dedup_across_turns and prev_sig == leak_sig and prev_turn not in (None, cur_turn):
            return None
        state["last_cleanroom_leak_sig"] = leak_sig
        state["last_cleanroom_leak_turn"] = cur_turn
    return build_system_message_step(
        f"[AGYIS:CLEANROOM leak={','.join(hits)} action=remove_dirtyroom_refs]\n"
        "hint=remove_.dirtyroom_dirtyroom.db_dirtyroom.env_or_annotate_allow-dirtyroom-ref"
    )


def _check_t2_safety_one_strike(
    transcript_path: Optional[Path], state: Dict[str, Any], cfg: _PostInvocationConfig,
) -> Optional[Dict[str, Any]]:
    """T2: 1-strike safety classifier recovery before retries 2 & 3 exhaust budget."""
    if not cfg.safety_one_strike_recovery or transcript_path is None:
        return None
    info = inspect_safety_retry_tail(transcript_path)
    streak = int(info.get("safety_retry_streak") or 0)
    rem = info.get("safety_retries_remaining")
    last_idx = info.get("last_error_step_index")
    if streak != 1 or (rem is not None and rem <= 0) or last_idx == state.get("last_safety_step_idx"):
        return None
    state["last_safety_step_idx"] = last_idx
    rem_val = str(rem) if rem is not None else "unknown"
    return build_system_message_step(
        f"[AGYIS:SAFETY_RECOVERY streak=1 retries_remaining={rem_val}]\n"
        "action=use_neutral_engineering_terms prefer=structured_summaries"
    )


def _extract_send_message_info(tc: Dict[str, Any]) -> Tuple[int, str, str]:
    if str(tc.get("name") or "").strip().lower() not in _SEND_MSG_NAMES:
        return 0, "", ""
    args = _parse_tool_args(tc.get("args") or tc.get("arguments") or tc.get("input"))
    if not args:
        return 0, "", ""
    tc_id = str(tc.get("id") or tc.get("toolCallId") or tc.get("call_id") or "").strip()
    for key in _SEND_MSG_ARG_KEYS:
        if isinstance(val := args.get(key), str):
            encoded = val.encode("utf-8")
            return len(encoded), tc_id, hashlib.sha256(encoded).hexdigest()[:12]
    return 0, "", ""


def _check_t3_oversized_send_message(
    tail_steps: List[Dict[str, Any]], state: Dict[str, Any], cfg: _PostInvocationConfig,
) -> Optional[Dict[str, Any]]:
    """T3: Non-blocking guard when a send_message call in the current turn exceeds max_send_message_bytes."""
    if not tail_steps or "oversized_send_message" in state["fired_triggers"]:
        return None
    start_idx = 0
    for idx in range(len(tail_steps) - 1, -1, -1):
        if str(tail_steps[idx].get("type") or tail_steps[idx].get("stepType") or "").upper().endswith("USER_INPUT"):
            start_idx = idx + 1
            break

    oversized: List[Tuple[Optional[int], int, str, str]] = []
    for step in tail_steps[start_idx:]:
        raw_sidx = step.get("step_index") if "step_index" in step else step.get("stepIndex")
        step_idx = raw_sidx if isinstance(raw_sidx, int) and not isinstance(raw_sidx, bool) else None
        for tc in step.get("tool_calls") or step.get("toolCalls") or ():
            if isinstance(tc, dict):
                nbytes, tc_id, digest = _extract_send_message_info(tc)
                if nbytes > cfg.max_send_message_bytes:
                    oversized.append((step_idx, nbytes, tc_id, digest))
        if str(step.get("type") or step.get("stepType") or "").upper().endswith("SEND_MESSAGE"):
            nbytes, tc_id, digest = _extract_send_message_info(
                {"name": "send_message", "id": step.get("id"), "args": step.get("args") or step.get("arguments") or step}
            )
            if nbytes > cfg.max_send_message_bytes:
                oversized.append((step_idx, nbytes, tc_id, digest))

    if not oversized:
        return None

    prev_step_idx = state.get("last_payload_guard_step_idx")
    prev_sig = state.get("last_payload_guard_sig")
    last_step_idx, last_bytes, last_tc_id, last_digest = oversized[-1]

    if last_step_idx is not None:
        sig = f"s{last_step_idx}:{last_bytes}:{last_digest}"
        if (isinstance(prev_step_idx, int) and not isinstance(prev_step_idx, bool) and last_step_idx <= prev_step_idx) or sig == prev_sig:
            return None
        new_entries = [
            e for e in oversized
            if e[0] is None or not isinstance(prev_step_idx, int) or isinstance(prev_step_idx, bool) or e[0] > prev_step_idx
        ]
        report_bytes = max((e[1] for e in new_entries), default=last_bytes)
        state["last_payload_guard_step_idx"] = last_step_idx
        state["last_payload_guard_sig"] = sig
    else:
        anchor = (
            hashlib.sha256(json.dumps(tail_steps[start_idx - 1], sort_keys=True, default=str).encode("utf-8")).hexdigest()[:8]
            if start_idx > 0
            else "0"
        )
        sig = f"a{anchor}:n{len(oversized)}:{last_tc_id}:{last_bytes}:{last_digest}"
        if sig == prev_sig:
            return None
        report_bytes = last_bytes if prev_sig else max(e[1] for e in oversized)
        state["last_payload_guard_sig"] = sig

    state["fired_triggers"].append("oversized_send_message")
    return build_system_message_step(
        f"[AGYIS:PAYLOAD_GUARD bytes={report_bytes} limit={cfg.max_send_message_bytes}]\n"
        "action=write_to_artifactDir/scratch/*.md_and_send_summary_plus_path"
    )


def _session_has_re_writes(tail_steps: List[Dict[str, Any]]) -> bool:
    """Returns True when the transcript tail shows file writes targeting indexed RE artifacts."""
    for step in tail_steps:
        for raw_name, args, _ in _iter_step_tool_calls(step):
            name = raw_name.removeprefix("default_api:").strip().strip("\"'")
            if name in _SPEC_WRITE_TOOLS:
                for key in _SPEC_PATH_KEYS:
                    val = args.get(key)
                    if isinstance(val, str):
                        norm = val.strip().strip("\"'").replace("\\", "/")
                        if ".dirtyroom" in norm or "docs/specs/" in norm:
                            return True
    return False


def _check_t4_re_materialize(
    payload: Dict[str, Any], ws: Optional[Path], conv_id: str,
    state: Dict[str, Any], cfg: _PostInvocationConfig, db_dir: Optional[Path],
    *, tail_steps: Optional[List[Dict[str, Any]]] = None,
    state_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """T4: 50-step / 60%-context RE materialization nudge (strictly gated on active indexed `.dirtyroom/` + live RE session)."""
    if not cfg.re_materialize_cadence or "re_materialize_cadence" in state["fired_triggers"] or not _has_indexed_re_workspace(ws):
        return None
    re_active = bool(state.get("re_active"))
    if not re_active and _has_active_re_signal(tail_steps or [], payload, conv_id=conv_id, state_dir=state_dir):
        state["re_active"] = True
        re_active = True
    if not re_active:
        return None
    step_count = max(
        _parse_int(payload.get("initialNumSteps"), _parse_int(payload.get("initial_num_steps"), 0)),
        _parse_int(payload.get("stepCount"), _parse_int(payload.get("step_count"), 0)),
    )
    tokens = _parse_int(payload.get("totalTokens") or payload.get("contextTokens") or payload.get("tokens") or payload.get("inputTokens"), 0)
    max_ctx = _parse_int(payload.get("maxContextTokens") or payload.get("contextWindow"), 0)
    if max_ctx <= 0:
        max_ctx = infer_model_context_window(str(payload.get("modelName") or payload.get("model_name") or "") or None)

    if (step_count == 0 or tokens == 0) and conv_id != "default":
        metrics = read_db_trajectory_state(conv_id, db_dir=db_dir, timeout=0.3)
        if metrics is not None:
            step_count = max(step_count, int(metrics.total_steps or 0))
            if tokens == 0:
                tokens = int(metrics.tokens or 0)
            if metrics.has_explicit_max_context and metrics.max_context_tokens > 0 and not payload.get("maxContextTokens"):
                max_ctx = int(metrics.max_context_tokens)

    ctx_pct = (tokens * 100.0 / max_ctx) if max_ctx > 0 and tokens > 0 else 0.0
    if ctx_pct < MIN_RE_MATERIALIZE_CTX_GATE_PCT and not _session_has_re_writes(tail_steps or []):
        return None
    prev_mat_raw = state.get("last_re_materialize_step")
    never_fired = prev_mat_raw is None
    step_delta = step_count - (0 if never_fired else max(0, _parse_int(prev_mat_raw, 0)))
    if not (step_delta >= cfg.materialize_every_steps or (ctx_pct >= cfg.materialize_ctx_pct and (never_fired or step_delta >= MIN_RE_CTX_STEP_DELTA))):
        return None

    state["last_re_materialize_step"] = step_count
    state["fired_triggers"].append("re_materialize_cadence")
    return build_system_message_step(
        f"[AGYIS:RE_MATERIALIZE step={step_count} delta=+{step_delta} ctx={ctx_pct:.0f}%]\n"
        "action=persist_verified_re_findings_to_scratch_or_docs/specs"
    )


def evaluate_post_invocation(
    payload_str: Union[str, bytes, bytearray, Dict[str, Any]] = "",
    *, workspace_dir: Optional[Path] = None, state_dir: Optional[Path] = None, db_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Evaluates PostInvocation bounded triggers with a strict 2-attempt per-turn anti-deadlock valve."""
    try:
        payload = parse_hook_payload(payload_str)
        ws = _resolve_workspace(payload, workspace_dir)
        cfg = _load_config(ws)
        if not cfg.enabled:
            return _empty_result()

        conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "default").strip() or "default"
        initial_steps = _parse_int(payload.get("initialNumSteps"), _parse_int(payload.get("initial_num_steps"), 0))
        explicit_turn_id = str(payload.get("turnId") or payload.get("turn_id") or "").strip()
        turn_key = explicit_turn_id or f"init_{initial_steps}"

        s_path = _state_file_path(conv_id, state_dir=state_dir)
        state, turn_reset = _load_state(s_path, conv_id, turn_key)
        prev_re_active = bool(state.get("re_active"))
        raw_tpath = payload.get("transcriptPath") or payload.get("transcript_path")
        t_path = Path(os.path.expanduser(str(raw_tpath).strip())) if isinstance(raw_tpath, str) and raw_tpath.strip() else None
        tail_steps = _read_transcript_tail_steps(t_path)

        inject_steps: List[Dict[str, Any]] = []
        wants_force = False
        dedup_t1_across_turns = bool(tail_steps) or not explicit_turn_id
        t1_step = _check_t1_dirtyroom_leak(ws, cfg, tail_steps=tail_steps, state=state, dedup_across_turns=dedup_t1_across_turns)
        for tag, step in (("dirtyroom_leak", t1_step), ("safety_one_strike", _check_t2_safety_one_strike(t_path, state, cfg))):
            if step is not None:
                inject_steps.append(step)
                wants_force = True
                if tag not in state["fired_triggers"]:
                    state["fired_triggers"].append(tag)
        t3_step = _check_t3_oversized_send_message(tail_steps, state, cfg)
        t4_step = _check_t4_re_materialize(
            payload, ws, conv_id, state, cfg, db_dir, tail_steps=tail_steps, state_dir=state_dir,
        )
        for step in (t3_step, t4_step):
            if step is not None:
                inject_steps.append(step)

        termination = ""
        cap = min(HARD_MAX_FORCE_CONTINUE, max(0, cfg.max_force_continue_per_turn))
        if wants_force:
            count = int(state["force_continue_count"])
            if count >= cap:
                emit_stderr_diagnostic(f"[AGYIS POST-INVOCATION] Anti-deadlock valve tripped ({count}/{cap} attempts); allowing normal termination.")
            else:
                state["force_continue_count"] = count + 1
                termination = "force_continue"

        re_latched = bool(state.get("re_active")) and not prev_re_active
        if inject_steps or turn_reset or wants_force or re_latched:
            state["updated_at"] = time.time()
            try:
                atomic_write_json(s_path, state)
            except OSError:
                pass
        return {"injectSteps": inject_steps, "terminationBehavior": termination}
    except Exception as exc:
        emit_stderr_diagnostic(f"[AGYIS POST-INVOCATION] Unexpected evaluation error: {exc}")
        return _empty_result()


def main(argv: Optional[List[str]] = None) -> int:
    """Fail-open CLI entrypoint for PostInvocation lifecycle hook."""
    del argv
    try:
        res = evaluate_post_invocation(read_hook_stdin(MAX_HOOK_PAYLOAD_BYTES, label="AGYIS POST-INVOCATION HOOK"))
    except Exception as exc:
        emit_stderr_diagnostic(f"[AGYIS POST-INVOCATION HOOK] Error: {exc}")
        traceback.print_exc(file=sys.stderr)
        res = _empty_result()
    try:
        sys.stdout.write(json.dumps(res) + "\n")
        sys.stdout.flush()
    except OSError as exc:
        emit_stderr_diagnostic(f"[AGYIS POST-INVOCATION HOOK] Failed writing stdout: {exc}")
    return 0


__all__ = ["HARD_MAX_FORCE_CONTINUE", "MAX_TRANSCRIPT_TAIL_BYTES", "evaluate_post_invocation", "main"]

if __name__ == "__main__":
    sys.exit(main())
