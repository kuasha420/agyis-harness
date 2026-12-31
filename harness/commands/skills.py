# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Modular skills management CLI command (ADR-014).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, List, Optional

from harness.delivery.skill_dedup import (
    canonical_skill_key,
    detect_duplicate_skills,
    enforce_single_source_skills,
    get_global_shadowed_skill_keys,
    normalize_skill_name,
    resolve_workspace_self_plugin_names,
)
from harness.delivery.surfaces import (
    find_workspace_root,
    resolve_canonical_config_dir,
)
from harness.skills import get_skill, list_skills, resolve_skills_to_sync, sync_skills
from harness.utils import theme
from harness.utils.workspace import is_harness_workspace


def _resolve_workspace_arg(args: argparse.Namespace) -> Path:
    ws_arg = getattr(args, "workspace", None)
    if ws_arg and ws_arg is not True:
        return Path(ws_arg).resolve()
    return find_workspace_root()


def _resolve_config_arg(args: argparse.Namespace) -> Path:
    raw_cfg_dir = getattr(args, "config_dir", None)
    return resolve_canonical_config_dir(Path(raw_cfg_dir) if raw_cfg_dir else None)


def _is_path_under_workspace(entry_path: Path, ws_root: Path) -> bool:
    """Return True when ``entry_path`` resides under ``ws_root`` (symlink-safe)."""
    try:
        resolved_ws = ws_root.resolve()
        parent_resolved = entry_path.parent.resolve()
        return parent_resolved == resolved_ws or parent_resolved.is_relative_to(resolved_ws)
    except OSError:
        return False


def _handle_prune_duplicates(args: argparse.Namespace) -> int:
    """Detect and prune duplicate skills shadowing active global plugins or config."""
    ws_root = _resolve_workspace_arg(args)
    config_dir = _resolve_config_arg(args)
    dry_run = bool(getattr(args, "dry_run", False))

    dup_report = detect_duplicate_skills(workspace_root=ws_root, config_dir=config_dir)
    removed = enforce_single_source_skills(
        config_dir=config_dir,
        workspace_dir=ws_root,
        dry_run=dry_run,
    )

    ws_removed = [p for p in removed if _is_path_under_workspace(Path(p), ws_root)]
    cfg_removed = [p for p in removed if not _is_path_under_workspace(Path(p), ws_root)]

    detected = list(dup_report.get("duplicates") or [])
    plugin_collisions = list(dup_report.get("plugin_collisions") or [])
    self_dual_cnt = int(dup_report.get("self_repo_dual_load_count") or 0)

    if getattr(args, "json", False):
        print(json.dumps({
            "workspace": str(ws_root),
            "config_dir": str(config_dir),
            "dry_run": dry_run,
            "detected_duplicates": detected,
            "plugin_collisions": plugin_collisions,
            "self_repo_dual_load_count": self_dual_cnt,
            "pruned_workspace": ws_removed,
            "pruned_config": cfg_removed,
            "total_pruned": len(removed),
        }, indent=2))
        return 0

    prefix = "Would prune" if dry_run else "Pruned"
    if removed:
        print(theme.badge("PASS", f"{prefix} {len(removed)} duplicate skill(s):"))
        for p in removed:
            print(f"  • {Path(p).name} ({p})")
        if plugin_collisions:
            print(
                theme.badge(
                    "WARN",
                    f"{len(plugin_collisions)} plugin-vs-plugin collision(s) remain ({', '.join(plugin_collisions[:5])}) — disable one conflicting plugin in config.json.",
                )
            )
    elif detected:
        preview = ", ".join(detected[:5]) + ("..." if len(detected) > 5 else "")
        remediation = dup_report.get("remediation") or "Disable one conflicting plugin in config.json."
        print(theme.badge("WARN", f"{len(detected)} non-prunable plugin duplicate(s) detected ({preview}): {remediation}"))
    elif self_dual_cnt > 0:
        print(f"0 actionable duplicate skills found across workspace ({ws_root}) and config ({config_dir}).")
        print(
            f"INFO: {self_dual_cnt} self-repo skill(s) dual-loaded with active self-plugin (git-tracked symlinks preserved)."
        )
    else:
        print(f"No duplicate skills found across workspace ({ws_root}) and config ({config_dir}).")
    return 0


def _handle_sync_skills(args: argparse.Namespace) -> int:
    """Sync modular skills while avoiding 2x duplication of active global plugin skills."""
    target_dir = getattr(args, "target_dir", None)
    ws_arg = getattr(args, "workspace", None)
    if target_dir:
        dest = Path(target_dir)
        ws_root = dest.parent.parent.resolve() if dest.name == "skills" and dest.parent.name in (".agents", "_agents") else None
    elif ws_arg and ws_arg is not True:
        ws_root = Path(ws_arg).resolve()
        dest = ws_root / ".agents" / "skills"
    else:
        ws_root = find_workspace_root()
        dest = ws_root / ".agents" / "skills"

    names: List[str] = []
    name_arg = getattr(args, "name", None)
    if name_arg:
        names.append(name_arg)
    skills_arg = getattr(args, "skills", None)
    if skills_arg:
        names.extend([s.strip() for s in skills_arg.split(",") if s.strip()])

    group_arg = getattr(args, "group", None)
    stack_arg = getattr(args, "stack", None)
    override_arg = bool(getattr(args, "override", False))
    dedup_arg = not bool(getattr(args, "no_dedup", False))
    as_json = bool(getattr(args, "json", False))

    label = "all"
    if names:
        label = f"skills={','.join(names)}"
    elif group_arg:
        label = f"group={group_arg}"
    elif stack_arg:
        label = f"stack={stack_arg}"

    skipped_global: List[str] = []
    sync_names: List[str] | None = names or None
    sync_group = group_arg
    sync_stack = stack_arg

    if dedup_arg and not override_arg and ws_root is not None and not is_harness_workspace(ws_root):
        config_dir = _resolve_config_arg(args)
        self_plugins = resolve_workspace_self_plugin_names(ws_root)
        global_shadowed = get_global_shadowed_skill_keys(config_dir, exclude_plugins=self_plugins)
        if global_shadowed:
            try:
                if names or group_arg or stack_arg:
                    candidates = resolve_skills_to_sync(
                        skill_names=names or None,
                        group=group_arg,
                        stack=stack_arg,
                        workspace_root=ws_root,
                    ) or []
                else:
                    candidates = [s.path.parent.name for s in list_skills()]
            except ValueError as exc:
                sys.stderr.write(theme.badge("FAIL", str(exc), stream=sys.stderr) + "\n")
                return 1

            kept: List[str] = []
            for sk in candidates:
                if normalize_skill_name(sk) in global_shadowed or canonical_skill_key(sk) in global_shadowed:
                    skipped_global.append(sk)
                else:
                    kept.append(sk)

            if not kept:
                if as_json:
                    print(json.dumps({
                        "dest": str(dest),
                        "synced": [],
                        "skipped_global": skipped_global,
                    }, indent=2))
                else:
                    print(
                        theme.badge(
                            "PASS",
                            f"Skipped {len(skipped_global)} skill(s) already provided by active global plugin ({label}); 0 workspace duplicates created.",
                        )
                    )
                return 0
            sync_names = kept
            sync_group = None
            sync_stack = None

    try:
        synced = sync_skills(
            target_dir=dest,
            skill_names=sync_names,
            group=sync_group,
            stack=sync_stack,
            dedup=dedup_arg,
            override=override_arg,
        )
    except ValueError as exc:
        sys.stderr.write(theme.badge("FAIL", str(exc), stream=sys.stderr) + "\n")
        return 1

    if as_json:
        print(json.dumps({
            "dest": str(dest),
            "synced": [str(p) for p in synced],
            "skipped_global": skipped_global,
        }, indent=2))
        return 0

    print(theme.badge("PASS", f"Synchronized {len(synced)} skill(s) ({label}) to {dest}:"))
    for p in synced:
        print(f"  • {p.parent.name} -> {p}")
    if skipped_global:
        print(f"  • Skipped {len(skipped_global)} skill(s) already provided by active global plugin.")
    return 0


def _resolve_skill_provenance(tier: str) -> tuple[str, Optional[str]]:
    """Map registry tier string into (provenance_group, plugin_name)."""
    t = str(tier or "").strip()
    if t in ("workspace", "workspace_alt"):
        return "Workspace", None
    if t.startswith("plugin:"):
        plug = t.split(":", 1)[1].strip() or None
        return "Plugin", plug
    if t == "user":
        return "Global", None
    return "Built-in", None


def _truncate_single_line(text: str, max_chars: int = 64) -> str:
    """Collapse multiline whitespace/bullets and truncate cleanly to one line."""
    single = " ".join(str(text or "").split())
    if len(single) <= max_chars:
        return single
    return single[: max(1, max_chars - 3)].rstrip() + "..."


def cmd_skills(args: argparse.Namespace) -> int:
    """Lists, inspects, or synchronizes modular product skills."""
    if getattr(args, "prune_duplicates", False):
        return _handle_prune_duplicates(args)

    if getattr(args, "sync", False):
        return _handle_sync_skills(args)

    if getattr(args, "name", None):
        spec = get_skill(args.name)
        if not spec:
            sys.stderr.write(theme.badge("FAIL", f"Skill '{args.name}' not found.", stream=sys.stderr) + "\n")
            return 1
        if getattr(args, "json", False):
            print(
                json.dumps(
                    {
                        "name": spec.name,
                        "description": spec.description,
                        "path": str(spec.path),
                        "frontmatter": spec.frontmatter,
                    },
                    indent=2,
                )
            )
            return 0
        print(f"Skill: {spec.name}")
        print(f"Path:  {spec.path}")
        print(f"Description:\n  {spec.description}\n")
        print(theme.rule())
        print(spec.body.strip())
        return 0

    ws_root = _resolve_workspace_arg(args)
    cfg_dir = _resolve_config_arg(args)
    skills = list_skills(include_external=True, workspace_root=ws_root, config_dir=cfg_dir)
    if getattr(args, "json", False):
        print(
            json.dumps(
                [
                    {
                        "name": s.name,
                        "description": s.description,
                        "path": str(s.path),
                        "tier": s.tier,
                        "provenance": _resolve_skill_provenance(s.tier)[0],
                    }
                    for s in skills
                ],
                indent=2,
            )
        )
        return 0

    grouped: dict[str, list[tuple[Any, Optional[str]]]] = {
        "Workspace": [],
        "Plugin": [],
        "Global": [],
        "Built-in": [],
    }
    for s in skills:
        group, plug = _resolve_skill_provenance(s.tier)
        grouped[group].append((s, plug))

    print(theme.style(f"Agyis Modular Skills ({len(skills)} available):", "ink", bold=True))
    print(theme.rule())
    for group in ("Workspace", "Plugin", "Global", "Built-in"):
        items = grouped[group]
        if not items:
            continue
        print(theme.style(f"{group} ({len(items)}):", "ink", bold=True))
        for s, plug in items:
            desc_budget = 50 if plug else 64
            prefix = f"[{plug}] " if plug else ""
            desc_line = prefix + _truncate_single_line(s.description, max_chars=desc_budget)
            print(f"  • {theme.pad_display(s.name, 24)} {desc_line}")

    dup_report = detect_duplicate_skills(
        workspace_root=ws_root,
        config_dir=cfg_dir,
    )
    if dup_report.get("status") == "WARNING":
        dups = dup_report.get("duplicates") or []
        plugin_collisions = set(dup_report.get("plugin_collisions") or [])
        preview = ", ".join(dups[:5]) + ("..." if len(dups) > 5 else "")
        if set(dups) <= plugin_collisions:
            advice = dup_report.get("remediation") or "disable one conflicting plugin in config.json."
            msg = f"Duplicate skills detected ({len(dups)}): {preview} — {advice}"
        else:
            msg = (
                f"Duplicate skills detected ({len(dups)}): {preview} — "
                "run 'agyis skills --prune-duplicates' to restore single-source hygiene."
            )
        print("\n" + theme.badge("WARN", msg))
    print()
    return 0
