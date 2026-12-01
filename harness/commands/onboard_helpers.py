# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Onboarding config overrides, git branch/dirty helpers, and option/skill resolvers (ADR-031).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
from typing import Any, Dict, List, Optional, Tuple, Union

from harness.delivery import (
    get_plugin_provided_skills,
    resolve_skills_for_workspace,
)
from harness.skills import (
    ARCHITECTURAL_ROLE_PRESETS,
    LANGUAGE_RUNTIME_PRESETS,
    detect_monorepo_stack,
    is_monorepo,
)


def _resolve_workspace_config_file(target_ws: Path) -> Path:
    """Resolve `.agyis/config.json` (or existing `.psl/config.json` when `.agyis` is absent)."""
    if (target_ws / ".psl").is_dir() and not (target_ws / ".agyis").exists():
        return target_ws / ".psl" / "config.json"
    return target_ws / ".agyis" / "config.json"


def load_workspace_config_overrides(
    ws: Path,
    subproject_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Read persisted workspace overrides (`stack`, `role`, `rea`) from `.agyis/.psl` config."""
    candidates: List[Path] = []
    roots = [subproject_path, ws] if subproject_path is not None else [ws]
    for base in roots:
        for rel in (".agyis/config.json", ".psl/config.json"):
            cand = base / rel
            if cand not in candidates:
                candidates.append(cand)
    for cfg_path in candidates:
        if not cfg_path.is_file():
            continue
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        if isinstance(data, dict):
            return data
    return {}


def persist_workspace_config(
    target_ws: Path,
    *,
    stack: Optional[str] = None,
    role: Optional[str] = None,
    dry_run: bool = False,
) -> Tuple[bool, Path]:
    """Persist explicit `stack` and/or `role` overrides into `.agyis/config.json` preserving existing keys."""
    cfg_file = _resolve_workspace_config_file(target_ws)
    clean_stack = stack.strip() if isinstance(stack, str) and stack.strip() else None
    clean_role = role.strip() if isinstance(role, str) and role.strip() else None
    if not clean_stack and not clean_role:
        return False, cfg_file

    ws_cfg: Dict[str, Any] = {}
    if cfg_file.is_file():
        try:
            parsed = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                ws_cfg = parsed
        except (OSError, json.JSONDecodeError, ValueError):
            ws_cfg = {}

    updated = dict(ws_cfg)
    if clean_stack:
        updated["stack"] = clean_stack
    if clean_role:
        updated["role"] = clean_role

    if updated == ws_cfg:
        return False, cfg_file
    if dry_run:
        return False, cfg_file

    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    cfg_file.write_text(json.dumps(updated, indent=2) + "\n", encoding="utf-8")
    return True, cfg_file


def resolve_workspace_rea_enabled(
    ws: Path,
    subproject_path: Path,
    rea: bool = False,
    experimental_rea: bool = False,
) -> bool:
    """Resolve REA activation from CLI flags or existing .agyis/.psl config.json."""
    if rea or experimental_rea:
        return True

    data = load_workspace_config_overrides(ws, subproject_path)
    return bool(data.get("rea") or data.get("experimental_rea"))


_HARNESS_MANAGED_PREFIXES = (
    ".agents/rules/",
    ".agents/skills/",
    ".agents/ledger/",
    ".agents/artifacts/",
    ".agents/archive/",
    ".agyis/",
    ".psl/",
)
_HARNESS_MANAGED_DIRS = frozenset(p.rstrip("/") for p in _HARNESS_MANAGED_PREFIXES)


def is_harness_managed_path(rel_path: str, subproject: Optional[str] = None) -> bool:
    """Return True when a relative path is managed by Agyis onboarding."""
    norm = rel_path.strip().replace("\\", "/").removeprefix("./").rstrip("/")
    if subproject:
        sub_clean = subproject.strip().strip("/").replace("\\", "/")
        if norm.startswith(f"{sub_clean}/"):
            norm = norm[len(sub_clean) + 1 :].rstrip("/")
        elif norm == sub_clean:
            return False
    return norm == "AGENTS.md" or norm.startswith(_HARNESS_MANAGED_PREFIXES) or norm in _HARNESS_MANAGED_DIRS


def filter_non_harness_untracked(
    ws: Path,
    untracked_files: List[str],
    subproject: Optional[str] = None,
) -> List[str]:
    """Filter harness-managed untracked entries (including collapsed `.agents/` directories)."""
    non_harness: List[str] = []
    agents_dir_rel = f"{subproject.strip().strip('/')}/.agents" if subproject else ".agents"
    for raw in untracked_files:
        norm = raw.strip().replace("\\", "/").removeprefix("./").rstrip("/")
        if is_harness_managed_path(raw, subproject):
            continue
        if norm == agents_dir_rel and (ws / norm).is_dir():
            files = [p for p in (ws / norm).rglob("*") if p.is_file()]
            if all(is_harness_managed_path(p.relative_to(ws).as_posix(), subproject) for p in files):
                continue
        non_harness.append(raw)
    return non_harness


def resolve_explicit_base_branch(ws: Path, base_branch: str) -> Optional[str]:
    """Resolve explicit `--base-branch` against local branch or `origin/<branch>`."""
    for candidate in (base_branch, f"origin/{base_branch}"):
        proc = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{candidate}^{{commit}}"],
            cwd=ws,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0:
            return candidate
    return None


def checkout_onboarding_branch(ws: Path, branch_name: str, start_point: str) -> Optional[str]:
    """Checkout existing `branch_name` or create it from `start_point`. Returns error string or None."""
    exists_proc = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch_name}"],
        cwd=ws,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=10,
        check=False,
    )
    if exists_proc.returncode == 0:
        cmd = ["git", "checkout", branch_name]
    else:
        cmd = ["git", "checkout", "-b", branch_name]
        if start_point == "HEAD":
            head_proc = subprocess.run(
                ["git", "rev-parse", "--verify", "--quiet", "HEAD"],
                cwd=ws,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
            if head_proc.returncode == 0:
                cmd.append(start_point)
        elif start_point:
            cmd.append(start_point)
    proc = subprocess.run(
        cmd,
        cwd=ws,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=10,
        check=False,
    )
    if proc.returncode != 0:
        return (proc.stderr or proc.stdout or "git checkout failed").strip()
    return None


def record_pre_onboard_safety_patch(ws: Path) -> Optional[str]:
    """Capture tracked uncommitted diff into `.agents/artifacts/pre_onboard_safety.patch`; omit if empty."""
    patch_file = ws / ".agents" / "artifacts" / "pre_onboard_safety.patch"
    compat_patch_file = ws / ".agents" / "artifacts" / "wip-safety-pre-onboard.patch"
    diff_proc = subprocess.run(
        ["git", "diff", "HEAD"], cwd=ws, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15, check=False,
    )
    diff_content = diff_proc.stdout
    if diff_proc.returncode != 0 or not diff_content:
        diff_proc2 = subprocess.run(
            ["git", "diff"], cwd=ws, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15, check=False,
        )
        diff_content = diff_proc2.stdout
    if not diff_content.strip():
        return None
    patch_file.parent.mkdir(parents=True, exist_ok=True)
    patch_file.write_text(diff_content, encoding="utf-8")
    try:
        if compat_patch_file.is_symlink() or compat_patch_file.exists():
            compat_patch_file.unlink()
        compat_patch_file.symlink_to(patch_file.name)
    except (OSError, NotImplementedError):
        compat_patch_file.write_text(diff_content, encoding="utf-8")
    return str(patch_file)


def collect_global_shadowed_skills(config_dir_path: Path) -> set[str]:
    """Return normalized skill names provided by global plugins or standalone config_dir/skills."""
    shadowed = {
        s.strip().lower().replace("_", "-")
        for s in get_plugin_provided_skills(config_dir_path)
    }
    standalone_dir = config_dir_path / "skills"
    if standalone_dir.is_dir():
        try:
            for item in standalone_dir.iterdir():
                if item.is_dir() and not item.name.startswith("."):
                    if (item / "SKILL.md").is_file() or any(item.glob("*.md")):
                        shadowed.add(item.name.strip().lower().replace("_", "-"))
        except OSError:
            pass
    return shadowed


def parse_onboard_options(
    workspace: Union[Path, str, argparse.Namespace],
    *,
    lang: Optional[str],
    role: Optional[str],
    subproject: Optional[str],
    skills: Optional[Union[str, List[str]]],
    prune_legacy: bool,
    no_prune: bool,
    allow_dirty: bool,
    create_branch: Optional[Union[str, bool]],
    purge_caches: bool,
    no_cache_purge: bool,
    dry_run: bool,
    json_output: bool,
    open_pr: bool,
    upstream_remote: Optional[str],
    base_branch: Optional[str],
    config_dir: Optional[Union[Path, str]],
    verify: bool,
    no_verify: bool,
    commit: bool,
    rea: bool,
    experimental_rea: bool,
    ensure_project: bool,
    update_project: bool,
    diagnose: bool,
    report: bool,
    visibility: Optional[str],
    mre: bool,
    submit_issue: bool,
    issue_title: Optional[str],
    target_repo: str,
    last_failure_trace: Optional[str],
    widget: bool,
    surface: Optional[str],
    artifact_dir: Optional[Union[Path, str]],
    refresh: bool,
    default_target_repo: str,
) -> Dict[str, Any]:
    """Normalize `argparse.Namespace` or keyword arguments into a clean onboarding options dict."""
    if isinstance(workspace, argparse.Namespace):
        args = workspace
        raw_path = getattr(args, "path", None) or getattr(args, "workspace", None) or Path.cwd()
        target_path = Path(raw_path)
        lang = getattr(args, "lang", None) or getattr(args, "stack", None)
        role = getattr(args, "role", None)
        subproject = getattr(args, "subproject", None)
        skills_arg = getattr(args, "skills", None)
        if isinstance(skills_arg, str):
            skills_list: Optional[List[str]] = [s.strip() for s in skills_arg.split(",") if s.strip()]
        elif isinstance(skills_arg, (list, tuple, set)):
            skills_list = list(skills_arg)
        else:
            skills_list = None
        no_prune = bool(getattr(args, "no_prune", False))
        prune_legacy = bool(getattr(args, "prune_legacy", True) or getattr(args, "clean_agent_dir", False))
        effective_prune = False if no_prune else prune_legacy
        allow_dirty = bool(getattr(args, "allow_dirty", False))
        create_branch = getattr(args, "create_branch", None)
        no_cache_purge = bool(getattr(args, "no_cache_purge", False))
        purge_caches = bool(getattr(args, "purge_caches", True))
        effective_purge_caches = False if no_cache_purge else purge_caches
        dry_run = bool(getattr(args, "dry_run", False))
        json_output = bool(getattr(args, "json", False))
        open_pr = bool(getattr(args, "pr", False) or getattr(args, "open_pr", False) or getattr(args, "create_pr", False))
        upstream_remote = getattr(args, "upstream_remote", None)
        base_branch = getattr(args, "base_branch", None)
        config_dir = getattr(args, "config_dir", None)
        verify = bool(getattr(args, "verify", False))
        no_verify = bool(getattr(args, "no_verify", False))
        commit = bool(getattr(args, "commit", False))
        rea = bool(getattr(args, "rea", False))
        experimental_rea = bool(getattr(args, "experimental_rea", False))
        update_project = bool(getattr(args, "update_project", False))
        ensure_project = bool(getattr(args, "ensure_project", False)) or update_project
        diagnose = bool(getattr(args, "diagnose", False))
        report = bool(getattr(args, "report", False))
        visibility = getattr(args, "visibility", None)
        mre = bool(getattr(args, "mre", False))
        submit_issue = bool(getattr(args, "submit_issue", False))
        issue_title = getattr(args, "issue_title", None)
        target_repo = getattr(args, "target_repo", default_target_repo) or default_target_repo
        last_failure_trace = getattr(args, "last_failure_trace", None)
        widget = bool(getattr(args, "widget", False))
        surface = getattr(args, "surface", None)
        artifact_dir = getattr(args, "artifact_dir", None)
        refresh = bool(getattr(args, "refresh", False) or getattr(args, "maintenance", False))
    else:
        target_path = Path(workspace)
        if isinstance(skills, str):
            skills_list = [s.strip() for s in skills.split(",") if s.strip()]
        elif isinstance(skills, (list, tuple, set)):
            skills_list = list(skills)
        else:
            skills_list = None
        effective_prune = False if no_prune else prune_legacy
        allow_dirty = bool(allow_dirty)
        effective_purge_caches = False if no_cache_purge else purge_caches
        ensure_project = bool(ensure_project or update_project)
        refresh = bool(refresh)

    return {
        "target_path": target_path, "lang": lang, "role": role, "subproject": subproject,
        "skills": skills_list, "effective_prune": effective_prune, "allow_dirty": allow_dirty,
        "create_branch": create_branch, "effective_purge_caches": effective_purge_caches,
        "dry_run": dry_run, "json_output": json_output, "open_pr": open_pr,
        "upstream_remote": upstream_remote, "base_branch": base_branch, "config_dir": config_dir,
        "verify": verify, "no_verify": no_verify, "commit": commit, "rea": rea,
        "experimental_rea": experimental_rea, "ensure_project": ensure_project,
        "update_project": update_project, "diagnose": diagnose, "report": report,
        "visibility": visibility, "mre": mre, "submit_issue": submit_issue,
        "issue_title": issue_title, "target_repo": target_repo,
        "last_failure_trace": last_failure_trace, "widget": widget, "surface": surface,
        "artifact_dir": artifact_dir, "refresh": refresh,
    }


def select_workspace_skills(
    ws: Path,
    subproject_path: Path,
    *,
    skills: Optional[List[str]],
    subproject: Optional[str],
    override_stack: Optional[str],
    override_role: Optional[str],
    role_suppressed: bool,
    effective_stack: str,
    detected_stacks: List[str],
) -> List[str]:
    """Resolve target skill list from explicit `--skills`, monorepo presets, or workspace probes."""
    if skills is not None:
        return list(skills)

    skills_list: List[str] = []
    if is_monorepo(ws) and not subproject and not override_stack and not override_role:
        mono_langs, mono_roles = detect_monorepo_stack(ws)
        s_set: set[str] = set()
        for lang_key in mono_langs:
            if lang_key in LANGUAGE_RUNTIME_PRESETS:
                s_set.update(LANGUAGE_RUNTIME_PRESETS[lang_key])
        if not role_suppressed:
            for role_key in mono_roles:
                if role_key in ARCHITECTURAL_ROLE_PRESETS:
                    s_set.update(ARCHITECTURAL_ROLE_PRESETS[role_key])
        if s_set:
            skills_list = sorted(s_set)

    if not skills_list:
        skills_stack = effective_stack if role_suppressed else (override_stack or "auto")
        if role_suppressed and skills_stack.lower() == "auto":
            skills_stack = ",".join(detected_stacks) if detected_stacks else "generic"
        skills_list = resolve_skills_for_workspace(
            workspace_dir=subproject_path,
            stack=skills_stack,
            role=override_role,
        )
    return skills_list
