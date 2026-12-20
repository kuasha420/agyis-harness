# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""CLI command handler for `agyis automation [list|scaffold|validate]`."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Dict, List

from harness.automation.templates import (
    AUTOMATION_TEMPLATES,
    default_config_dir,
    scaffold_automation,
    validate_sidecar_config,
)


def _emit_error(exc: BaseException, *, is_json: bool) -> int:
    msg = str(exc)
    if is_json:
        print(json.dumps({"success": False, "error": msg}, indent=2))
    else:
        sys.stderr.write(f"Error: {msg}\n")
    return 1


def _handle_list(*, is_json: bool) -> int:
    items: List[Dict[str, Any]] = []
    for name, tpl in AUTOMATION_TEMPLATES.items():
        items.append({
            "name": name,
            "sidecar_id": tpl["sidecar_id"],
            "display_name": tpl["display_name"],
            "default_cron": tpl["cron"],
            "access_grants": list(tpl["grants"]),
        })

    if is_json:
        print(json.dumps({"success": True, "count": len(items), "templates": items}, indent=2))
        return 0

    for item in items:
        grants = ", ".join(item["access_grants"])
        print(f"- {item['name']} ({item['sidecar_id']}) [{item['default_cron']}]")
        print(f"  {item['display_name']} | grants: {grants}")
    return 0


def _handle_scaffold(args: argparse.Namespace, *, is_json: bool) -> int:
    target_name = getattr(args, "template", "") or ""
    names = list(AUTOMATION_TEMPLATES) if target_name == "all" else [target_name]
    config_dir = getattr(args, "config_dir", None)
    workspace = getattr(args, "workspace", None)
    tz = getattr(args, "tz", None)
    cron = getattr(args, "cron", None)
    overwrite = bool(getattr(args, "overwrite", False))
    dry_run = bool(getattr(args, "dry_run", False))

    results: List[Dict[str, Any]] = []
    for name in names:
        results.append(
            scaffold_automation(
                name,
                config_dir=config_dir,
                workspace_root=workspace,
                tz=tz,
                cron=cron,
                overwrite=overwrite,
                dry_run=dry_run,
            )
        )

    if is_json:
        payload: Dict[str, Any] = {
            "success": True,
            "dry_run": dry_run,
            "enabled": False,
            "count": len(results),
            "automations": results,
        }
        print(json.dumps(payload, indent=2))
        return 0

    for idx, res in enumerate(results):
        if idx > 0:
            print("")
        print(f"**{res['display_name']} is created DISABLED and will not run until you enable it.**")
        print("")
        print(res["automation_card"])
        status_note = "Dry run (not written)" if res["dry_run"] else f"Written: {res['path']}"
        print(f"Schedule once enabled: {res['schedule']} ({status_note})")
        print(f"Permissions: {', '.join(res['access_grants'])}")
    return 0


def _validate_single_file(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {"path": str(path), "valid": False, "errors": [f"File not found: {path}"]}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"path": str(path), "valid": False, "errors": [f"Invalid JSON: {exc}"]}
    ok, errors = validate_sidecar_config(data)
    return {"path": str(path), "valid": ok, "errors": errors}


def _handle_validate(args: argparse.Namespace, *, is_json: bool) -> int:
    raw_path = getattr(args, "path", None)
    if raw_path:
        paths = [Path(raw_path).expanduser()]
    else:
        cfg_dir = Path(args.config_dir).expanduser() if getattr(args, "config_dir", None) else default_config_dir()
        sidecars_dir = cfg_dir / "sidecars"
        paths = sorted(sidecars_dir.glob("*/sidecar.json")) if sidecars_dir.is_dir() else []

    results = [_validate_single_file(p) for p in paths]
    all_ok = all(item["valid"] for item in results)

    if is_json:
        print(
            json.dumps(
                {
                    "success": all_ok,
                    "count": len(results),
                    "valid_count": sum(1 for item in results if item["valid"]),
                    "results": results,
                },
                indent=2,
            )
        )
        return 0 if all_ok else 1

    if not results:
        print("No sidecar.json files found to validate.")
        return 0

    for item in results:
        label = "PASS" if item["valid"] else "FAIL"
        print(f"[{label}] {item['path']}")
        for err in item["errors"]:
            print(f"  - {err}")
    return 0 if all_ok else 1


def cmd_automation(args: argparse.Namespace) -> int:
    """Handle `agyis automation [list|scaffold|validate]` subcommands."""
    action = getattr(args, "automation_action", None) or "list"
    is_json = bool(getattr(args, "json", False))

    try:
        if action == "list":
            return _handle_list(is_json=is_json)
        if action == "scaffold":
            return _handle_scaffold(args, is_json=is_json)
        if action == "validate":
            return _handle_validate(args, is_json=is_json)
        return _emit_error(ValueError(f"Unknown automation action: {action}"), is_json=is_json)
    except (FileExistsError, ValueError, OSError) as exc:
        return _emit_error(exc, is_json=is_json)


__all__ = ["cmd_automation"]
