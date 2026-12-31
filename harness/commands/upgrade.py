# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Self-upgrade CLI command (`agyis upgrade`).
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict
import urllib.error

from harness.delivery.upgrade import rollback_upgrade, run_upgrade
from harness.delivery.upgrade_systemd import manage_upgrade_service
from harness.utils import theme


def _print_upgrade_report(result: Dict[str, Any]) -> None:
    """Render concise terminal report for agyis upgrade."""
    ok = bool(result.get("success", False))
    badge_kind = "PASS" if ok else "FAIL"
    msg = str(result.get("message") or result.get("status") or "Upgrade completed.")
    print(theme.badge(badge_kind, msg))

    if result.get("mode") == "dev_symlink":
        branch = result.get("branch") or "detached"
        print(f"  • Checkout: {result.get('checkout_dir')} (branch={branch}, dirty={result.get('dirty')})")
    elif result.get("channel"):
        print(f"  • Channel:  {result.get('channel')} (installed={result.get('installed_version')})")

    if result.get("channel_warning"):
        print(f"  • Warning:  {result['channel_warning']}")
    if result.get("branch_warning"):
        print(f"  • Warning:  {result['branch_warning']}")

    if result.get("sha256"):
        print(f"  • SHA256:   {result['sha256']}")

    doctor = result.get("doctor")
    if isinstance(doctor, dict) and isinstance(doctor.get("summary"), dict):
        s = doctor["summary"]
        print(
            f"  • Doctor:   {s.get('ok', 0)} OK | {s.get('warning', 0)} Warnings | "
            f"{s.get('outdated', 0)} Outdated | {s.get('missing', 0)} Missing"
        )

    plugins = result.get("plugins")
    if isinstance(plugins, dict):
        print(
            f"  • Plugins:  {plugins.get('cloned_count', 0)} cloned "
            f"({plugins.get('behind_count', 0)} behind, {plugins.get('dirty_count', 0)} dirty)"
        )
        for item in plugins.get("results", []):
            err = f" ({item['error']})" if item.get("error") else ""
            print(f"    - {item.get('name')}: {item.get('action')}{err}")

    if ok and result.get("status") in ("upgraded", "rolled_back"):
        print(
            "  • Next Step: Reload Antigravity Desktop "
            "(Cmd/Ctrl+Shift+P -> Reload Window, or restart Desktop) "
            "so updated hooks, skills, themes, sidecar, and MCP tools activate."
        )


def cmd_upgrade(args: argparse.Namespace) -> int:
    """Execute agyis self-upgrade and optional git-cloned plugin updates."""
    as_json = bool(getattr(args, "json", False))
    service_action = getattr(args, "service", None)
    if service_action:
        return manage_upgrade_service(str(service_action), json_output=as_json)

    try:
        if getattr(args, "rollback", False):
            result = rollback_upgrade(
                dry_run=bool(getattr(args, "dry_run", False)),
                no_restart=bool(getattr(args, "no_restart", False)),
            )
        else:
            result = run_upgrade(
                check=bool(getattr(args, "check", False)),
                channel=str(getattr(args, "channel", "auto") or "auto"),
                target_version=getattr(args, "version", None),
                plugins=bool(getattr(args, "plugins", False)),
                dry_run=bool(getattr(args, "dry_run", False)),
                no_restart=bool(getattr(args, "no_restart", False)),
                auto=bool(getattr(args, "auto", False)),
            )
    except (RuntimeError, urllib.error.URLError, ValueError, OSError) as exc:
        err_payload = {"success": False, "status": "error", "error": str(exc)}
        if as_json:
            print(json.dumps(err_payload, indent=2))
        else:
            sys.stderr.write(theme.badge("FAIL", f"Upgrade failed: {exc}", stream=sys.stderr) + "\n")
        return 1

    if as_json:
        print(json.dumps(result, indent=2))
    else:
        _print_upgrade_report(result)

    return 0 if result.get("success") else 1
