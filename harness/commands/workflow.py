# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""CLI command handler for 'agyis workflow' (Issue #91)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List

from harness.workflows.catalog import list_workflows, render_workflow
from harness.workflows.ledger import (
    evaluate_barrier,
    load_manifest,
    manifest_path,
    validate_manifest,
)


def _resolve_workspace(args: argparse.Namespace) -> Path:
    """Resolves --workspace argument or defaults to current working directory."""
    ws = getattr(args, "workspace", None)
    return Path(ws).resolve() if ws else Path.cwd().resolve()


def _handle_list(as_json: bool) -> int:
    """Handles 'agyis workflow list'."""
    items = list_workflows()
    if as_json:
        print(json.dumps({"workflows": items, "count": len(items)}, indent=2))
        return 0
    print(f"Built-in run_workflow templates ({len(items)}):")
    for item in items:
        phases = " -> ".join(item["phases"])
        print(f"  - {item['name']} [{item['workspace_mode']}]: {item['description']}")
        print(f"      phases: {phases}")
    return 0


def _handle_render(args: argparse.Namespace, as_json: bool) -> int:
    """Handles 'agyis workflow render <name> [--out <path>]'."""
    name = getattr(args, "name", None)
    out_path = getattr(args, "out", None)
    if not name:
        msg = "Workflow template name is required."
        print(json.dumps({"ok": False, "error": msg}) if as_json else msg)
        return 1
    try:
        result = render_workflow(name, out_path=out_path)
    except (KeyError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}) if as_json else str(exc))
        return 1
    if as_json:
        print(json.dumps({"ok": True, **result}, indent=2))
        return 0
    if result["written"]:
        print(f"Rendered '{name}' -> {result['out_path']} ({result['bytes']} bytes)")
    else:
        print(result["source"], end="")
    return 0


def _handle_status(args: argparse.Namespace, as_json: bool) -> int:
    """Handles 'agyis workflow status [--workspace <path>]'."""
    ws = _resolve_workspace(args)
    target = manifest_path(ws)
    try:
        manifest = load_manifest(ws, path=target)
    except (FileNotFoundError, OSError, json.JSONDecodeError, ValueError) as exc:
        payload = {"exists": False, "path": str(target), "error": str(exc)}
        if as_json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"No readable workflow manifest at {target}: {exc}")
        return 1

    phase_summaries: List[Dict[str, Any]] = []
    for phase in manifest.get("phases", []):
        tasks = phase.get("tasks", [])
        counts: Dict[str, int] = {}
        for task in tasks:
            st = str(task.get("status", "pending"))
            counts[st] = counts.get(st, 0) + 1
        phase_summaries.append(
            {
                "name": phase.get("name", ""),
                "status": phase.get("status", "pending"),
                "barrier": evaluate_barrier(phase),
                "task_count": len(tasks),
                "task_statuses": counts,
            }
        )

    summary = {
        "exists": True,
        "path": str(target),
        "workflow_id": manifest.get("workflow_id", ""),
        "template": manifest.get("template", ""),
        "status": manifest.get("status", "pending"),
        "updated_at": manifest.get("updated_at", ""),
        "phases": phase_summaries,
    }
    if as_json:
        print(json.dumps(summary, indent=2))
        return 0

    print(
        f"workflow {summary['workflow_id']} ({summary['template']}): "
        f"{summary['status']} [{target}]"
    )
    for ps in phase_summaries:
        print(
            f"  - {ps['name']}: status={ps['status']} barrier={ps['barrier']} "
            f"tasks={ps['task_count']} {ps['task_statuses']}"
        )
    return 0


def _handle_validate(args: argparse.Namespace, as_json: bool) -> int:
    """Handles 'agyis workflow validate-manifest [<path>] [--workspace <path>]'."""
    ws = _resolve_workspace(args)
    explicit_path = getattr(args, "path", None)
    target = Path(explicit_path) if explicit_path else manifest_path(ws)
    try:
        manifest = load_manifest(ws, path=target)
    except (FileNotFoundError, OSError, json.JSONDecodeError, ValueError) as exc:
        payload = {"valid": False, "path": str(target), "errors": [str(exc)]}
        if as_json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"FAIL {target}: {exc}")
        return 1

    ok, errors = validate_manifest(manifest)
    payload = {"valid": ok, "path": str(target), "errors": errors}
    if as_json:
        print(json.dumps(payload, indent=2))
        return 0 if ok else 1

    if ok:
        print(f"PASS {target}: valid manifest DAG and disjoint ownership")
        return 0
    print(f"FAIL {target}: {len(errors)} error(s)")
    for err in errors:
        print(f"  - {err}")
    return 1


def cmd_workflow(args: argparse.Namespace) -> int:
    """Dispatches 'agyis workflow' subcommands."""
    action = getattr(args, "workflow_command", None) or getattr(args, "action", None) or "list"
    as_json = bool(getattr(args, "json", False))
    if action == "list":
        return _handle_list(as_json)
    if action == "render":
        return _handle_render(args, as_json)
    if action == "status":
        return _handle_status(args, as_json)
    if action == "validate-manifest":
        return _handle_validate(args, as_json)
    msg = f"Unknown workflow action '{action}'. Valid: list, render, status, validate-manifest"
    print(json.dumps({"ok": False, "error": msg}) if as_json else msg)
    return 1


__all__ = ["cmd_workflow"]
