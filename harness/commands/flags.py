# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Runtime Feature Flags CLI Command (`agyis flags [list|status|enable|disable|reset]`).
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List

from harness.runtime.feature_flags import (
    audit_feature_flags,
    evaluate_feature_flag,
    list_feature_flags,
    resolve_feature_channel,
    set_feature_flag,
)
from harness.utils import theme


def _format_flags_table(flags: List[Dict[str, Any]], channel: str) -> str:
    """Format evaluated feature flags as a themed terminal table."""
    enabled_cnt = sum(1 for item in flags if item["enabled"])
    lines: List[str] = [
        theme.banner(
            "Agyis Feature Flags",
            subtitle=f"Channel: {channel} | Enabled: {enabled_cnt}/{len(flags)}",
            badge_label=f"{enabled_cnt}/{len(flags)} ON",
            status="PASS" if enabled_cnt else "INFO",
        )
    ]
    rows: List[List[str]] = []
    for item in flags:
        state_badge = (
            theme.badge("PASS", "ON", bracketed=True)
            if item["enabled"]
            else theme.badge("INFO", "OFF", bracketed=True)
        )
        rows.append([
            item["name"],
            state_badge,
            item["source"],
            item["stage"],
            "on" if item["default"] else "off",
            item["owner_issue"],
        ])
    lines.append(theme.format_table(["Flag", "State", "Source", "Stage", "Default", "Issue"], rows))
    lines.append(theme.rule("━"))
    return "\n".join(lines)


def _format_single_flag(item: Dict[str, Any]) -> str:
    """Format a single evaluated feature flag status block."""
    kind = "PASS" if item["enabled"] else "INFO"
    state_word = "ON" if item["enabled"] else "OFF"
    lines = [
        theme.badge(kind, f"{item['name']} = {state_word}"),
        f"  • Channel:     {item['channel']}",
        f"  • Source:      {item['source']}",
        f"  • Stage:       {item['stage']} (default: {'on' if item['default'] else 'off'})",
        f"  • Owner Issue: {item['owner_issue']}",
        f"  • Description: {item['description']}",
    ]
    return "\n".join(lines)


def _emit_error(exc: BaseException, *, is_json: bool) -> int:
    """Emit structured JSON or concise terminal error and return exit code 1."""
    if isinstance(exc, KeyError):
        msg = str(exc.args[0]) if exc.args else ""
    else:
        msg = str(exc)
    if is_json:
        print(json.dumps({"success": False, "error": msg}, indent=2))
    else:
        sys.stderr.write(theme.badge("FAIL", f"Error: {msg}", stream=sys.stderr) + "\n")
    return 1


def _handle_list(args: argparse.Namespace, *, is_json: bool) -> int:
    workspace = getattr(args, "workspace", None)
    channel = getattr(args, "channel", None)
    eff_channel = resolve_feature_channel(channel=channel)
    flags = list_feature_flags(workspace_root=workspace, channel=channel)

    if is_json:
        print(
            json.dumps(
                {
                    "success": True,
                    "action": "list",
                    "channel": eff_channel,
                    "count": len(flags),
                    "flags": flags,
                },
                indent=2,
            )
        )
        return 0

    print(_format_flags_table(flags, eff_channel))
    return 0


def _handle_status(args: argparse.Namespace, *, is_json: bool) -> int:
    workspace = getattr(args, "workspace", None)
    channel = getattr(args, "channel", None)
    flag_name = getattr(args, "flag", None)

    if flag_name:
        result = evaluate_feature_flag(flag_name, workspace_root=workspace, channel=channel)
        if is_json:
            print(
                json.dumps(
                    {
                        "success": True,
                        "action": "status",
                        "channel": result["channel"],
                        "flag": result,
                    },
                    indent=2,
                )
            )
            return 0
        print(_format_single_flag(result))
        return 0

    eff_channel = resolve_feature_channel(channel=channel)
    flags = list_feature_flags(workspace_root=workspace, channel=channel)
    audit = audit_feature_flags(workspace_root=workspace, channel=channel)
    if is_json:
        print(
            json.dumps(
                {
                    "success": True,
                    "action": "status",
                    "channel": eff_channel,
                    "audit": audit,
                    "flags": flags,
                },
                indent=2,
            )
        )
        return 0

    print(_format_flags_table(flags, eff_channel))
    if audit["status"] == "WARNING":
        print(theme.badge("WARN", f"Audit Warning: {audit['details']}"))
        if audit.get("remediation"):
            print(f"  Remediation: {audit['remediation']}")
    return 0


def _handle_mutate(args: argparse.Namespace, *, action: str, is_json: bool) -> int:
    workspace = getattr(args, "workspace", None)
    channel = getattr(args, "channel", None)
    scope = getattr(args, "scope", "global")
    flag_name = getattr(args, "flag", "")

    eff_channel = resolve_feature_channel(channel=channel)
    evaluate_feature_flag(flag_name, workspace_root=workspace, channel=eff_channel)

    enabled_val = True if action == "enable" else (False if action == "disable" else None)
    target_path = set_feature_flag(
        flag_name,
        enabled_val,
        scope=scope,
        workspace_root=workspace,
    )
    evaluated = evaluate_feature_flag(flag_name, workspace_root=workspace, channel=eff_channel)

    if is_json:
        print(
            json.dumps(
                {
                    "success": True,
                    "action": action,
                    "scope": scope,
                    "config_path": str(target_path),
                    "flag": evaluated,
                },
                indent=2,
            )
        )
        return 0

    verb = {"enable": "Enabled", "disable": "Disabled", "reset": "Reset"}[action]
    state_word = "ON" if evaluated["enabled"] else "OFF"
    print(theme.badge("PASS", f"{verb} feature flag '{evaluated['name']}' (scope={scope})"))
    print(f"  • Effective:   {state_word} (source={evaluated['source']}, channel={evaluated['channel']})")
    print(f"  • Config File: {target_path}")
    return 0


def cmd_flags(args: argparse.Namespace) -> int:
    """Handle `agyis flags [list|status|enable|disable|reset]` subcommands."""
    action = getattr(args, "flags_action", None) or "list"
    is_json = bool(getattr(args, "json", False))

    try:
        if action == "list":
            return _handle_list(args, is_json=is_json)
        if action == "status":
            return _handle_status(args, is_json=is_json)
        if action in ("enable", "disable", "reset"):
            return _handle_mutate(args, action=action, is_json=is_json)
        return _emit_error(ValueError(f"Unknown flags action: {action}"), is_json=is_json)
    except (KeyError, ValueError, OSError) as exc:
        return _emit_error(exc, is_json=is_json)


__all__ = ["cmd_flags"]
