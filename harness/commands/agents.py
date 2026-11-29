# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Specialist subagent role playbooks, validation, prompt rendering, and cleanup CLI (ADR-014).
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
from typing import Any, Dict, List, Optional

from harness.delivery.constants import DEFAULT_SURFACE_NAMES
from harness.delivery.surfaces import (
    _LEGACY_QUOTA_AGENT_FILES,
    is_obsolete_config_agents_symlink,
)
from harness.subagents import (
    DEFAULT_AGENTS_DIR,
    AgentArchetype,
    build_role_subagent_prompt,
    get_agent_spec,
    get_role_playbook,
    inspect_workspace_context,
    list_agent_specs,
    list_role_playbooks,
    recommend_builtin_typename,
    scaffold_agent_markdown,
    validate_agent_spec,
)
from harness.utils import theme

UPSTREAM_QUOTA_ISSUE_REF = "google-antigravity/antigravity-cli#1890"


def _get_repo_root() -> Path:
    from harness.delivery.surfaces import find_workspace_root

    cli_mod = sys.modules.get("harness.cli")
    test_override = getattr(cli_mod, "_TEST_WORKSPACE_ROOT", None) if cli_mod else None
    if test_override:
        return Path(test_override)
    return find_workspace_root()


def _resolve_config_dir(args: argparse.Namespace) -> Path:
    cfg_arg = getattr(args, "config_dir", None)
    if cfg_arg is not None and str(cfg_arg).strip():
        return Path(cfg_arg).expanduser().resolve()
    env_cfg = os.environ.get("AGYIS_CONFIG_DIR") or os.environ.get("PSL_CONFIG_DIR")
    if env_cfg and env_cfg.strip():
        return Path(env_cfg.strip()).expanduser().resolve()
    return (Path.home() / ".gemini" / "config").expanduser().resolve()


def _is_obsolete_repo_agents_symlink(root_link: Path, ws_root: Path) -> bool:
    """Return True only when ``ws_root / 'agents'`` points to workspace/package agent dirs."""
    if not root_link.is_symlink():
        return False
    candidates = (ws_root / "harness" / "agents", ws_root / ".agents" / "agents")
    cand_norm: set[str] = set()
    cand_resolved: set[Path] = set()
    for cand in candidates:
        cand_norm.add(os.path.normpath(str(cand)))
        try:
            res = cand.resolve()
            cand_resolved.add(res)
            cand_norm.add(str(res))
        except (OSError, RuntimeError):
            pass
    try:
        if root_link.resolve() in cand_resolved:
            return True
    except (OSError, RuntimeError):
        pass
    try:
        raw_t = os.readlink(root_link)
    except OSError:
        return False
    raw_slash = raw_t.replace("\\", "/")
    if "harness/agents" in raw_slash or ".agents/agents" in raw_slash:
        return True
    raw_joined = os.path.join(str(root_link.parent), raw_t) if not os.path.isabs(raw_t) else raw_t
    raw_norm = os.path.normpath(raw_joined)
    if raw_norm in cand_norm:
        return True
    try:
        if Path(raw_norm).resolve() in cand_resolved:
            return True
    except (OSError, RuntimeError):
        pass
    return False


def _audit_stale_agent_files(ws_root: Path, config_dir: Path) -> List[Dict[str, str]]:
    """Scan workspace, global config, and agyis plugin caches for quota-burning custom .md agent files."""
    findings: List[Dict[str, str]] = []
    seen: set[Path] = set()

    # In global config (~/.gemini/config/agents) and workspace (.agents/agents),
    # only flag known Agyis/legacy quota agents so user-authored custom agents are preserved.
    for scope_label, legacy_dir in (
        ("global_config", config_dir / "agents"),
        ("workspace", ws_root / ".agents" / "agents"),
    ):
        if not legacy_dir.is_dir():
            continue
        for fname in sorted(_LEGACY_QUOTA_AGENT_FILES):
            md_file = legacy_dir / fname
            if not (md_file.is_file() or md_file.is_symlink()):
                continue
            try:
                resolved = md_file.resolve()
            except OSError:
                resolved = md_file
            if md_file in seen or resolved in seen:
                continue
            seen.add(md_file)
            seen.add(resolved)
            findings.append({"scope": scope_label, "path": str(md_file)})

    scan_dirs: List[tuple[str, Path]] = [
        ("repo_package", ws_root / "harness" / "agents"),
    ]
    plugins_dir = config_dir / "plugins"
    for plugin_name in ("agyis-harness", "psl-agy-harness"):
        plugin_root = plugins_dir / plugin_name
        if plugin_root.is_dir() or plugin_root.is_symlink():
            scan_dirs.append(("plugin", plugin_root / "agents"))
            scan_dirs.append(("plugin_harness", plugin_root / "harness" / "agents"))

    for scope_label, sdir in scan_dirs:
        if not sdir.is_dir():
            continue
        for md_file in sorted(sdir.glob("*.md")):
            if not (md_file.is_file() or md_file.is_symlink()):
                continue
            try:
                resolved = md_file.resolve()
            except OSError:
                resolved = md_file
            if md_file in seen or resolved in seen:
                continue
            seen.add(md_file)
            findings.append({"scope": scope_label, "path": str(md_file)})

    root_link = ws_root / "agents"
    if _is_obsolete_repo_agents_symlink(root_link, ws_root):
        findings.append({"scope": "repo_symlink", "path": str(root_link)})
    return findings


def _wipe_stale_agent_files(ws_root: Path, config_dir: Path, *, dry_run: bool = False) -> Dict[str, Any]:
    """Delete stale custom .md agent files and obsolete surface `agents` symlinks."""
    stale = _audit_stale_agent_files(ws_root, config_dir)
    removed: List[str] = []
    surface_links_removed: List[str] = []

    for item in stale:
        p = Path(item["path"])
        if not dry_run:
            try:
                if p.is_symlink() or p.is_file():
                    p.unlink()
            except OSError as exc:
                sys.stderr.write(f"Warning: Failed removing {p}: {exc}\n")
                continue
        removed.append(str(p))

    if not dry_run:
        ws_agents = ws_root / ".agents" / "agents"
        if ws_agents.is_dir() and not any(ws_agents.iterdir()):
            try:
                ws_agents.rmdir()
            except OSError:
                pass

    base_gemini = config_dir.parent
    for sname in DEFAULT_SURFACE_NAMES:
        slink = base_gemini / sname / "agents"
        if not is_obsolete_config_agents_symlink(slink, config_dir):
            continue
        if not dry_run:
            try:
                slink.unlink()
            except OSError as exc:
                sys.stderr.write(f"Warning: Failed unlinking {slink}: {exc}\n")
                continue
        surface_links_removed.append(str(slink))

    return {
        "removed": removed,
        "surface_links_removed": surface_links_removed,
        "dry_run": dry_run,
    }


def _handle_rehydrate(args: argparse.Namespace, target_name: Optional[str]) -> int:
    from harness.subagents import list_active_subagent_statuses, rehydrate_subagent_session

    conv_id = getattr(args, "id", None) or target_name
    brain_dir = getattr(args, "brain_dir", None)
    if not conv_id:
        statuses = list_active_subagent_statuses(brain_dir=brain_dir)
        if not statuses:
            sys.stderr.write("No active subagent sessions found to rehydrate.\n")
            return 1
        conv_id = statuses[0].conversation_id
    try:
        res = rehydrate_subagent_session(conv_id=conv_id, brain_dir=brain_dir)
    except FileNotFoundError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 1
    if getattr(args, "json", False):
        print(json.dumps(res, indent=2))
        return 0
    print(f"Rehydrated Subagent Session: {res['conversation_id']}")
    print(f"  Role:            {res['role']}")
    print(f"  Status:          {res['status']}")
    print(f"  Step Count:      {res['step_count']}")
    print(f"  Tool Calls:      {res['tool_calls_count']}")
    print(f"  Last Step:       {res['last_step_index']}")
    if res.get("completed_files"):
        print(f"  Completed Files ({len(res['completed_files'])}):")
        for cf in res["completed_files"]:
            print(f"    • {cf}")
    if res.get("error"):
        print(f"  Error:           {res['error']}")
    if res.get("prompt"):
        prompt_preview = res["prompt"][:150].replace("\n", " ")
        print(f"  Prompt:          {prompt_preview}...")
    return 0


def _handle_prompt(args: argparse.Namespace, target_name: Optional[str]) -> int:
    role_query = target_name or getattr(args, "archetype", None) or "builder"
    pure_ro = bool(getattr(args, "pure_readonly", False))
    try:
        playbook = get_role_playbook(role_query)
    except (KeyError, ValueError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 1

    typename = recommend_builtin_typename(role_query, pure_readonly=pure_ro)
    prompt_text = build_role_subagent_prompt(
        playbook.role,
        task=str(getattr(args, "task", "") or ""),
        scope=str(getattr(args, "scope_desc", "") or ""),
        deliverables=str(getattr(args, "deliverables", "") or "") or None,
        pure_readonly=pure_ro,
        builtin_typename=typename,
    )
    if getattr(args, "json", False):
        print(json.dumps({
            "role": playbook.role,
            "recommended_typename": typename,
            "quota_rate": "1x",
            "skill_ref": playbook.skill_ref,
            "prompt": prompt_text,
            "playbook": playbook.to_dict(),
        }, indent=2))
        return 0

    print(theme.style(f"Turn-0 Dispatch Template: {playbook.role} ({playbook.title})", "ink", bold=True))
    print(f"Recommended TypeName: {typename} (1x standard quota; run_workflow type_name=\"self\")")
    print(f"Skill Reference:      {playbook.skill_ref}")
    print(theme.rule())
    print(prompt_text)
    return 0


def _handle_create(args: argparse.Namespace, target_name: Optional[str], ws_root: Path, cfg_dir: Path) -> int:
    allow_4x = bool(getattr(args, "allow_custom_agent_4x_quota", False))
    if not allow_4x:
        role_hint = getattr(args, "archetype", None) or target_name or "builder"
        try:
            pb = get_role_playbook(role_hint)
            typename = recommend_builtin_typename(role_hint, pure_readonly=bool(getattr(args, "pure_readonly", False)))
            prompt_text = build_role_subagent_prompt(pb.role, task=str(getattr(args, "task", "") or ""), builtin_typename=typename)
        except (KeyError, ValueError):
            pb = get_role_playbook("builder")
            typename = "self"
            prompt_text = build_role_subagent_prompt(pb.role, builtin_typename=typename)
        if getattr(args, "json", False):
            print(json.dumps({
                "deprecated": True,
                "created_md_file": False,
                "quota_warning": (
                    f"Custom .md agents consume 2.6x-4x quota ({UPSTREAM_QUOTA_ISSUE_REF}); "
                    "pass --allow-custom-agent-4x-quota to force .md generation."
                ),
                "recommended_typename": typename,
                "role": pb.role,
                "skill_ref": pb.skill_ref,
                "prompt": prompt_text,
            }, indent=2))
            return 0
        sys.stderr.write(
            theme.badge(
                "WARN",
                f"Deprecated: custom .md agent creation triggers 2.6x-4x quota overhead ({UPSTREAM_QUOTA_ISSUE_REF}).",
                stream=sys.stderr,
            ) + "\n"
        )
        print("Use built-in 1x dispatch instead (pass --allow-custom-agent-4x-quota only if you intentionally need a .md file):\n")
        print(f"Recommended TypeName: {typename} (1x)  |  Skill: {pb.skill_ref}")
        print(theme.rule())
        print(prompt_text)
        return 0

    name = target_name
    if not name and sys.stdin.isatty():
        try:
            name = input("Enter agent name: ").strip()
        except (EOFError, KeyboardInterrupt):
            sys.stderr.write("\nAborted.\n")
            return 1
    if not name:
        sys.stderr.write("Error: Agent name is required for create.\n")
        return 1

    name = name.strip().lower().replace(" ", "_")
    arch_str = getattr(args, "archetype", None) or "executioner"
    try:
        archetype = AgentArchetype.from_string(arch_str)
    except ValueError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 1

    bundle_str = getattr(args, "bundle", None)
    scope = getattr(args, "scope", "project") or "project"
    target_dir = (cfg_dir / "agents") if scope == "global" else (ws_root / ".agents" / "agents")
    model = getattr(args, "model", "inherit") or "inherit"
    ws_ctx = inspect_workspace_context()
    content = scaffold_agent_markdown(
        name=name,
        archetype=archetype,
        bundle=bundle_str,
        model=model,
        workspace_context=ws_ctx,
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    out_path = target_dir / f"{name}.md"
    out_path.write_text(content, encoding="utf-8")

    val_errors = validate_agent_spec(out_path)
    if val_errors:
        for e in val_errors:
            sys.stderr.write(f"Warning: {e}\n")
    sys.stderr.write(
        theme.badge("WARN", f"Created custom .md agent at 2.6x-4x quota risk ({UPSTREAM_QUOTA_ISSUE_REF}).", stream=sys.stderr) + "\n"
    )
    print(theme.badge("PASS", f"Created agent '{name}' ({archetype.value}) at {out_path}"))
    return 0


def _handle_validate(
    args: argparse.Namespace,
    target_name: Optional[str],
    ws_root: Path,
    cfg_dir: Path,
) -> int:
    is_json = bool(getattr(args, "json", False))
    if not target_name or target_name in ("all", "--all"):
        specs = list_agent_specs(DEFAULT_AGENTS_DIR)
        ws_agents_dir = ws_root / ".agents" / "agents"
        if ws_agents_dir.is_dir():
            specs.extend(list_agent_specs(ws_agents_dir))
        all_errors: Dict[str, List[str]] = {}
        for spec in specs:
            if spec.source_file and spec.source_file.is_file():
                errs = validate_agent_spec(spec.source_file)
                if errs:
                    all_errors[spec.source_file.name] = errs

        stale = _audit_stale_agent_files(ws_root, cfg_dir)
        playbooks = list_role_playbooks()
        if is_json:
            print(json.dumps({
                "valid": len(all_errors) == 0,
                "total": len(specs),
                "custom_agent_files": len(specs),
                "playbooks": len(playbooks),
                "quota_mode": "1x-builtin-roles",
                "stale_custom_agents": stale,
                "failed": len(all_errors),
                "errors": all_errors,
            }, indent=2))
            return 1 if all_errors else 0

        if all_errors:
            sys.stderr.write(theme.badge("FAIL", f"{len(all_errors)} agent(s) failed validation:", stream=sys.stderr) + "\n")
            for fname, errs in all_errors.items():
                sys.stderr.write(f"  • {fname}:\n")
                for e in errs:
                    sys.stderr.write(f"    - {e}\n")
            return 1
        if specs:
            print(theme.badge("PASS", f"All {len(specs)} registered agents are valid."))
        else:
            print(theme.badge("PASS", f"0 custom .md agents shipped ({len(playbooks)} 1x Skill/Prompt-Template roles verified)."))
        if stale:
            sys.stderr.write(
                theme.badge(
                    "WARN",
                    f"Found {len(stale)} stale custom .md agent artifact(s) ({UPSTREAM_QUOTA_ISSUE_REF}); run `agyis agents --wipe`.",
                    stream=sys.stderr,
                ) + "\n"
            )
        return 0

    cand = Path(target_name)
    found_file: Optional[Path] = None
    if cand.is_file():
        found_file = cand
    else:
        for check_dir in (ws_root / ".agents" / "agents", DEFAULT_AGENTS_DIR):
            for probe in (check_dir / f"{target_name}.md", check_dir / target_name):
                if probe.is_file():
                    found_file = probe
                    break
            if found_file:
                break
        if not found_file:
            spec = get_agent_spec(target_name)
            if spec and spec.source_file and spec.source_file.is_file():
                found_file = spec.source_file

    if not found_file:
        if is_json:
            print(json.dumps({"valid": False, "target": target_name, "errors": [f"Agent file '{target_name}' not found."]}, indent=2))
        else:
            sys.stderr.write(f"Error: Agent file '{target_name}' not found.\n")
        return 1

    errors = validate_agent_spec(found_file)
    if is_json:
        print(json.dumps({"valid": len(errors) == 0, "agent": found_file.name, "path": str(found_file), "errors": errors}, indent=2))
        return 1 if errors else 0
    if not errors:
        print(theme.badge("PASS", f"Agent '{found_file.name}' is valid."))
        return 0
    sys.stderr.write(theme.badge("FAIL", f"Agent '{found_file.name}' failed validation with {len(errors)} error(s):", stream=sys.stderr) + "\n")
    for err in errors:
        sys.stderr.write(f"  • {err}\n")
    return 1


def _handle_inspect(args: argparse.Namespace, action_or_name: str) -> int:
    try:
        pb = get_role_playbook(action_or_name)
    except (KeyError, ValueError):
        pb = None

    if pb is not None:
        if getattr(args, "json", False):
            print(json.dumps(pb.to_dict(), indent=2))
            return 0
        print(f"Role:              {pb.role}")
        print(f"Title:             {pb.title}")
        print(f"Stage:             {pb.stage}")
        print(f"Built-in TypeName: {pb.default_typename} (1x standard quota)")
        print(f"Skill Ref:         {pb.skill_ref}")
        print(f"Write Contract:    {pb.write_contract}")
        print(f"Execute Contract:  {pb.execute_contract}")
        print(f"Delegation:        {pb.delegation_contract}")
        print(f"Summary:\n  {pb.summary}\n")
        print(theme.rule())
        print(build_role_subagent_prompt(pb.role))
        return 0

    spec = get_agent_spec(action_or_name)
    if not spec:
        sys.stderr.write(f"Error: Role/agent '{action_or_name}' not found.\n")
        return 1
    if getattr(args, "json", False):
        print(json.dumps({
            "name": spec.name,
            "archetype": spec.archetype.value,
            "role": spec.role,
            "description": spec.description,
            "allowed_tools": spec.allowed_tools,
            "source_file": str(spec.source_file) if spec.source_file else None,
        }, indent=2))
        return 0
    print(f"Agent:       {spec.name}")
    print(f"Archetype:   {spec.archetype.value}")
    print(f"Role:        {spec.role}")
    print(f"Description:\n  {spec.description}\n")
    print(theme.rule())
    print(spec.system_prompt)
    return 0


def _handle_list(args: argparse.Namespace, ws_root: Path, cfg_dir: Path) -> int:
    playbooks = list_role_playbooks()
    stale = _audit_stale_agent_files(ws_root, cfg_dir)

    if getattr(args, "json", False):
        if stale:
            sys.stderr.write(
                f"Warning: {len(stale)} stale custom .md agent artifact(s) detected ({UPSTREAM_QUOTA_ISSUE_REF}); run `agyis agents --wipe`.\n"
            )
        print(json.dumps([pb.to_dict() for pb in playbooks], indent=2))
        return 0

    print(theme.style(
        f"Agyis Specialist Subagents / Role Playbooks ({len(playbooks)} registered, 1x standard quota):",
        "ink",
        bold=True,
    ))
    print(theme.rule())
    for pb in playbooks:
        print(f"  • {theme.pad_display(pb.role, 20)} ({pb.stage}) [TypeName={pb.default_typename} | 1x]")
        print(f"    {pb.summary}")
        print(f"    Skill: {pb.skill_ref}  |  Prompt: `agyis agents prompt {pb.role}`")
    if stale:
        print(theme.rule())
        print(theme.badge(
            "WARN",
            f"Detected {len(stale)} stale quota-burning (2.6x-4x) custom .md agent artifact(s) ({UPSTREAM_QUOTA_ISSUE_REF}):",
        ))
        for item in stale[:12]:
            print(f"    - [{item['scope']}] {item['path']}")
        print("  Remediation: run `agyis agents --wipe` to remove custom .md agents cleanly.")
    print()
    return 0


def cmd_agents(args: argparse.Namespace) -> int:
    """Lists, prompts, inspects, validates, wipes, or rehydrates specialist roles."""
    action_or_name = getattr(args, "name", None)
    target_name = getattr(args, "target_name", None)
    ws_arg = getattr(args, "workspace", None)
    ws_root = Path(ws_arg).expanduser().resolve() if (ws_arg and ws_arg is not True) else _get_repo_root()
    cfg_dir = _resolve_config_dir(args)

    if getattr(args, "wipe", False) or action_or_name in ("wipe", "prune"):
        res = _wipe_stale_agent_files(ws_root, cfg_dir, dry_run=bool(getattr(args, "dry_run", False)))
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
            return 0
        count = len(res["removed"]) + len(res["surface_links_removed"])
        label = "Would remove" if res["dry_run"] else "Removed"
        print(theme.badge("PASS", f"{label} {len(res['removed'])} stale custom agent file(s) and {len(res['surface_links_removed'])} surface symlink(s)."))
        for p in res["removed"] + res["surface_links_removed"]:
            print(f"  • {p}")
        if count == 0:
            print("  No stale custom .md agent artifacts found.")
        return 0

    if action_or_name == "rehydrate":
        return _handle_rehydrate(args, target_name)
    if action_or_name == "prompt":
        return _handle_prompt(args, target_name)
    if action_or_name == "create":
        return _handle_create(args, target_name, ws_root, cfg_dir)
    if action_or_name == "validate":
        return _handle_validate(args, target_name, ws_root, cfg_dir)
    if getattr(args, "sync", False):
        target_dir = Path(getattr(args, "target_dir", None) or (ws_root / ".agents" / "agents"))
        ws_pruned = 0
        if not getattr(args, "dry_run", False) and target_dir.is_dir():
            for stale_md in sorted(target_dir.glob("*.md")):
                if stale_md.name in _LEGACY_QUOTA_AGENT_FILES and (stale_md.is_file() or stale_md.is_symlink()):
                    stale_md.unlink()
                    ws_pruned += 1
        print(theme.badge(
            "WARN",
            f"Custom .md agent sync is deprecated ({UPSTREAM_QUOTA_ISSUE_REF}); 0 custom .md agents shipped (pruned {ws_pruned} stale workspace file(s) under {target_dir}). Use `agyis agents prompt <role>`.",
        ))
        return 0
    if action_or_name:
        return _handle_inspect(args, action_or_name)
    return _handle_list(args, ws_root, cfg_dir)
