# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Unified workspace onboarding CLI command (ADR-014, ADR-031).
Coordinates topology probing, harmonization, skill provisioning, and PR delivery.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Union

from harness.commands.onboard_gates import (
    checkout_onboarding_branch,
    collect_global_shadowed_skills,
    collect_onboard_readiness_warnings,
    commit_onboarded_files,
    filter_non_harness_untracked,
    load_workspace_config_overrides,
    persist_workspace_config,
    record_pre_onboard_safety_patch,
    resolve_explicit_base_branch,
    resolve_workspace_rea_enabled,
    run_onboard_test_manifest_sync,
    run_onboard_verification,
)
from harness.commands.onboard_helpers import (
    is_harness_managed_path,
    parse_onboard_options,
    select_workspace_skills,
)
from harness.commands.onboard_steps import (
    commit_and_open_pr,
    install_and_harmonize_workspace,
    prepare_onboard_git_context,
    resolve_subproject_and_runtime,
    verify_and_register_workspace,
)
from harness.commands.onboard_summary import (
    emit_onboard_error as _emit_onboard_error,
    emit_onboard_result,
    handle_diagnose_or_report as _handle_diagnose_or_report,
)
from harness.delivery.onboard_report import DEFAULT_TARGET_REPO
from harness.runtime.engine_checks import check_package_engines
from harness.runtime.healing import provision_workspace_rea

from harness.delivery import (
    GitTopologyProbe,
    configure_git_exclude,
    create_pull_request,
    enforce_single_source_rules,
    enforce_single_source_skills,
    ensure_project_registered,
    install_workspace,
    purge_build_caches,
    verify_zero_git_pollution,
)
from harness.harmonize.workspace import harmonize_workspace
from harness.skills import (
    detect_workspace_role,
    detect_workspace_stacks,
)

_logger = logging.getLogger(__name__)

from harness.utils import theme


def _find_existing_open_pr(
    ws: Path,
    head_branch: str,
    target_repo: Optional[str],
    *,
    fork_owner: Optional[str] = None,
    requires_fork: bool = False,
) -> Optional[tuple[int, str]]:
    """Query `gh pr list --head <branch> --state open --json url,number` and return first open PR."""
    effective_head = head_branch
    if requires_fork and fork_owner and ":" not in head_branch:
        effective_head = f"{fork_owner}:{head_branch}"
    cmd = ["gh", "pr", "list", "--head", effective_head, "--state", "open", "--json", "url,number"]
    if target_repo:
        cmd.extend(["--repo", target_repo])
    try:
        proc = subprocess.run(
            cmd,
            cwd=ws,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        parsed = json.loads(proc.stdout)
        if isinstance(parsed, list) and parsed:
            first = parsed[0]
            if isinstance(first, dict) and first.get("url"):
                return int(first.get("number") or 0), str(first["url"]).strip()
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, ValueError, TypeError):
        return None
    return None


def _ensure_turbo_cache_excluded(exclude_file: Path, subproject: Optional[str] = None) -> None:
    """Ensure `.turbo/cache/` patterns are excluded in `.git/info/exclude` without touching tracked `.turbo/` files."""
    if not exclude_file.exists():
        return
    patterns = [".turbo/cache/", "**/.turbo/cache/"]
    if subproject:
        sub_clean = subproject.strip().strip("/").replace("\\", "/")
        if sub_clean:
            patterns.append(f"{sub_clean}/.turbo/cache/")
    existing = {line.strip() for line in exclude_file.read_text(encoding="utf-8", errors="replace").splitlines()}
    missing = [p for p in patterns if p not in existing]
    if missing:
        with open(exclude_file, "a", encoding="utf-8") as fh:
            for pat in missing:
                fh.write(f"{pat}\n")


def _collect_scoped_runtime_path_hints(
    ws: Path,
    subproject_path: Path,
    engine_check: Dict[str, Any],
) -> List[str]:
    """Collect non-invasive scoped runtime path hints (`nvm`, `corepack`, `.venv`) for diagnostics."""
    hints: List[str] = []
    eng_status = str(engine_check.get("status") or "").upper()
    pm_str = engine_check.get("package_manager")
    has_nvm_cfg = any((d / name).is_file() for d in (subproject_path, ws) for name in (".nvmrc", ".node-version"))
    nvm_dir = Path(os.environ.get("NVM_DIR") or (Path.home() / ".nvm")).expanduser()
    if has_nvm_cfg or (eng_status in ("WARNING", "ERROR") and (nvm_dir / "versions" / "node").is_dir()):
        hints.append("nvm scope: run 'nvm use' (or prepend ~/.nvm/versions/node/<ver>/bin to PATH) for scoped Node.")
    if pm_str and (eng_status in ("WARNING", "ERROR") or shutil.which("corepack")):
        hints.append(f"corepack scope: run 'corepack enable' or 'corepack prepare {pm_str} --activate'.")
    active_venv = os.environ.get("VIRTUAL_ENV", "").strip()
    for base in (subproject_path, ws):
        for vname in (".venv", "venv"):
            vdir = base / vname
            if (vdir / "bin" / "python").is_file() or (vdir / "Scripts" / "python.exe").is_file():
                try:
                    is_active = bool(active_venv and Path(active_venv).resolve() == vdir.resolve())
                except OSError:
                    is_active = False
                if not is_active:
                    rel_v = vdir.relative_to(ws).as_posix() if vdir.is_relative_to(ws) else str(vdir)
                    hints.append(f"venv scope: activate '{rel_v}' via 'source {rel_v}/bin/activate' or prefix PATH with '{rel_v}/bin'.")
                return hints
    return hints


def _rollback_clean_onboard_mutations(
    ws: Path,
    subproject_path: Path,
    *,
    subproject: Optional[str],
    pre_manifest_existed: bool,
    pre_manifest_bytes: Optional[bytes],
) -> List[str]:
    """Fail-closed rollback of managed files touched during onboarding back to HEAD on clean trees."""
    rolled_back: List[str] = []
    st = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=ws, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10, check=False,
    )
    if st.returncode == 0:
        tracked_mods: List[str] = []
        staged_mods: List[str] = []
        untracked_mods: List[str] = []
        for raw_line in st.stdout.splitlines():
            if len(raw_line) < 4:
                continue
            xy, rel = raw_line[:2], raw_line[3:].strip().strip('"')
            if " -> " in rel:
                rel = rel.split(" -> ", 1)[1].strip('"')
            norm = rel.replace("\\", "/").removeprefix("./").rstrip("/")
            if not (is_harness_managed_path(rel, subproject) or norm == ".agent" or norm.startswith(".agent/")):
                continue
            if xy == "??":
                untracked_mods.append(rel)
            else:
                if xy[0] not in (" ", "?"):
                    staged_mods.append(rel)
                tracked_mods.append(rel)

        if staged_mods:
            subprocess.run(["git", "reset", "-q", "HEAD", "--", *staged_mods], cwd=ws, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        if tracked_mods:
            subprocess.run(["git", "checkout", "--", *tracked_mods], cwd=ws, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            rolled_back.extend(tracked_mods)
        for rel in untracked_mods:
            cand = (ws / rel).resolve()
            if not cand.is_relative_to(ws) or cand == ws:
                continue
            try:
                if cand.is_symlink() or cand.is_file():
                    cand.unlink()
                elif cand.is_dir():
                    shutil.rmtree(cand)
                rolled_back.append(rel)
                cur = cand.parent
                while cur != ws and cur.is_relative_to(ws):
                    if cur.is_dir() and not any(cur.iterdir()):
                        cur.rmdir()
                        cur = cur.parent
                    else:
                        break
            except OSError:
                pass

    manifest_file = subproject_path / ".agyis" / "test_manifest.json"
    try:
        if pre_manifest_existed and pre_manifest_bytes is not None:
            manifest_file.parent.mkdir(parents=True, exist_ok=True)
            manifest_file.write_bytes(pre_manifest_bytes)
        elif not pre_manifest_existed and manifest_file.is_file():
            manifest_file.unlink()
            if manifest_file.parent.is_dir() and not any(manifest_file.parent.iterdir()):
                manifest_file.parent.rmdir()
    except OSError:
        pass
    return sorted(set(rolled_back))


def cmd_onboard(
    workspace: Union[Path, str, argparse.Namespace] = Path.cwd(),
    lang: Optional[str] = None,
    role: Optional[str] = None,
    subproject: Optional[str] = None,
    skills: Optional[Union[str, List[str]]] = None,
    prune_legacy: bool = True,
    no_prune: bool = False,
    allow_dirty: bool = False,
    create_branch: Optional[Union[str, bool]] = None,
    purge_caches: bool = True,
    no_cache_purge: bool = False,
    dry_run: bool = False,
    json_output: bool = False,
    open_pr: bool = False,
    upstream_remote: Optional[str] = None,
    base_branch: Optional[str] = None,
    config_dir: Optional[Union[Path, str]] = None,
    verify: bool = False,
    no_verify: bool = False,
    commit: bool = False,
    rea: bool = False,
    ensure_project: bool = False,
    update_project: bool = False,
    diagnose: bool = False,
    report: bool = False,
    visibility: Optional[str] = None,
    mre: bool = False,
    submit_issue: bool = False,
    issue_title: Optional[str] = None,
    target_repo: str = DEFAULT_TARGET_REPO,
    last_failure_trace: Optional[str] = None,
    widget: bool = False,
    surface: Optional[str] = None,
    artifact_dir: Optional[Union[Path, str]] = None,
    refresh: bool = False,
    remote_agent: bool = False,
    emit_4b_hooks: bool = False,
) -> int:
    """
    Onboards a repository to the Agyis harness runtime.

    Probes git remote topology, runs legacy harmonization and pruning,
    provisions decoupled stack & role modular skills, configures exclusions,
    and optionally opens a GitHub Pull Request against the active base branch.
    """
    if remote_agent or (isinstance(workspace, argparse.Namespace) and getattr(workspace, "remote_agent", False)):
        from harness.commands.onboard_remote import cmd_onboard_remote

        return cmd_onboard_remote(
            workspace,
            emit_4b_hooks=emit_4b_hooks,
            dry_run=dry_run,
            json_output=json_output,
        )
    opts = parse_onboard_options(
        workspace,
        lang=lang, role=role, subproject=subproject, skills=skills,
        prune_legacy=prune_legacy, no_prune=no_prune, allow_dirty=allow_dirty,
        create_branch=create_branch, purge_caches=purge_caches, no_cache_purge=no_cache_purge,
        dry_run=dry_run, json_output=json_output, open_pr=open_pr,
        upstream_remote=upstream_remote, base_branch=base_branch, config_dir=config_dir,
        verify=verify, no_verify=no_verify, commit=commit, rea=rea,
        ensure_project=ensure_project,
        update_project=update_project, diagnose=diagnose, report=report,
        visibility=visibility, mre=mre, submit_issue=submit_issue, issue_title=issue_title,
        target_repo=target_repo, last_failure_trace=last_failure_trace,
        widget=widget, surface=surface, artifact_dir=artifact_dir, refresh=refresh,
        default_target_repo=DEFAULT_TARGET_REPO,
    )
    ws = opts["target_path"].resolve()
    json_output = opts["json_output"]
    if not ws.exists() or not ws.is_dir():
        return _emit_onboard_error(f"Workspace directory does not exist: {ws}", ws, json_output)

    if opts["diagnose"] or opts["report"] or opts["submit_issue"]:
        return _handle_diagnose_or_report(
            ws, subproject=opts["subproject"], config_dir=opts["config_dir"],
            upstream_remote=opts["upstream_remote"], diagnose=opts["diagnose"],
            report=opts["report"], visibility=opts["visibility"], mre=opts["mre"],
            submit_issue=opts["submit_issue"], issue_title=opts["issue_title"],
            target_repo=opts["target_repo"], last_failure_trace=opts["last_failure_trace"],
            widget=opts["widget"], surface=opts["surface"],
            artifact_dir=opts["artifact_dir"], json_output=json_output,
        )

    onboard_mod = sys.modules[__name__]
    git_res = prepare_onboard_git_context(ws, opts, onboard_mod)
    if isinstance(git_res, int):
        return git_res
    topology, _resolved_base_ref, git_ctx = git_res

    runtime_ctx = resolve_subproject_and_runtime(ws, topology, opts, onboard_mod)
    if isinstance(runtime_ctx, int):
        return runtime_ctx

    install_ctx = install_and_harmonize_workspace(ws, opts, runtime_ctx, git_ctx, onboard_mod)
    if isinstance(install_ctx, int):
        return install_ctx

    verify_res = verify_and_register_workspace(ws, topology, opts, runtime_ctx, install_ctx, onboard_mod)
    if isinstance(verify_res, int):
        return verify_res
    verification_res, project_registry_res = verify_res

    pr_ctx = commit_and_open_pr(ws, topology, opts, runtime_ctx, install_ctx, onboard_mod)
    if isinstance(pr_ctx, int):
        return pr_ctx

    harm_res = install_ctx["harm_res"]
    install_res = install_ctx["install_res"]
    polluting_files = verify_zero_git_pollution(ws)
    refresh_changed = bool(
        harm_res.modified
        or (install_res and install_res.skills_installed)
        or install_ctx["pruned_skills"]
        or (install_ctx["rule_dedup_res"] or {}).get("pruned_files")
        or install_ctx["rea_provisioned"]
        or install_ctx["config_changed"]
        or (install_ctx["test_manifest_info"] and not install_ctx["test_manifest_info"].get("unchanged"))
        or runtime_ctx["purged_caches"]
        or pr_ctx["commit_created"]
        or git_ctx["switched_branch"]
    )

    return emit_onboard_result(
        ws=ws, subproject_path=runtime_ctx["subproject_path"], subproject=opts["subproject"],
        dry_run=opts["dry_run"], refresh=opts["refresh"], refresh_changed=refresh_changed,
        json_output=json_output, widget=opts["widget"], surface=opts["surface"],
        artifact_dir=opts["artifact_dir"], effective_stack=install_ctx["effective_stack"],
        effective_role=install_ctx["effective_role"], rea_enabled=runtime_ctx["rea_enabled"],
        topology=topology, harm_res=harm_res, skills_list=install_ctx["skills_list"],
        pruned_skills=install_ctx["pruned_skills"], global_skill_count=install_ctx["global_skill_count"],
        purged_caches=runtime_ctx["purged_caches"], skipped_caches=runtime_ctx["skipped_caches"],
        safety_patch_path=git_ctx["safety_patch_path"], untracked_warning=git_ctx["untracked_warning"],
        created_branch_name=git_ctx["created_branch_name"], planned_branch_name=git_ctx["planned_branch_name"],
        switched_branch=git_ctx["switched_branch"], db_check=install_ctx["db_check"],
        engine_check=runtime_ctx["engine_check"], readiness_warnings=install_ctx["readiness_warnings"],
        test_manifest_info=install_ctx["test_manifest_info"], project_registry_res=project_registry_res,
        verification_res=verification_res, commit_created=pr_ctx["commit_created"],
        commit_sha=pr_ctx["commit_sha"], commit=opts["commit"], open_pr=opts["open_pr"],
        pr_created=pr_ctx["pr_created"], pr_reused=pr_ctx["pr_reused"],
        pr_url=pr_ctx["pr_url"], pr_msg=pr_ctx["pr_msg"], polluting_files=polluting_files,
        effective_prune=opts["effective_prune"],
    )


__all__ = ["_emit_onboard_error", "_find_existing_open_pr", "_handle_diagnose_or_report", "cmd_onboard"]
