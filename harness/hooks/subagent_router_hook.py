#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Harness: PreToolUse Reasoning-Sandwich Subagent Router & Message Coalescing Guard (v2.2 D4).

- On `invoke_subagent` and `swarm` (`action="add"`): reads `policy.subagents`
  (`auto_route_models`, `default_worker_model`, `verifier_model`). Never overrides explicit
  non-`inherit` model arguments or `browser` subagents. When model is omitted/empty/`inherit`,
  routes verifier/planning roles to `verifier_model` and worker/monitor/builder/research roles
  (or default) to `default_worker_model` (using `"Model"` for `invoke_subagent` and `"model"`
  for `swarm`).
- On `send_message`: enforces non-blocking coalescing advisories via `pending_advisories`
  when payload exceeds 4,096 bytes or >=3 rapid calls hit the same recipient within
  `policy.subagents.coalesce_burst_seconds`.

Zero LLM tokens, <15ms hot path, pure CPython >=3.12 stdlib, fail-open `{}` on error.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import sys
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple

from harness.hooks.wire_compat import (
    MAX_HOOK_PAYLOAD_BYTES,
    PRE_TOOL_WIRE_KEYS,
    emit_stderr_diagnostic,
    enqueue_pending_advisory,
    normalize_hook_payload,
    read_hook_stdin,
    strip_wire_keys,
)
from harness.policy.loader import load_policy_safe
from harness.policy.models import AgyisPolicy
from harness.utils.state import atomic_write_json, get_state_dir, sanitize_conv_id

MAX_SEND_MESSAGE_BYTES: int = 4096
BURST_CALL_THRESHOLD: int = 3
MAX_TRACKED_RECIPIENTS: int = 32
MAX_TIMESTAMPS_PER_RECIPIENT: int = 16

VERIFIER_ROLES: frozenset[str] = frozenset({
    "planner",
    "architect",
    "reviewer",
    "auditor",
    "verifier",
    "security",
})
WORKER_ROLES: frozenset[str] = frozenset({
    "builder",
    "research",
    "researcher",
    "custodian",
    "worker",
    "engineer",
    "tester",
    "executioner",
    "investigator",
    "monitor",
})
_WRAPPER_TOKENS: frozenset[str] = frozenset({
    "agyis",
    "psl",
    "self",
    "default",
    "agent",
    "subagent",
    "role",
})

_ROLE_MARKER_RE = re.compile(
    r"(?<![`\"'\\])\[(?:AGYIS|CROSSTALK)-ROLE:\s*([A-Za-z0-9_:\-]+)\](?![`\"'])",
    re.IGNORECASE,
)
_TOKEN_SPLIT_RE = re.compile(r"[-_:\s]+")
_THIRD_PARTY_MODEL_RE = re.compile(
    r"(?:^|[^a-z0-9])(claude|sonnet|opus|anthropic|gpt|o3|o4|openai|3p|third[_-]?party)(?:$|[^a-z0-9])",
    re.IGNORECASE,
)
_MAX_QUOTA_CACHE_BYTES: int = 65536
_HEALTHY_GEMINI_FLOOR_PCT: float = 20.0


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


def _extract_role_marker(prompt: Any) -> str:
    if not isinstance(prompt, str) or not prompt:
        return ""
    match = _ROLE_MARKER_RE.search(prompt)
    return match.group(1).strip() if match else ""


def _classify_role_token(raw_token: Any) -> Optional[str]:
    """Classifies a raw role or TypeName token into 'verifier', 'worker', or None."""
    if not isinstance(raw_token, str):
        return None
    cleaned = raw_token.strip().lower()
    if not cleaned:
        return None
    if cleaned in VERIFIER_ROLES:
        return "verifier"
    if cleaned in WORKER_ROLES:
        return "worker"
    parts = [p for p in _TOKEN_SPLIT_RE.split(cleaned) if p and p not in _WRAPPER_TOKENS]
    if not parts:
        return None
    if any(p in VERIFIER_ROLES for p in parts):
        return "verifier"
    if any(p in WORKER_ROLES for p in parts):
        return "worker"
    return None


def _first_str_arg(args: Mapping[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _is_third_party_model(model: str) -> bool:
    return bool(model and _THIRD_PARTY_MODEL_RE.search(model.strip().lower()))


def _read_cached_quota_headroom(state_dir: Optional[Path] = None) -> Tuple[Optional[float], Optional[float]]:
    """Fail-open read of existing fleet_quota_cache.json (zero subprocesses, symlink-safe)."""
    candidates: List[Path] = []
    env_nodes = (os.environ.get("AGYIS_FLEET_NODES_FILE") or "").strip()
    if env_nodes:
        candidates.append(Path(env_nodes).expanduser().parent / "fleet_quota_cache.json")
    base = Path(state_dir) if state_dir is not None else get_state_dir()
    candidates.append(base / "fleet_quota_cache.json")

    for path in candidates:
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or not (0 < st.st_size <= _MAX_QUOTA_CACHE_BYTES):
            continue
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "r", encoding="utf-8") as fh:
                raw = json.loads(fh.read(_MAX_QUOTA_CACHE_BYTES + 1))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(raw, dict) or not isinstance(raw.get("pools"), list):
            continue
        gem_vals: List[float] = []
        tp_vals: List[float] = []
        for item in raw["pools"]:
            if not isinstance(item, dict):
                continue
            pname = item.get("pool")
            rem = item.get("remaining_pct")
            if not isinstance(pname, str) or isinstance(rem, bool) or not isinstance(rem, (int, float)):
                continue
            low = pname.lower()
            if "gemini" in low:
                gem_vals.append(float(rem))
            elif _THIRD_PARTY_MODEL_RE.search(low):
                tp_vals.append(float(rem))
        if gem_vals or tp_vals:
            return (min(gem_vals) if gem_vals else None, min(tp_vals) if tp_vals else None)
    return None, None


def _is_bulk_swarm_add(args: Mapping[str, Any]) -> bool:
    raw_n = args.get("n")
    if isinstance(raw_n, int) and not isinstance(raw_n, bool) and raw_n > 1:
        return True
    raw_tasks = args.get("tasks")
    if isinstance(raw_tasks, list) and len(raw_tasks) > 0:
        return True
    return False


def _guard_explicit_third_party(
    explicit_model: str,
    args: Mapping[str, Any],
    policy: AgyisPolicy,
    *,
    conv_id: str,
    is_swarm: bool,
    state_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Advise Gemini-first on explicit 3P spawns; deny bulk swarm fan-outs when 3P < hard floor."""
    tp_floor = float(policy.fleet.third_party_hard_floor_pct)
    gem_rem, tp_rem = _read_cached_quota_headroom(state_dir=state_dir)
    if (
        is_swarm
        and _is_bulk_swarm_add(args)
        and tp_rem is not None
        and tp_rem < tp_floor
        and gem_rem is not None
        and gem_rem >= _HEALTHY_GEMINI_FLOOR_PCT
    ):
        reason = (
            f"Blocked bulk 3P swarm spawn (model={explicit_model!r}): cached 3P quota "
            f"{tp_rem:.1f}% < {tp_floor:.1f}% hard floor while Gemini is healthy ({gem_rem:.1f}%). "
            f"Use Gemini ({policy.subagents.default_worker_model} / {policy.subagents.verifier_model}) "
            "or spawn a single surgical 3P worker instead."
        )
        emit_stderr_diagnostic(f"[AGYIS QUOTA GUARD] {reason}")
        return strip_wire_keys({"decision": "deny", "reason": reason}, allowed_keys=PRE_TOOL_WIRE_KEYS)

    headroom = ""
    if gem_rem is not None or tp_rem is not None:
        g_s = f"{gem_rem:.1f}%" if gem_rem is not None else "n/a"
        t_s = f"{tp_rem:.1f}%" if tp_rem is not None else "n/a"
        headroom = f" gemini={g_s} 3p={t_s}"
    advisory = (
        f"[AGYIS:QUOTA-ADVISORY model={explicit_model}{headroom} "
        "ratio=12x-48x_gemini_vs_3p cache_write=0_vs_2.5-5$/M "
        "action=prefer_gemini_unless_explicit_operator_request_or_surgical_single_task]"
    )
    enqueue_pending_advisory(conv_id, advisory, state_dir=state_dir)
    emit_stderr_diagnostic(f"[AGYIS QUOTA ADVISORY] {advisory}")
    return {}


def _route_invoke_subagent(
    args: Mapping[str, Any],
    policy: AgyisPolicy,
    *,
    conv_id: str = "default",
    state_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Computes PreToolUse overwrite for `invoke_subagent` without overriding explicit models."""
    sub_cfg = policy.subagents
    explicit_model = _first_str_arg(args, ("Model", "model"))
    if explicit_model and explicit_model.lower() != "inherit":
        if _is_third_party_model(explicit_model):
            return _guard_explicit_third_party(
                explicit_model, args, policy, conv_id=conv_id, is_swarm=False, state_dir=state_dir
            )
        return {}

    if not sub_cfg.auto_route_models:
        return {}

    type_name = _first_str_arg(
        args,
        ("TypeName", "type_name", "typeName", "subagentType", "subagent_type", "agentName", "agent_name"),
    )
    if type_name.lower() == "browser":
        return {}

    role_arg = _first_str_arg(args, ("Role", "role"))
    prompt_text = _first_str_arg(args, ("Prompt", "prompt", "Task", "task", "Instructions", "instructions"))
    prompt_role = _extract_role_marker(prompt_text)

    tier: Optional[str] = None
    for signal in (role_arg, prompt_role, type_name):
        tier = _classify_role_token(signal)
        if tier is not None:
            break

    target_model = (
        sub_cfg.verifier_model if tier == "verifier" else sub_cfg.default_worker_model
    ).strip()
    if not target_model:
        return {}
    return strip_wire_keys({"overwrite": {"Model": target_model}}, allowed_keys=PRE_TOOL_WIRE_KEYS)


def _route_swarm_add(
    args: Mapping[str, Any],
    policy: AgyisPolicy,
    *,
    conv_id: str = "default",
    state_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Computes PreToolUse overwrite for `swarm{action:'add'}` without overriding explicit models."""
    sub_cfg = policy.subagents
    action = _first_str_arg(args, ("action", "Action")).lower()
    if action != "add":
        return {}

    explicit_model = _first_str_arg(args, ("model", "Model"))
    if explicit_model and explicit_model.lower() != "inherit":
        if _is_third_party_model(explicit_model):
            return _guard_explicit_third_party(
                explicit_model, args, policy, conv_id=conv_id, is_swarm=True, state_dir=state_dir
            )
        return {}

    if not sub_cfg.auto_route_models:
        return {}

    name = _first_str_arg(args, ("name", "Name"))
    brief_text = _first_str_arg(args, ("brief", "Brief", "Prompt", "prompt"))
    brief_role = _extract_role_marker(brief_text)

    tier: Optional[str] = None
    for signal in (brief_role, name):
        tier = _classify_role_token(signal)
        if tier is not None:
            break

    target_model = (
        sub_cfg.verifier_model if tier == "verifier" else sub_cfg.default_worker_model
    ).strip()
    if not target_model:
        return {}
    return strip_wire_keys({"overwrite": {"model": target_model}}, allowed_keys=PRE_TOOL_WIRE_KEYS)


def _burst_state_path(conv_id: str, state_dir: Optional[Path] = None) -> Path:
    base = Path(state_dir) if state_dir is not None else get_state_dir()
    return base / f"send_msg_burst_{sanitize_conv_id(conv_id or 'default')}.json"


def _load_burst_state(path: Path) -> Dict[str, List[float]]:
    if not path.is_file():
        return {}
    try:
        if path.stat().st_size > 65_536:
            return {}
        data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        raw_recips = data.get("recipients") if isinstance(data, dict) else None
        if not isinstance(raw_recips, dict):
            return {}
        clean: Dict[str, List[float]] = {}
        for recip, stamps in raw_recips.items():
            if not isinstance(recip, str) or not isinstance(stamps, list):
                continue
            vals = [float(t) for t in stamps if isinstance(t, (int, float)) and not isinstance(t, bool)]
            if vals:
                clean[recip] = vals[-MAX_TIMESTAMPS_PER_RECIPIENT:]
        return clean
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return {}


def _save_burst_state(path: Path, recipients: Dict[str, List[float]]) -> None:
    if len(recipients) > MAX_TRACKED_RECIPIENTS:
        ranked = sorted(
            recipients.items(),
            key=lambda kv: kv[1][-1] if kv[1] else 0.0,
            reverse=True,
        )[:MAX_TRACKED_RECIPIENTS]
        recipients = dict(ranked)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(path, {"recipients": recipients})
    except OSError:
        pass


def _handle_send_message(
    payload: Mapping[str, Any],
    args: Mapping[str, Any],
    policy: AgyisPolicy,
    *,
    state_dir: Optional[Path] = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Enqueues compact one-shot [AGYIS:COALESCE ...] advisory on >4KB or burst sends (never blocks)."""
    msg_val = ""
    for key in ("Message", "message", "text", "content"):
        raw = args.get(key)
        if isinstance(raw, str):
            msg_val = raw
            break
    msg_bytes = len(msg_val.encode("utf-8"))
    recipient = _first_str_arg(
        args,
        ("Recipient", "recipient", "target", "to", "conversationId", "conversation_id"),
    ) or "default"
    safe_recip = sanitize_conv_id(recipient, default="default")
    conv_id = str(payload.get("conversationId") or "default").strip() or "default"
    burst_window = max(0, int(policy.subagents.coalesce_burst_seconds))
    now_ts = time.time() if now is None else float(now)

    recent_count = 1
    if burst_window > 0:
        state_path = _burst_state_path(conv_id, state_dir=state_dir)
        recips = _load_burst_state(state_path)
        cutoff = now_ts - float(burst_window)
        pruned: Dict[str, List[float]] = {}
        for k, stamps in recips.items():
            kept = [t for t in stamps if t >= cutoff][-MAX_TIMESTAMPS_PER_RECIPIENT:]
            if kept:
                pruned[k] = kept
        cur_list = pruned.get(safe_recip, [])
        cur_list.append(now_ts)
        pruned[safe_recip] = cur_list[-MAX_TIMESTAMPS_PER_RECIPIENT:]
        recent_count = len(pruned[safe_recip])
        _save_burst_state(state_path, pruned)

    oversized = msg_bytes > MAX_SEND_MESSAGE_BYTES
    is_burst = burst_window > 0 and recent_count >= BURST_CALL_THRESHOLD
    if oversized or is_burst:
        if oversized and is_burst:
            advisory = (
                f"[AGYIS:COALESCE recipient={safe_recip} reason=oversized+burst "
                f"bytes={msg_bytes} count={recent_count}/{burst_window}s "
                "action=write_artifact_and_batch_one_shot_report]"
            )
        elif oversized:
            advisory = (
                f"[AGYIS:COALESCE recipient={safe_recip} reason=oversized "
                f"bytes={msg_bytes} limit={MAX_SEND_MESSAGE_BYTES} "
                "action=write_artifact_and_send_concise_summary]"
            )
        else:
            advisory = (
                f"[AGYIS:COALESCE recipient={safe_recip} reason=burst "
                f"count={recent_count} window={burst_window}s "
                "action=coalesce_into_one_shot_final_report]"
            )
        enqueue_pending_advisory(conv_id, advisory, state_dir=state_dir)
    return {}


def evaluate_subagent_router(
    payload: Mapping[str, Any],
    *,
    policy: Optional[AgyisPolicy] = None,
    state_dir: Optional[Path] = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Evaluates PreToolUse subagent model routing and send_message coalescing."""
    norm = normalize_hook_payload(payload, alias_tools=True)
    if not norm:
        return {}
    tool_name = str(norm.get("toolName") or "").strip()
    if tool_name not in ("invoke_subagent", "send_message", "swarm"):
        return {}

    tc = norm.get("toolCall") if isinstance(norm.get("toolCall"), Mapping) else {}
    args = tc.get("args") if isinstance(tc.get("args"), Mapping) else {}
    eff_policy = policy if policy is not None else load_policy_safe(
        workspace_root=_extract_workspace_root(norm)
    )

    conv_id = str(norm.get("conversationId") or "default").strip() or "default"
    if tool_name == "invoke_subagent":
        return _route_invoke_subagent(args, eff_policy, conv_id=conv_id, state_dir=state_dir)
    if tool_name == "swarm":
        return _route_swarm_add(args, eff_policy, conv_id=conv_id, state_dir=state_dir)
    return _handle_send_message(norm, args, eff_policy, state_dir=state_dir, now=now)


def main() -> None:
    """CLI entrypoint for PreToolUse subagent router hook (fail-open `{}`)."""
    try:
        raw_stdin = read_hook_stdin(MAX_HOOK_PAYLOAD_BYTES, label="AGYIS SUBAGENT ROUTER")
        if not raw_stdin.strip():
            sys.stdout.write("{}\n")
            sys.stdout.flush()
            return
        parsed = json.loads(raw_stdin)
        if not isinstance(parsed, dict):
            sys.stdout.write("{}\n")
            sys.stdout.flush()
            return
        result = evaluate_subagent_router(parsed)
        sys.stdout.write(json.dumps(result) + "\n")
        sys.stdout.flush()
    except Exception as exc:
        emit_stderr_diagnostic(f"[AGYIS SUBAGENT ROUTER] Fail-open error: {exc}")
        sys.stdout.write("{}\n")
        sys.stdout.flush()


__all__ = [
    "BURST_CALL_THRESHOLD",
    "MAX_SEND_MESSAGE_BYTES",
    "VERIFIER_ROLES",
    "WORKER_ROLES",
    "evaluate_subagent_router",
    "main",
]


if __name__ == "__main__":
    main()
