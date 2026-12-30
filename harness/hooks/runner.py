#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
PSL Lifecycle Hooks: Standalone Fail-Safe Runner (ADR-016 / Issue #31)

Guarantees fail-open execution for Antigravity lifecycle hooks:
- Maps hook names directly to their target modules without dependency on harness.cli.
- Catches fatal exceptions (SyntaxError, ImportError, RuntimeError) to prevent
  circular hook deadlocks when harness code is being actively modified.
- Emits fallback {"decision": "allow"} and logs diagnostic trace to sys.stderr.
"""

from __future__ import annotations

from pathlib import Path
import sys

if __name__ == "__main__":
    _runner_root = str(Path(__file__).resolve().parents[2])
    if _runner_root not in sys.path:
        sys.path.insert(0, _runner_root)

if __name__ == "__main__" and sys.version_info < (3, 12):  # agyis: no-mutant py39 bootstrap guard unreachable on CPython >=3.12
    from harness.py_bootstrap import maybe_reexec_python312

    maybe_reexec_python312(module_name="harness.hooks.runner")  # agyis: no-mutant py39 bootstrap guard unreachable on CPython >=3.12

import importlib
import io
import json
import traceback
from typing import Dict, List, Optional

from harness.hooks.wire_compat import (
    MAX_HOOK_PAYLOAD_BYTES,
    extract_hook_event_name,
    read_hook_stdin,
)
from harness.utils.stdio import ensure_utf8_stdio

HOOK_MODULES: Dict[str, str] = {
    "pre-tool-use": "harness.hooks.composite_dispatch",
    "post-tool-use": "harness.hooks.composite_dispatch",
    "anti-drift": "harness.hooks.anti_drift_hook",
    "anti-loop": "harness.hooks.anti_loop_hook",
    "command-safety": "harness.hooks.command_safety_hook",
    "compactor": "harness.hooks.output_compactor_hook",
    "edit-guard": "harness.hooks.edit_guard",
    "subagent-router": "harness.hooks.subagent_router_hook",
    "verification-fence": "harness.hooks.completion_fence_hook",
    "token-proximity": "harness.hooks.token_proximity_guard",
    "pre-invocation": "harness.hooks.pre_invocation_hook",
    "post-invocation": "harness.hooks.post_invocation_hook",
}

ALIASES: Dict[str, str] = {
    "pre-tool-use": "pre-tool-use",
    "pre_tool_use": "pre-tool-use",
    "pretooluse": "pre-tool-use",
    "post-tool-use": "post-tool-use",
    "post_tool_use": "post-tool-use",
    "posttooluse": "post-tool-use",
    "drift": "anti-drift",
    "anti_drift": "anti-drift",
    "loop": "anti-loop",
    "anti_loop": "anti-loop",
    "safety": "command-safety",
    "command_safety": "command-safety",
    "output-compactor": "compactor",
    "output_compactor": "compactor",
    "edit-guard": "edit-guard",
    "edit_guard": "edit-guard",
    "subagent-router": "subagent-router",
    "subagent_router": "subagent-router",
    "subagent-router-hook": "subagent-router",
    "completion-fence": "verification-fence",
    "fence": "verification-fence",
    "stop-fence": "verification-fence",
    "stop": "verification-fence",
    "token-proximity": "token-proximity",
    "token_proximity": "token-proximity",
    "token-guard": "token-proximity",
    "token-proximity-guard": "token-proximity",
    "token_proximity_guard": "token-proximity",
    "token": "token-proximity",
    "post-verification-fence": "verification-fence",
    "pre-invocation": "pre-invocation",
    "pre_invocation": "pre-invocation",
    "preinvocation": "pre-invocation",
    "post-invocation": "post-invocation",
    "post_invocation": "post-invocation",
    "postinvocation": "post-invocation",
    "session-start": "pre-invocation",
    "session_start": "pre-invocation",
    "sessionstart": "pre-invocation",
    "compaction-advisory": "pre-invocation",
    "compaction_advisory": "pre-invocation",
    "compaction": "pre-invocation",
    "advisory": "pre-invocation",
}


def resolve_hook_module(hook_name: str) -> str:
    """Resolves hook name or alias to canonical module path."""
    normalized = (hook_name or "").strip().lower().replace("_", "-")
    target = ALIASES.get(normalized, normalized)
    if target in HOOK_MODULES:
        return HOOK_MODULES[target]
    raise ValueError(
        f"Unknown hook '{hook_name}'. Supported hooks: {', '.join(sorted(HOOK_MODULES.keys()))}"
    )


def is_post_invocation_context(hook_name: str, payload_str: Optional[str] = None) -> bool:
    """
    Determines whether the execution context represents a PostInvocation event
    where the protojson contract requires emitting {"injectSteps": [], "terminationBehavior": ""}.
    """
    normalized = (hook_name or "").strip().lower().replace("_", "-")
    canonical = ALIASES.get(normalized, normalized)
    if (
        canonical in ("post-invocation", "postinvocation")
        or "post-invocation" in normalized
        or "postinvocation" in normalized
    ):
        return True

    if payload_str:
        try:
            data = json.loads(payload_str)
            if isinstance(data, dict):
                event = extract_hook_event_name(data)
                if "post-invocation" in event or "post_invocation" in event or "postinvocation" in event:
                    return True
        except (json.JSONDecodeError, ValueError, TypeError):
            pass

    return False


def is_pre_invocation_context(hook_name: str, payload_str: Optional[str] = None) -> bool:
    """
    Determines whether the execution context represents a PreInvocation or SessionStart event
    where the protojson contract requires emitting {"injectSteps": []} instead of {"decision": "allow"}.
    """
    if is_post_invocation_context(hook_name, payload_str):
        return False

    normalized = (hook_name or "").strip().lower().replace("_", "-")
    canonical = ALIASES.get(normalized, normalized)
    if (
        canonical in ("pre-invocation", "preinvocation", "session-start", "sessionstart")
        or "invocation" in normalized
        or "session-start" in normalized
        or "sessionstart" in normalized
        or "compaction" in normalized
        or "advisory" in normalized
    ):
        return True

    if payload_str:
        try:
            data = json.loads(payload_str)
            if isinstance(data, dict):
                event = extract_hook_event_name(data)
                if (
                    "invocation" in event
                    or "pre-invocation" in event
                    or "preinvocation" in event
                    or "sessionstart" in event
                    or "session-start" in event
                    or "session_start" in event
                    or "compaction" in event
                    or "advisory" in event
                ):
                    return True
                if "invocationNum" in data or "invocation_num" in data:
                    return True
        except (json.JSONDecodeError, ValueError, TypeError):
            pass

    return False


def is_post_tool_use_context(hook_name: str, payload_str: Optional[str] = None) -> bool:
    """
    Determines whether the execution context represents a PostToolUse event
    where the protojson contract requires emitting {} instead of {"decision": "allow"}.
    """
    if is_post_invocation_context(hook_name, payload_str) or is_pre_invocation_context(hook_name, payload_str):
        return False

    normalized = (hook_name or "").strip().lower().replace("_", "-")
    canonical = ALIASES.get(normalized, normalized)
    if canonical == "pre-tool-use" or normalized.startswith("pre-"):
        return False
    if normalized in ("stop", "stop-fence"):
        return False
    if canonical in ("compactor", "edit-guard", "post-tool-use") or normalized.startswith("post-"):
        return True

    if payload_str:
        try:
            data = json.loads(payload_str)
            if isinstance(data, dict):
                event = extract_hook_event_name(data)
                if "pre" in event or "stop" in event:
                    return False
                if "post" in event:
                    return True
                if (
                    "toolResponse" in data
                    or "tool_response" in data
                    or "toolOutput" in data
                    or "tool_output" in data
                    or "toolResult" in data
                    or "tool_result" in data
                ):
                    return True
                # Only treat generic keys like error/result/response/exitCode/output
                # as PostToolUse when tied to a tool call and not an explicit Stop payload.
                if (
                    data.get("action") == "evaluate_stop"
                    or "stopReason" in data
                    or "stop_reason" in data
                    or "terminationReason" in data
                    or "termination_reason" in data
                    or "continuationActive" in data
                    or "continuation_active" in data
                ):
                    return False
                has_tool_call = any(
                    k in data for k in ("toolCall", "tool_call", "toolName", "tool_name")
                )
                if has_tool_call and any(
                    k in data for k in ("error", "result", "response", "exitCode", "exit_code", "output")
                ):
                    return True
        except (json.JSONDecodeError, ValueError, TypeError):
            pass

    return False


def run_hook(hook_name: str, payload_str: Optional[str] = None) -> int:
    """
    Executes a lifecycle hook with fail-open deadlock protection.

    If any SyntaxError, ImportError, or unhandled exception occurs while
    loading or executing the hook:
    - Logs traceback to sys.stderr
    - Emits {} for PostToolUse events, or {"decision": "allow"} for PreToolUse/Stop
    - Returns 0
    """
    old_stdin = sys.stdin
    old_stdout = sys.stdout
    stdout_buf = io.StringIO()

    try:
        module_name = resolve_hook_module(hook_name)

        if payload_str is None:
            payload_str = read_hook_stdin(MAX_HOOK_PAYLOAD_BYTES, label=f"AGYIS HOOK RUNNER:{hook_name}")
        elif isinstance(payload_str, (bytes, bytearray)):
            payload_str = bytes(payload_str[:MAX_HOOK_PAYLOAD_BYTES]).decode("utf-8", errors="replace")
        elif isinstance(payload_str, str) and len(payload_str) > MAX_HOOK_PAYLOAD_BYTES:
            payload_str = payload_str[:MAX_HOOK_PAYLOAD_BYTES]

        is_post = is_post_tool_use_context(hook_name, payload_str)
        if is_post:
            try:
                data = json.loads(payload_str) if payload_str else {}
                if isinstance(data, dict) and not any(
                    k in data for k in ("hookEventName", "hookEvent", "hook_event", "event")
                ):
                    data["hookEvent"] = "PostToolUse"
                    payload_str = json.dumps(data)
            except (json.JSONDecodeError, ValueError, TypeError):
                pass

        canonical = ALIASES.get((hook_name or "").strip().lower().replace("_", "-"), (hook_name or "").strip().lower().replace("_", "-"))
        if canonical in ("pre-tool-use", "post-tool-use"):
            comp_mod = importlib.import_module("harness.hooks.composite_dispatch")
            result = comp_mod.run_composite(canonical, payload_str)
            old_stdout.write(json.dumps(result) + "\n")
            old_stdout.flush()
            return 0

        sys.stdin = io.StringIO(payload_str)

        try:
            sys.stdout = stdout_buf
            mod = importlib.import_module(module_name)
            if not hasattr(mod, "main") or not callable(mod.main):
                raise AttributeError(f"Hook module '{module_name}' does not expose a callable 'main()'.")
            mod.main()

            # Hook executed cleanly; flush captured output to actual stdout
            old_stdout.write(stdout_buf.getvalue())
            old_stdout.flush()
        except SystemExit as se:
            if se.code in (0, None):
                old_stdout.write(stdout_buf.getvalue())
                old_stdout.flush()
                return 0
            raise
        finally:
            sys.stdout = old_stdout
            sys.stdin = old_stdin

        return 0

    except (Exception, SystemExit) as exc:
        sys.stdout = old_stdout
        sys.stdin = old_stdin

        if isinstance(exc, SystemExit) and exc.code in (0, None):
            return 0

        sys.stderr.write(
            f"[AGYIS FAIL-OPEN HOOK RUNNER] Hook execution failed for '{hook_name}':\n"
        )
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()

        # Emit fail-open response tailored to hook event type
        if is_post_invocation_context(hook_name, payload_str):
            sys.stdout.write(json.dumps({"injectSteps": [], "terminationBehavior": ""}) + "\n")
        elif is_pre_invocation_context(hook_name, payload_str):
            sys.stdout.write(json.dumps({"injectSteps": []}) + "\n")
        elif is_post_tool_use_context(hook_name, payload_str):
            sys.stdout.write(json.dumps({}) + "\n")
        else:
            sys.stdout.write(json.dumps({"decision": "allow"}) + "\n")
        sys.stdout.flush()
        return 0


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint for standalone fail-safe hook runner."""
    ensure_utf8_stdio()
    if argv is None:
        argv = sys.argv[1:]

    if not argv:
        sys.stderr.write("Usage: python3 -m harness.hooks.runner <hook_name>\n")
        sys.stdout.write(json.dumps({"decision": "allow"}) + "\n")
        sys.stdout.flush()
        return 0

    hook_name = argv[0]
    return run_hook(hook_name)


if __name__ == "__main__":
    sys.exit(main())
