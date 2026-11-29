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
import subprocess
import sys
from typing import Any, Dict, List, Optional, Union

from harness.commands.onboard_gates import (
    commit_onboarded_files,
    resolve_workspace_rea_enabled,
    run_onboard_test_manifest_sync,
    run_onboard_verification,
)
from harness.delivery.onboard_report import (
    DEFAULT_TARGET_REPO,
    run_onboard_diagnostic_pipeline,
)
from harness.runtime.engine_checks import check_package_engines
from harness.runtime.healing import provision_workspace_rea
from harness.ux.onboard_widget import build_onboard_widget_data, emit_onboard_widget

from harness.delivery import (
    GitTopology,
    GitTopologyProbe,
    RemoteInfo,
    configure_git_exclude,
    create_pull_request,
    enforce_single_source_rules,
    enforce_single_source_skills,
    ensure_project_registered,
    get_plugin_provided_skills,
    harmonize_workspace,
    install_workspace,
    purge_build_caches,
    resolve_skills_for_workspace,
    verify_zero_git_pollution,
)
from harness.skills import (
    ARCHITECTURAL_ROLE_PRESETS,
    LANGUAGE_RUNTIME_PRESETS,
    detect_monorepo_stack,
    detect_workspace_role,
    detect_workspace_stack,
    detect_workspace_stacks,
    is_monorepo,
)

_logger = logging.getLogger(__name__)

from harness.utils import theme


def _handle_diagnose_or_report(
    ws: Path,
    *,
    subproject: Optional[str],
    config_dir: Optional[Union[Path, str]],
    upstream_remote: Optional[str],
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
    json_output: bool,
) -> int:
    """Thinly dispatch `--diagnose`, `--report`, and `--submit-issue`."""
    cfg_path = Path(config_dir).expanduser().resolve() if config_dir else None
    exit_code, payload = run_onboard_diagnostic_pipeline(
        ws, subproject=subproject, config_dir=cfg_path, upstream_remote=upstream_remote,
        diagnose=diagnose, report=report, visibility=visibility, mre=mre,
        submit_issue=submit_issue, issue_title=issue_title, target_repo=target_repo,
        last_failure_trace=last_failure_trace,
    )
    is_report_mode = bool(report or submit_issue)
    rendered_widget: Optional[Dict[str, Any]] = None
    if widget:
        view_data = build_onboard_widget_data(
            mode="report" if is_report_mode else "diagnose", workspace=ws,
            report=payload if is_report_mode else None, diagnostics=payload.get("diagnostics"),
        )
        rendered_widget = emit_onboard_widget(
            view_data, surface=surface, artifact_dir=artifact_dir, write_output=not json_output,
        )
        payload["widget"] = rendered_widget

    if json_output:
        print(json.dumps(payload, indent=2))
        return exit_code
    if rendered_widget is not None:
        return exit_code
    if is_report_mode:
        if payload.get("blocked"):
            sys.stderr.write(theme.badge("FAIL", str(payload.get("error")), stream=sys.stderr) + "\n")
            return 1
        cnt, sub = payload["counters"], payload["submission"]
        print(theme.badge("PASS", f"Onboarding Report [{payload['visibility_badge']}]: {payload['target_repo']}"))
        print(
            f"  • Shield Counters: secrets={cnt['secrets_redacted']}, paths={cnt['paths_anonymized']}, "
            f"blocked={cnt['blocked_refs']}, private_ids={cnt['private_identifiers_scrubbed']}"
        )
        if payload.get("cross_link_line"):
            print(f"  • Cross-Link: {payload['cross_link_line']}")
        if sub.get("submitted") and sub.get("issue_url"):
            print(f"  • Issue Created: {sub['issue_url']}")
        elif not sub.get("success"):
            sys.stderr.write(theme.badge("FAIL", str(sub.get("error")), stream=sys.stderr) + "\n")
        else:
            print(f"  • Dry-Run Command: {payload['gh_command_str']}")
        return exit_code

    diag = payload["diagnostics"]
    topo, doc = diag.get("topology") or {}, diag.get("doctor_checks") or {}
    print(theme.badge("PASS", f"Onboarding Diagnostics: {ws}"))
    print(f"  • Harness / Python: {diag['agyis_version']} / {diag['python_runtime']['version']}")
    print(f"  • Visibility (fail-closed): {payload['visibility']} ({payload['visibility_info']['source']})")
    print(f"  • Branch / Slug: {topo.get('current_branch') or '-'} / {topo.get('repo_slug') or 'local'}")
    print(
        f"  • Doctor: engines={(doc.get('engine_checks') or {}).get('status')} | "
        f"dup_skills={(doc.get('duplicate_skills') or {}).get('status')} | "
        f"hooks={(doc.get('hooks_health') or {}).get('status')}"
    )
    return 0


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
    experimental_rea: bool = False,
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
) -> int:
    """
    Onboards a repository to the Agyis harness runtime.

    Probes git remote topology, runs legacy harmonization and pruning,
    provisions decoupled stack & role modular skills, configures exclusions,
    and optionally opens a GitHub Pull Request against the active base branch.
    """
    if isinstance(workspace, argparse.Namespace):
        args = workspace
        raw_path = getattr(args, "path", None) or getattr(args, "workspace", None) or Path.cwd()
        target_path = Path(raw_path)
        lang = getattr(args, "lang", None) or getattr(args, "stack", None)
        role = getattr(args, "role", None)
        subproject = getattr(args, "subproject", None)
        skills_arg = getattr(args, "skills", None)
        if isinstance(skills_arg, str):
            skills = [s.strip() for s in skills_arg.split(",") if s.strip()]
        elif isinstance(skills_arg, (list, tuple, set)):
            skills = list(skills_arg)
        else:
            skills = None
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
        target_repo = getattr(args, "target_repo", DEFAULT_TARGET_REPO) or DEFAULT_TARGET_REPO
        widget = bool(getattr(args, "widget", False))
        surface = getattr(args, "surface", None)
        artifact_dir = getattr(args, "artifact_dir", None)
    else:
        target_path = Path(workspace)
        if isinstance(skills, str):
            skills = [s.strip() for s in skills.split(",") if s.strip()]
        elif isinstance(skills, (list, tuple, set)):
            skills = list(skills)
        effective_prune = False if no_prune else prune_legacy
        allow_dirty = bool(allow_dirty)
        effective_purge_caches = False if no_cache_purge else purge_caches
        ensure_project = bool(ensure_project or update_project)

    ws = target_path.resolve()
    if not ws.exists() or not ws.is_dir():
        err_msg = f"Workspace directory does not exist: {ws}"
        if json_output:
            print(json.dumps({"success": False, "error": err_msg, "workspace": str(ws)}, indent=2))
        else:
            sys.stderr.write(theme.badge("FAIL", f"Error: {err_msg}", stream=sys.stderr) + "\n")
        return 1

    if diagnose or report or submit_issue:
        return _handle_diagnose_or_report(
            ws, subproject=subproject, config_dir=config_dir, upstream_remote=upstream_remote,
            diagnose=diagnose, report=report, visibility=visibility, mre=mre,
            submit_issue=submit_issue, issue_title=issue_title, target_repo=target_repo,
            last_failure_trace=last_failure_trace, widget=widget, surface=surface,
            artifact_dir=artifact_dir, json_output=json_output,
        )

    # 1. Probe git topology
    try:
        topology = GitTopologyProbe.probe(ws, upstream_remote=upstream_remote, dry_run=dry_run)
    except Exception as exc:
        if json_output:
            print(json.dumps({"success": False, "error": str(exc), "workspace": str(ws)}, indent=2))
        else:
            sys.stderr.write(theme.badge("FAIL", f"Error: {exc}", stream=sys.stderr) + "\n")
        return 1

    if base_branch:
        topology.pr_base_branch = base_branch
        topology.active_base_branch = base_branch

    # 2. Self-referential harness host check
    if topology.is_harness_host:
        msg = "Notice: Workspace is the Agyis harness host repository. Skipping self-referential onboarding."
        if json_output:
            print(json.dumps({
                "success": True,
                "workspace": str(ws),
                "is_harness_host": True,
                "message": msg,
                "topology": topology.to_dict(),
            }, indent=2))
        else:
            print(theme.badge("WARN", msg))
        return 0

    # 3. Auxiliary clone check
    if topology.is_auxiliary_clone:
        msg = "Notice: Workspace is an auxiliary clone. Skipping duplicate onboarding."
        if json_output:
            print(json.dumps({
                "success": True,
                "workspace": str(ws),
                "is_auxiliary_clone": True,
                "message": msg,
                "topology": topology.to_dict(),
            }, indent=2))
        else:
            print(theme.badge("WARN", msg))
        return 0

    # 4. Working tree dirty safety check
    safety_patch_path: Optional[str] = None
    untracked_warning: Optional[str] = None
    if topology.is_dirty:
        if not allow_dirty:
            err_msg = "Working tree has uncommitted changes. Stash/commit your changes or use --allow-dirty."
            if json_output:
                print(json.dumps({
                    "success": False,
                    "error": err_msg,
                    "workspace": str(ws),
                    "is_dirty": True,
                }, indent=2))
            else:
                sys.stderr.write(theme.badge("FAIL", f"Error: {err_msg}", stream=sys.stderr) + "\n")
            return 1

        if topology.untracked_files:
            sample = ", ".join(topology.untracked_files[:5]) + (
                "..." if len(topology.untracked_files) > 5 else ""
            )
            untracked_warning = (
                f"{len(topology.untracked_files)} untracked file(s) present ({sample}); "
                "untracked files are NOT included in pre_onboard_safety.patch."
            )
            sys.stderr.write(f"Warning: {untracked_warning}\n")

        patch_file = ws / ".agents" / "artifacts" / "pre_onboard_safety.patch"
        compat_patch_file = ws / ".agents" / "artifacts" / "wip-safety-pre-onboard.patch"
        safety_patch_path = str(patch_file)
        if not dry_run:
            patch_file.parent.mkdir(parents=True, exist_ok=True)
            try:
                configure_git_exclude(ws)
            except OSError as exc:
                _logger.debug("configure_git_exclude skipped before safety patch: %s", exc)
            diff_proc = subprocess.run(
                ["git", "diff", "HEAD"],
                cwd=ws,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=15,
                check=False,
            )
            diff_content = diff_proc.stdout
            if diff_proc.returncode != 0 or not diff_content:
                diff_proc2 = subprocess.run(
                    ["git", "diff"],
                    cwd=ws,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=15,
                    check=False,
                )
                diff_content = diff_proc2.stdout
            patch_file.write_text(diff_content, encoding="utf-8")
            try:
                if compat_patch_file.is_symlink() or compat_patch_file.exists():
                    compat_patch_file.unlink()
                compat_patch_file.symlink_to(patch_file.name)
            except (OSError, NotImplementedError):
                compat_patch_file.write_text(diff_content, encoding="utf-8")

    # 5. Dedicated branch isolation
    created_branch_name: Optional[str] = None
    planned_branch_name: Optional[str] = None
    if create_branch:
        branch_name = (
            create_branch
            if isinstance(create_branch, str) and create_branch.strip()
            else "chore/agyis-harness-onboarding"
        )
        created_branch_name = branch_name
        if topology.current_branch != branch_name:
            if dry_run:
                planned_branch_name = branch_name
                topology.planned_branch = branch_name
            else:
                base_b = topology.active_base_branch or "main"
                checkout_proc = subprocess.run(
                    ["git", "checkout", "-b", branch_name, base_b],
                    cwd=ws,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=10,
                    check=False,
                )
                if checkout_proc.returncode != 0:
                    checkout_proc = subprocess.run(
                        ["git", "checkout", "-b", branch_name],
                        cwd=ws,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        timeout=10,
                        check=False,
                    )
                if checkout_proc.returncode != 0:
                    checkout_proc = subprocess.run(
                        ["git", "checkout", branch_name],
                        cwd=ws,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        timeout=10,
                        check=False,
                    )
                if checkout_proc.returncode != 0:
                    err_msg = f"Failed to checkout branch '{branch_name}': {checkout_proc.stderr.strip()}"
                    if json_output:
                        print(json.dumps({"success": False, "error": err_msg, "workspace": str(ws)}, indent=2))
                    else:
                        sys.stderr.write(theme.badge("FAIL", f"Error: {err_msg}", stream=sys.stderr) + "\n")
                    return 1
                topology.apply_checked_out_branch(branch_name)

    # 6. Monorepo subproject path resolution & pre-flight checks
    subproject_path = (ws / subproject).resolve() if subproject else ws
    if subproject and not subproject_path.is_dir():
        err_msg = f"Subproject directory '{subproject}' does not exist in {ws}"
        if json_output:
            print(json.dumps({"success": False, "error": err_msg, "workspace": str(ws)}, indent=2))
        else:
            sys.stderr.write(theme.badge("FAIL", f"Error: {err_msg}", stream=sys.stderr) + "\n")
        return 1

    rea_enabled = resolve_workspace_rea_enabled(
        ws,
        subproject_path,
        rea=rea,
        experimental_rea=experimental_rea,
    )
    engine_check = check_package_engines(subproject_path)

    # 7. Purge stale build caches (.next/, .turbo/) before verification gates (git-tracked safe)
    purged_caches: List[str] = []
    skipped_caches: List[str] = []
    if effective_purge_caches:
        purged_caches = purge_build_caches(
            ws,
            subproject=subproject,
            dry_run=dry_run,
            skipped_tracked=skipped_caches,
        )

    # 8. Configure git exclusions for runtime safety
    if not dry_run:
        try:
            configure_git_exclude(ws)
        except OSError as exc:
            _logger.debug("configure_git_exclude skipped: %s", exc)

    # Resolve canonical config_dir up front to avoid installing+immediately-pruning plugin-shadowed skills
    raw_cfg_dir = (
        config_dir
        if config_dir is not None and str(config_dir).strip()
        else (
            os.environ.get("AGYIS_CONFIG_DIR")
            or os.environ.get("PSL_CONFIG_DIR")
            or (Path.home() / ".gemini" / "config")
        )
    )
    config_dir_path = Path(raw_cfg_dir).expanduser().resolve()

    # 9. Harmonize workspace (legacy .agent/ migration, rules tags, archive/prune; skills handled in step 10/11)
    harm_res = harmonize_workspace(
        workspace_dir=subproject_path,
        dry_run=dry_run,
        prune_legacy=effective_prune,
        backup=True,
        stack=None,
        rea_enabled=rea_enabled,
    )
    if not harm_res.success:
        if json_output:
            print(json.dumps({
                "success": False,
                "workspace": str(ws),
                "error": harm_res.message,
            }, indent=2))
        else:
            sys.stderr.write(theme.badge("FAIL", f"Error: {harm_res.message}", stream=sys.stderr) + "\n")
        return 1

    # 10. Provision skills with decoupled presets or explicit list
    skills_list: List[str] = []
    if skills is not None:
        skills_list = list(skills)
    elif is_monorepo(ws) and not subproject and not lang and not role:
        mono_langs, mono_roles = detect_monorepo_stack(ws)
        s_set: set[str] = set()
        for l in mono_langs:
            if l in LANGUAGE_RUNTIME_PRESETS:
                s_set.update(LANGUAGE_RUNTIME_PRESETS[l])
        for r in mono_roles:
            if r in ARCHITECTURAL_ROLE_PRESETS:
                s_set.update(ARCHITECTURAL_ROLE_PRESETS[r])
        if s_set:
            skills_list = sorted(s_set)

    if not skills_list and skills is None:
        skills_list = resolve_skills_for_workspace(
            workspace_dir=subproject_path,
            stack=lang or "auto",
            role=role,
        )

    detected_stacks = detect_workspace_stacks(subproject_path)
    effective_stack = lang or (",".join(detected_stacks) if detected_stacks else "generic")
    effective_role = role or detect_workspace_role(subproject_path)

    # 11. Database port collision audit for backend/fullstack roles
    db_check: Optional[Dict[str, Any]] = None
    if effective_role in ("backend", "fullstack"):
        from harness.runtime.hygiene_checks import check_database_port_conflicts

        db_check = check_database_port_conflicts(workspace_root=subproject_path)

    # Filter out skills already supplied by installed global plugins before writing to disk
    plugin_shadowed = {
        s.strip().lower().replace("_", "-")
        for s in get_plugin_provided_skills(config_dir_path)
    }
    skills_to_install = [
        s for s in skills_list if s.strip().lower().replace("_", "-") not in plugin_shadowed
    ]

    if skills_to_install:
        install_workspace(
            workspace_dir=subproject_path,
            stack=effective_stack,
            role=role,
            skills=skills_to_install,
            include_agents=False,
            dedup=True,
            dry_run=dry_run,
            update_rules=False,
        )
    skills_list = skills_to_install

    # 12. Enforce single-source skill deduplication by default (Issue #52, rc4 learnings)
    pruned_skills = enforce_single_source_skills(
        config_dir=config_dir_path,
        workspace_dir=subproject_path,
        dry_run=dry_run,
    )

    # 12b. Enforce single-source rule deduplication by default (Issue #70, v1.0.0-rc7)
    rule_dedup_res = enforce_single_source_rules(
        workspace_dir=subproject_path,
        config_dir=config_dir_path,
        dry_run=dry_run,
    )

    # 12c. Provision REA config, ledger & re-ops skill when REA is active
    if rea_enabled:
        provision_workspace_rea(subproject_path, dry_run=dry_run, config_dir=config_dir_path)

    # 12d. Auto-write .agyis/test_manifest.json without mutating package.json
    test_manifest_info = run_onboard_test_manifest_sync(subproject_path, dry_run=dry_run)

    # 13a. Optional native test verification gate before commit / PR
    should_verify = bool((verify or open_pr) and not no_verify)
    verification_res: Optional[Dict[str, Any]] = None
    if should_verify:
        verification_res = run_onboard_verification(subproject_path, dry_run=dry_run)
        if not verification_res.get("passed", False):
            err_msg = (
                f"Native verification failed ({verification_res.get('command')}; "
                f"exit {verification_res.get('exit_code')})"
            )
            if engine_check.get("status") in ("WARNING", "ERROR") and engine_check.get("details"):
                err_msg = f"{err_msg} | Engine mismatch: {engine_check['details']}"
            if json_output:
                print(json.dumps({
                    "success": False,
                    "workspace": str(ws),
                    "target_workspace": str(subproject_path),
                    "error": err_msg,
                    "engine_check": engine_check,
                    "verification": verification_res,
                }, indent=2))
            else:
                sys.stderr.write(theme.badge("FAIL", f"Error: {err_msg}", stream=sys.stderr) + "\n")
                for hint in engine_check.get("fix_hints") or []:
                    sys.stderr.write(f"  Fix hint: {hint}\n")
            return 1

    # 13a-post. Register workspace in Antigravity project registry when requested
    project_registry_res: Optional[Dict[str, Any]] = None
    if ensure_project or update_project:
        project_registry_res = ensure_project_registered(
            ws,
            config_dir=config_dir_path,
            default_branch=topology.active_base_branch,
            dry_run=dry_run,
            update=True,
        )

    # 13b. Atomic commit for onboarded files (--commit or --pr)
    commit_created = False
    commit_sha: Optional[str] = None
    if (commit or open_pr) and not dry_run:
        commit_created, commit_sha, commit_err = commit_onboarded_files(
            ws,
            subproject=subproject,
            include_legacy_agent=bool(harm_res.legacy_agent_dir_found),
        )
        if commit_err:
            err_msg = f"Failed to commit onboarded files: {commit_err}"
            if json_output:
                print(json.dumps({
                    "success": False,
                    "workspace": str(ws),
                    "error": err_msg,
                }, indent=2))
            else:
                sys.stderr.write(theme.badge("FAIL", f"Error: {err_msg}", stream=sys.stderr) + "\n")
            return 1

    # 13c. Pull Request creation if requested
    pr_created = False
    pr_url: Optional[str] = None
    pr_msg: Optional[str] = None

    if open_pr:
        if dry_run:
            pr_msg = f"[dry-run] Would push to '{topology.push_target_remote}' and create PR against '{topology.pr_target_repo}' ({topology.pr_base_branch})"
        else:
            push_cmd = ["git", "push", "-u", topology.push_target_remote or "origin", topology.current_branch]
            try:
                subprocess.run(
                    push_cmd,
                    cwd=ws,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=30,
                    check=False,
                )
            except (subprocess.SubprocessError, OSError) as exc:
                _logger.debug("git push before PR creation failed: %s", exc)

            title = f"chore: onboard workspace to Agyis Harness"
            body = (
                f"Onboards `{ws.name}` to the Agyis Harness runtime.\n\n"
                f"- Harmonized `.agents/` structure\n"
                f"- Tagged AGYIS-HARNESS invariant rules injected\n"
                f"- Stack skills provisioned: {', '.join(skills_list) if skills_list else 'none'}\n"
            )
            ok, res_str = create_pull_request(
                topology=topology,
                title=title,
                body=body,
                draft=False,
                base=topology.pr_base_branch,
            )
            pr_created = ok
            pr_msg = res_str
            if ok:
                pr_url = res_str

    polluting_files = verify_zero_git_pollution(ws)

    # 14. Return JSON output, widget card, or formatted terminal summary
    out_data: Optional[Dict[str, Any]] = None
    if json_output or widget:
        out_data = {
            "success": True, "workspace": str(ws), "target_workspace": str(subproject_path),
            "subproject": subproject, "dry_run": dry_run, "stack": effective_stack,
            "role": effective_role, "rea": rea_enabled, "experimental_rea": rea_enabled,
            "topology": topology.to_dict(), "harmonize": harm_res.to_dict(),
            "skills_provisioned": skills_list, "skills_deduplicated": pruned_skills,
            "caches_purged": purged_caches, "purged_caches": purged_caches,
            "skipped_caches": skipped_caches, "safety_patch": safety_patch_path,
            "untracked_warning": untracked_warning, "created_branch": created_branch_name,
            "planned_branch": planned_branch_name, "database_port_check": db_check,
            "engine_check": engine_check, "test_manifest": test_manifest_info,
            "project_registry": project_registry_res, "verification": verification_res,
            "committed": commit_created, "commit_sha": commit_sha,
            "polluting_files": polluting_files, "pr_opened": pr_created,
            "pr_url": pr_url, "pr_message": pr_msg, "message": "Workspace onboarded successfully",
        }
    if widget and out_data is not None:
        w_view = build_onboard_widget_data(
            mode="dry-run" if dry_run else "onboard", workspace=ws, onboard_summary=out_data,
        )
        rendered_w = emit_onboard_widget(
            w_view, surface=surface, artifact_dir=artifact_dir, write_output=not json_output,
        )
        out_data["widget"] = rendered_w
        if not json_output:
            return 0
    if json_output and out_data is not None:
        print(json.dumps(out_data, indent=2))
        return 0

    prefix = "[DRY-RUN] " if dry_run else ""
    print(theme.badge("PASS", f"{prefix}Workspace onboarded: {ws}"))
    print(f"  • Current branch: {topology.current_branch} (base: {topology.active_base_branch})")
    if created_branch_name:
        prefix_branch = "[dry-run] Would checkout" if dry_run else "Switched to"
        print(f"  • {prefix_branch} onboarding branch: {created_branch_name}")
    print(f"  • Remote target: {topology.push_target_remote} -> {topology.pr_target_repo or 'origin'}")
    if topology.requires_fork:
        print(f"  • Fork required: yes (viewer permission: {topology.viewer_permission or 'read-only'})")
    if subproject:
        print(f"  • Subproject: {subproject}")
    print(f"  • Stack: {effective_stack} (role: {effective_role or 'none'})")
    if rea_enabled:
        label_rea = "Would scaffold" if dry_run else "Enabled"
        print(f"  • REA: {label_rea} Reverse Engineer Anything support (.agents/ledger/)")
    print(f"  • Skills: {', '.join(skills_list) if skills_list else 'none'}")
    if pruned_skills:
        prefix_dedup = "[dry-run] Would prune" if dry_run else "Pruned"
        print(f"  • {prefix_dedup} {len(pruned_skills)} duplicate skill(s) shadowing global plugin: {', '.join(Path(p).name for p in pruned_skills)}")
    if untracked_warning:
        print(f"  • Warning: {untracked_warning}")
    if safety_patch_path:
        prefix_patch = "[dry-run] Would record" if dry_run else "Recorded"
        print(f"  • {prefix_patch} pre-onboard safety patch: .agents/artifacts/pre_onboard_safety.patch")
    if purged_caches:
        prefix_cache = "[dry-run] Would purge" if dry_run else "Purged"
        print(f"  • {prefix_cache} {len(purged_caches)} build cache directory(ies): {', '.join(Path(p).name for p in purged_caches)}")
    if skipped_caches:
        print(f"  • Preserved {len(skipped_caches)} git-tracked cache directory(ies): {', '.join(Path(p).name for p in skipped_caches)}")
    if harm_res.legacy_agent_dir_found:
        print(f"  • Harmonized legacy .agent/: yes (pruned: {'yes' if effective_prune else 'no'})")
    if engine_check and engine_check.get("status") in ("WARNING", "ERROR"):
        print(f"  • Engine Check ({engine_check['status']}): {engine_check.get('details')}")
        hints = engine_check.get("fix_hints") or []
        if hints:
            print(f"    Fix hints: {' | '.join(hints)}")
    if test_manifest_info:
        tm_label = "[dry-run] Would write" if dry_run else "Generated"
        print(f"  • Test Manifest: {tm_label} .agyis/test_manifest.json ({test_manifest_info['framework']} / {test_manifest_info['package_manager']})")
    if project_registry_res:
        proj_action = project_registry_res.get("action")
        proj_id = project_registry_res.get("project_id") or "-"
        proj_labels = {
            "would_create": "[dry-run] Would register project",
            "would_update": "[dry-run] Would update project",
            "already_registered": "already registered",
            "created": "registered",
            "updated": "updated",
        }
        if proj_action in proj_labels:
            print(f"  • Project Registry: {proj_labels[proj_action]} ({proj_id})")
        else:
            print(f"  • Project Registry: {proj_action} ({project_registry_res.get('error') or proj_id})")
    if db_check and db_check.get("status") == "WARNING":
        print(f"  • Warning: Database port conflict detected on port {db_check.get('port')}: {db_check.get('details')}")
    if verification_res:
        if verification_res.get("skipped"):
            print(f"  • Verification: skipped ({verification_res.get('reason')})")
        else:
            print(f"  • Verification: passed ({verification_res.get('command')})")
    if commit_created:
        print(f"  • Commit: {commit_sha or 'created'} (atomic onboarding commit)")
    elif commit and dry_run:
        print("  • [dry-run] Would commit onboarded files atomically")
    if open_pr:
        print(f"  • Pull Request: {pr_msg}")
    if polluting_files:
        print(f"  • Warning: {len(polluting_files)} polluting files detected: {', '.join(polluting_files[:3])}")

    return 0


__all__ = ["cmd_onboard"]
