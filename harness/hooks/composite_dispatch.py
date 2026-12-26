#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Agyis Harness: In-Process Composite Lifecycle Hook Dispatcher.

Consolidates PreToolUse (5 -> 1 subprocess) and PostToolUse (2 -> 1 subprocess)
hook invocations into a single Python process while honoring each member hook's
exact tool-name regex matcher, fail-open per-hook exception isolation, and
deterministic protojson merge semantics.
"""

from __future__ import annotations

import importlib
import io
import json
import re
import sys
import traceback
from typing import Any, Dict, List, Optional, Tuple

from harness.hooks.wire_compat import (
    MAX_HOOK_PAYLOAD_BYTES,
    PRE_TOOL_WIRE_KEYS,
    extract_hook_event_name,
    is_remote_agent_4b_payload,
    normalize_hook_payload,
    read_hook_stdin,
    strip_wire_keys,
)

HookSpec = Tuple[str, str, re.Pattern[str]]

PRE_TOOL_HOOK_SPECS: Tuple[HookSpec, ...] = (
    (
        "command-safety",
        "harness.hooks.command_safety_hook",
        re.compile(r"run_command|manage_task|manage_subagents|swarm|run_workflow|call_mcp_tool|mcp_.*"),
    ),
    (
        "anti-drift",
        "harness.hooks.anti_drift_hook",
        re.compile(
            r"write_file|edit_file|create_file|insert_edit_into_file|write_to_file|"
            r"replace_file_content|multi_replace_file_content|run_command|"
            r"invoke_subagent|swarm|run_workflow|manage_subagents"
        ),
    ),
    (
        "subagent-router",
        "harness.hooks.subagent_router_hook",
        re.compile(r"invoke_subagent|send_message|swarm"),
    ),
    (
        "anti-loop",
        "harness.hooks.anti_loop_hook",
        re.compile(
            r"read_file|view_file|grep_search|list_dir|find_by_name|run_command|"
            r"manage_task|swarm|run_workflow|read_board|swarm_wait|write_file|edit_file|"
            r"create_file|insert_edit_into_file|write_to_file|replace_file_content|"
            r"multi_replace_file_content|call_mcp_tool|list_resources|read_resource|"
            r"update_focus|update_steps"
        ),
    ),
    (
        "verification-fence",
        "harness.hooks.completion_fence_hook",
        re.compile(
            r"write_file|edit_file|create_file|insert_edit_into_file|write_to_file|"
            r"replace_file_content|multi_replace_file_content|run_command|execute_command|bash"
        ),
    ),
    (
        "token-proximity",
        "harness.hooks.token_proximity_guard",
        re.compile(r".*"),
    ),
)

POST_TOOL_HOOK_SPECS: Tuple[HookSpec, ...] = (
    (
        "compactor",
        "harness.hooks.output_compactor_hook",
        re.compile(
            r"run_command|read_file|view_file|grep_search|find_by_name|list_dir|"
            r"read_board|search_web|call_mcp_tool|"
            r"mcp_cua-driver_.*|mcp_chrome-devtools_.*|mcp_google_workspace_.*|mcp_.*"
        ),
    ),
    (
        "edit-guard",
        "harness.hooks.edit_guard",
        re.compile(r"edit_file|write_file|replace_file_content|write_to_file"),
    ),
    (
        "post-verification-fence",
        "harness.hooks.completion_fence_hook",
        re.compile(
            r"write_file|edit_file|create_file|insert_edit_into_file|write_to_file|"
            r"replace_file_content|multi_replace_file_content|run_command|execute_command|"
            r"bash|call_mcp_tool|mcp_.*"
        ),
    ),
)

COMPOSITE_HOOK_MEMBERS: Dict[str, Tuple[str, ...]] = {
    "pre-tool-use": tuple(name for name, _, _ in PRE_TOOL_HOOK_SPECS),
    "post-tool-use": tuple(name for name, _, _ in POST_TOOL_HOOK_SPECS),
}

_DECISION_RANK: Dict[str, int] = {
    "allow": 0,
    "auto_approve": 1,
    "ask": 2,
    "force_ask": 3,
    "deny_unless_prior_grant": 4,
    "deny": 5,
}

_BLOCKING_DECISIONS: frozenset[str] = frozenset({
    "ask",
    "force_ask",
    "deny_unless_prior_grant",
    "deny",
})


def expand_hook_members(hook_name: str) -> Tuple[str, ...]:
    """Returns member hook names for a composite hook slug, or an empty tuple."""
    normalized = (hook_name or "").strip().lower().replace("_", "-")
    if normalized in ("pretooluse",):
        normalized = "pre-tool-use"
    elif normalized in ("posttooluse",):
        normalized = "post-tool-use"
    return COMPOSITE_HOOK_MEMBERS.get(normalized, ())


def _extract_tool_name(payload: Dict[str, Any]) -> str:
    for tc_key in ("toolCall", "tool_call"):
        tool_call = payload.get(tc_key)
        if isinstance(tool_call, dict):
            name = tool_call.get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()
    for key in ("tool_name", "toolName"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _parse_hook_payload(payload_str: str) -> Optional[Dict[str, Any]]:
    if not payload_str or not payload_str.strip():
        return None
    try:
        parsed = json.loads(payload_str)
    except (json.JSONDecodeError, ValueError, TypeError):
        return None
    if not isinstance(parsed, dict):
        return None
    if is_remote_agent_4b_payload(parsed):
        return normalize_hook_payload(parsed, alias_tools=True)
    if "toolCall" not in parsed and any(k in parsed for k in ("toolName", "toolInput", "toolResponse")):
        return normalize_hook_payload(parsed, alias_tools=False)
    return parsed


def _ensure_event_field(payload: Dict[str, Any], event_name: str) -> Dict[str, Any]:
    if any(k in payload for k in ("hookEventName", "hookEvent", "hook_event", "event")):
        return payload
    updated = dict(payload)
    updated["hookEvent"] = event_name
    return updated


def _apply_overwrite_to_payload(
    payload: Dict[str, Any],
    overwrite: Dict[str, Any],
    *,
    replace_args: bool = False,
) -> Dict[str, Any]:
    """Returns a shallow-copied payload with overwrite args merged or replaced in toolCall.args."""
    updated = dict(payload)
    tc = updated.get("toolCall")
    if isinstance(tc, dict):
        new_tc = dict(tc)
        if replace_args:
            new_args = dict(overwrite)
        else:
            orig_args = tc.get("args")
            new_args = dict(orig_args) if isinstance(orig_args, dict) else {}
            new_args.update(overwrite)
        new_tc["args"] = new_args
        updated["toolCall"] = new_tc
    if isinstance(updated.get("tool_args"), dict):
        if replace_args:
            updated["tool_args"] = dict(overwrite)
        else:
            new_ta = dict(updated["tool_args"])
            new_ta.update(overwrite)
            updated["tool_args"] = new_ta
    return updated


def _invoke_member_hook(hook_name: str, module_name: str, payload_json: str) -> Optional[Dict[str, Any]]:
    """Executes one member hook in-process with fail-open isolation and stdout capture."""
    old_stdin = sys.stdin
    old_stdout = sys.stdout
    stdout_buf = io.StringIO()
    try:
        sys.stdin = io.StringIO(payload_json)
        sys.stdout = stdout_buf
        mod = importlib.import_module(module_name)
        if not hasattr(mod, "main") or not callable(mod.main):
            raise AttributeError(f"Hook module '{module_name}' does not expose callable 'main()'.")
        try:
            mod.main()
        except SystemExit as se:
            if se.code not in (0, None):
                raise
    except (Exception, SystemExit):
        sys.stdout = old_stdout
        sys.stdin = old_stdin
        sys.stderr.write(f"[AGYIS COMPOSITE HOOK] Member '{hook_name}' failed (fail-open):\n")
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()
        return None
    finally:
        sys.stdout = old_stdout
        sys.stdin = old_stdin

    raw_out = stdout_buf.getvalue().strip()
    if not raw_out:
        return {}
    lines = [ln.strip() for ln in raw_out.splitlines() if ln.strip()]
    for candidate in reversed(lines):
        try:
            parsed = json.loads(candidate)
        except (json.JSONDecodeError, ValueError, TypeError):
            continue
        if isinstance(parsed, dict):
            return parsed
    sys.stderr.write(f"[AGYIS COMPOSITE HOOK] Member '{hook_name}' emitted non-JSON stdout (ignored).\n")
    return None


def _append_unique(items: List[str], seen: set[str], value: Any) -> None:
    if isinstance(value, str):
        text = value.strip()
        if text and text not in seen:
            seen.add(text)
            items.append(text)
    elif isinstance(value, list):
        for elem in value:
            _append_unique(items, seen, elem)


def _merge_pre_tool_result(
    res: Dict[str, Any],
    merged_overwrite: Dict[str, Any],
    allow_reasons: List[str],
    seen_allow_reasons: set[str],
    blocking_reasons: List[str],
    seen_blocking_reasons: set[str],
    perm_overrides: List[str],
    seen_perms: set[str],
    working_payload: Dict[str, Any],
    *,
    replace_args: bool = False,
) -> Tuple[Optional[str], Dict[str, Any], bool, Optional[str], Optional[str]]:
    """Merges one PreToolUse hook response; returns (decision, working_payload, omit_decision, allow_tool, deny_reason)."""
    raw_dec = res.get("decision")
    decision = str(raw_dec).strip().lower() if isinstance(raw_dec, str) and raw_dec.strip() else None
    if decision in _BLOCKING_DECISIONS:
        _append_unique(blocking_reasons, seen_blocking_reasons, res.get("reason"))
    else:
        _append_unique(allow_reasons, seen_allow_reasons, res.get("reason"))
    _append_unique(perm_overrides, seen_perms, res.get("permissionOverrides"))

    overwrite = res.get("overwrite")
    omit_decision = False
    if isinstance(overwrite, dict) and overwrite:
        merged_overwrite.update(overwrite)
        working_payload = _apply_overwrite_to_payload(working_payload, overwrite, replace_args=replace_args)
        if decision is None:
            omit_decision = True

    allow_tool = res.get("allowTool") if "allowTool" in res else None
    deny_reason = res.get("denyReason") if isinstance(res.get("denyReason"), str) else None
    return decision, working_payload, omit_decision, allow_tool, deny_reason


def run_pre_tool_use(payload_str: str) -> Dict[str, Any]:
    """Evaluates all matching PreToolUse hooks in one process with deny short-circuiting."""
    parsed = _parse_hook_payload(payload_str)
    if parsed is None:
        return {"decision": "allow"}

    tool_name = _extract_tool_name(parsed)
    working_payload = _ensure_event_field(parsed, "PreToolUse")

    best_decision = "allow"
    best_rank = 0
    saw_explicit_overwrite_decision = False
    omit_decision_for_passthrough = False
    merged_overwrite: Dict[str, Any] = {}
    allow_reasons: List[str] = []
    seen_allow_reasons: set[str] = set()
    blocking_reasons: List[str] = []
    seen_blocking_reasons: set[str] = set()
    perm_overrides: List[str] = []
    seen_perms: set[str] = set()
    allow_tool: Any = None
    deny_reason: Optional[str] = None

    for hook_name, module_name, pattern in PRE_TOOL_HOOK_SPECS:
        if not pattern.fullmatch(tool_name):
            continue
        res = _invoke_member_hook(hook_name, module_name, json.dumps(working_payload))
        if not isinstance(res, dict):
            continue
        has_overwrite = isinstance(res.get("overwrite"), dict) and bool(res.get("overwrite"))
        replace_args = (
            hook_name == "command-safety"
            and tool_name == "run_command"
            and has_overwrite
            and "CommandLine" in res["overwrite"]
        )
        dec, working_payload, omit_dec, h_allow_tool, h_deny_reason = _merge_pre_tool_result(
            res, merged_overwrite, allow_reasons, seen_allow_reasons,
            blocking_reasons, seen_blocking_reasons, perm_overrides, seen_perms,
            working_payload, replace_args=replace_args,
        )
        if h_allow_tool is not None:
            allow_tool = h_allow_tool
        if h_deny_reason:
            deny_reason = h_deny_reason
        if has_overwrite:
            if dec is not None:
                saw_explicit_overwrite_decision = True
                omit_decision_for_passthrough = False
            elif omit_dec and not saw_explicit_overwrite_decision:
                omit_decision_for_passthrough = True
        if dec == "deny":
            deny_resp: Dict[str, Any] = {"decision": "deny"}
            if blocking_reasons:
                deny_resp["reason"] = "; ".join(blocking_reasons)
            if deny_reason:
                deny_resp["denyReason"] = deny_reason
            return strip_wire_keys(deny_resp, allowed_keys=PRE_TOOL_WIRE_KEYS)
        if dec is not None and _DECISION_RANK.get(dec, 0) > best_rank:
            best_decision = dec
            best_rank = _DECISION_RANK[dec]

    out: Dict[str, Any] = {}
    if best_rank > 0 or not (merged_overwrite and omit_decision_for_passthrough):
        out["decision"] = best_decision
    if merged_overwrite:
        out["overwrite"] = merged_overwrite
    effective_reasons = blocking_reasons if best_decision in _BLOCKING_DECISIONS else allow_reasons
    if effective_reasons:
        out["reason"] = "; ".join(effective_reasons)
    if perm_overrides:
        out["permissionOverrides"] = perm_overrides
    if allow_tool is not None:
        out["allowTool"] = allow_tool
    if deny_reason:
        out["denyReason"] = deny_reason
    return strip_wire_keys(out, allowed_keys=PRE_TOOL_WIRE_KEYS)


def run_post_tool_use(payload_str: str) -> Dict[str, Any]:
    """Evaluates all matching PostToolUse hooks in one process preserving verbatim errors."""
    parsed = _parse_hook_payload(payload_str)
    if parsed is None:
        return {}

    tool_name = _extract_tool_name(parsed)
    event_payload_json = json.dumps(_ensure_event_field(parsed, "PostToolUse"))
    out: Dict[str, Any] = {}

    for hook_name, module_name, pattern in POST_TOOL_HOOK_SPECS:
        if not pattern.fullmatch(tool_name):
            continue
        res = _invoke_member_hook(hook_name, module_name, event_payload_json)
        if not isinstance(res, dict) or not res:
            continue
        if "overwriteResult" in res and res["overwriteResult"] is not None:
            out["overwriteResult"] = res["overwriteResult"]
    return out


def run_composite(hook_name: str, payload_str: str) -> Dict[str, Any]:
    """Dispatches a composite hook slug ('pre-tool-use' or 'post-tool-use')."""
    normalized = (hook_name or "").strip().lower().replace("_", "-")
    if normalized in ("post-tool-use", "posttooluse"):
        return run_post_tool_use(payload_str)
    return run_pre_tool_use(payload_str)


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint for direct invocation of the composite hook dispatcher."""
    args = argv if argv is not None else sys.argv[1:]
    raw_stdin = read_hook_stdin(MAX_HOOK_PAYLOAD_BYTES, label="AGYIS COMPOSITE HOOK")

    mode = args[0] if args else "pre-tool-use"
    if not args:
        parsed = _parse_hook_payload(raw_stdin)
        if parsed is not None:
            event = extract_hook_event_name(parsed)
            if "post" in event:
                mode = "post-tool-use"

    result = run_composite(mode, raw_stdin)
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()
    return 0


__all__ = [
    "COMPOSITE_HOOK_MEMBERS",
    "POST_TOOL_HOOK_SPECS",
    "PRE_TOOL_HOOK_SPECS",
    "expand_hook_members",
    "main",
    "run_composite",
    "run_post_tool_use",
    "run_pre_tool_use",
]


if __name__ == "__main__":
    sys.exit(main())
