# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Onboarding readiness warning formatting, diagnostics output, and terminal/widget summaries (ADR-031).
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Union

from harness.utils import theme


def emit_onboard_error(err_msg: str, ws: Path, json_output: bool, **extra: Any) -> int:
    """Emit structured JSON or themed stderr error and return exit code 1."""
    if json_output:
        payload: Dict[str, Any] = {"success": False, "workspace": str(ws), "error": err_msg}
        payload.update(extra)
        print(json.dumps(payload, indent=2))
    else:
        sys.stderr.write(theme.badge("FAIL", f"Error: {err_msg}", stream=sys.stderr) + "\n")
    return 1


def format_readiness_warning(item: Any) -> str:
    """Format a readiness warning dict or string cleanly for human and JSON summaries."""
    if isinstance(item, dict):
        code = str(item.get("code") or "READINESS").strip()
        msg = str(item.get("message") or "").strip()
        rem = str(item.get("remediation") or "").strip()
        base = f"[{code}] {msg}" if msg else f"[{code}]"
        return f"{base} ({rem})" if rem else base
    return str(item).strip()


def collect_onboard_readiness_warnings(
    engine_check: Dict[str, Any],
    db_check: Optional[Dict[str, Any]],
    test_manifest_info: Optional[Dict[str, Any]],
    untracked_warning: Optional[str],
    *,
    subproject_path: Optional[Path] = None,
    git_root: Optional[Path] = None,
) -> List[str]:
    """Collect preflight readiness warnings for `--dry-run --json` gating via `check_workspace_readiness`."""
    warnings: List[str] = []
    if subproject_path is not None:
        from harness.runtime.hygiene_checks import check_workspace_readiness

        readiness = check_workspace_readiness(subproject_path, git_root=git_root or subproject_path)
        for item in readiness.get("warnings") or []:
            formatted = format_readiness_warning(item)
            if formatted:
                warnings.append(formatted)
    if engine_check and engine_check.get("status") in ("WARNING", "ERROR") and engine_check.get("details"):
        warnings.append(f"engine_check ({engine_check['status']}): {engine_check['details']}")
    if db_check and db_check.get("status") == "WARNING" and db_check.get("details"):
        warnings.append(f"database_port ({db_check.get('port')}): {db_check['details']}")
    if test_manifest_info and test_manifest_info.get("full_command") is None:
        warnings.append("test_manifest.full_command is null (no executable test script detected)")
    if untracked_warning:
        warnings.append(untracked_warning)
    return warnings


def handle_diagnose_or_report(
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
    from harness.delivery.onboard_report import run_onboard_diagnostic_pipeline

    cfg_path = Path(config_dir).expanduser().resolve() if config_dir else None
    exit_code, payload = run_onboard_diagnostic_pipeline(
        ws, subproject=subproject, config_dir=cfg_path, upstream_remote=upstream_remote,
        diagnose=diagnose, report=report, visibility=visibility, mre=mre,
        submit_issue=submit_issue, issue_title=issue_title, target_repo=target_repo,
        last_failure_trace=last_failure_trace,
    )
    diag = payload.get("diagnostics") or {}
    if isinstance(diag, dict) and diag.get("readiness_warnings") is not None:
        payload.setdefault("readiness_warnings", diag["readiness_warnings"])
    is_report_mode = bool(report or submit_issue)
    rendered_widget: Optional[Dict[str, Any]] = None
    if widget:
        from harness.ux.onboard_widget import build_onboard_widget_data, emit_onboard_widget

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
    if isinstance(diag, dict) and diag.get("readiness_warnings"):
        rw = diag["readiness_warnings"]
        print(f"  • Readiness Warnings: {'; '.join(format_readiness_warning(w) for w in rw)}")
    return 0


def _print_onboard_refresh_summary(
    *,
    ws: Path,
    prefix: str,
    topology: Any,
    effective_stack: str,
    effective_role: Optional[str],
    verification_res: Optional[Dict[str, Any]],
    project_registry_res: Optional[Dict[str, Any]],
    open_pr: bool,
    pr_msg: Optional[str],
) -> None:
    """Prints compact `--refresh` no-op summary."""
    print(theme.badge("PASS", f"{prefix}Onboarding up-to-date (no changes): {ws}"))
    print(f"  • Branch: {topology.current_branch} (base: {topology.active_base_branch}) | Stack: {effective_stack} (role: {effective_role or 'none'})")
    if verification_res:
        label = f"skipped ({verification_res.get('reason')})" if verification_res.get("skipped") else f"passed ({verification_res.get('command')})"
        print(f"  • Verification: {label}")
    if project_registry_res:
        print(f"  • Project Registry: {project_registry_res.get('action')} ({project_registry_res.get('project_id') or '-'})")
    if open_pr:
        print(f"  • Pull Request: {pr_msg}")


def _print_onboard_env_lines(
    *,
    dry_run: bool,
    topology: Any,
    created_branch_name: Optional[str],
    planned_branch_name: Optional[str],
    switched_branch: bool,
    subproject: Optional[str],
    effective_stack: str,
    effective_role: Optional[str],
    rea_enabled: bool,
    skills_list: List[str],
    global_skill_count: int,
    pruned_skills: List[str],
    untracked_warning: Optional[str],
    safety_patch_path: Optional[str],
    purged_caches: List[str],
    skipped_caches: List[str],
    legacy_agent_dir_found: bool,
    effective_prune: bool,
) -> None:
    """Prints branch, topology, stack, skills, and workspace hygiene summary lines."""
    print(f"  • Current branch: {topology.current_branch} (base: {topology.active_base_branch})")
    if created_branch_name:
        if dry_run and planned_branch_name:
            print(f"  • [dry-run] Would checkout onboarding branch: {planned_branch_name}")
        elif switched_branch:
            print(f"  • Switched to onboarding branch: {created_branch_name}")
    print(f"  • Remote target: {topology.push_target_remote} -> {topology.pr_target_repo or 'origin'}")
    if topology.requires_fork:
        print(f"  • Fork required: yes (viewer permission: {topology.viewer_permission or 'read-only'})")
    if subproject:
        print(f"  • Subproject: {subproject}")
    print(f"  • Stack: {effective_stack} (role: {effective_role or 'none'})")
    if rea_enabled:
        print(f"  • REA: {'Would scaffold' if dry_run else 'Enabled'} Reverse Engineer Anything support (.agents/ledger/)")
    if skills_list:
        print(f"  • Skills: {', '.join(skills_list)}")
    elif global_skill_count > 0:
        print(f"  • Skills: 0 workspace overrides ({global_skill_count} inherited from global plugin)")
    else:
        print("  • Skills: 0 workspace overrides (inherited from global plugin)")
    if pruned_skills:
        print(f"  • {'[dry-run] Would prune' if dry_run else 'Pruned'} {len(pruned_skills)} duplicate skill(s) shadowing global plugin: {', '.join(Path(p).name for p in pruned_skills)}")
    if untracked_warning:
        print(f"  • Warning: {untracked_warning}")
    if safety_patch_path:
        print(f"  • {'[dry-run] Would record' if dry_run else 'Recorded'} pre-onboard safety patch: .agents/artifacts/pre_onboard_safety.patch")
    if purged_caches:
        print(f"  • {'[dry-run] Would purge' if dry_run else 'Purged'} {len(purged_caches)} build cache directory(ies): {', '.join(Path(p).name for p in purged_caches)}")
    if skipped_caches:
        print(f"  • Preserved {len(skipped_caches)} git-tracked cache directory(ies): {', '.join(Path(p).name for p in skipped_caches)}")
    if legacy_agent_dir_found:
        print(f"  • Harmonized legacy .agent/: yes (pruned: {'yes' if effective_prune else 'no'})")


def _print_onboard_check_lines(
    *,
    dry_run: bool,
    engine_check: Dict[str, Any],
    test_manifest_info: Optional[Dict[str, Any]],
    project_registry_res: Optional[Dict[str, Any]],
    db_check: Optional[Dict[str, Any]],
    verification_res: Optional[Dict[str, Any]],
    commit_created: bool,
    commit_sha: Optional[str],
    commit: bool,
    open_pr: bool,
    pr_msg: Optional[str],
    polluting_files: List[str],
) -> None:
    """Prints engine, test manifest, registry, verification, commit, and PR summary lines."""
    if engine_check and engine_check.get("status") in ("WARNING", "ERROR"):
        print(f"  • Engine Check ({engine_check['status']}): {engine_check.get('details')}")
        if engine_check.get("fix_hints"):
            print(f"    Fix hints: {' | '.join(engine_check['fix_hints'])}")
    if test_manifest_info:
        print(f"  • Test Manifest: {'[dry-run] Would write' if dry_run else 'Generated'} .agyis/test_manifest.json ({test_manifest_info['framework']} / {test_manifest_info['package_manager']})")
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
        label = proj_labels.get(str(proj_action), str(proj_action))
        detail = project_registry_res.get("error") or proj_id if proj_action not in proj_labels else proj_id
        print(f"  • Project Registry: {label} ({detail})")
    if db_check and db_check.get("status") == "WARNING":
        print(f"  • Warning: Database port conflict detected on port {db_check.get('port')}: {db_check.get('details')}")
    if verification_res:
        label = f"skipped ({verification_res.get('reason')})" if verification_res.get("skipped") else f"passed ({verification_res.get('command')})"
        print(f"  • Verification: {label}")
    if commit_created:
        print(f"  • Commit: {commit_sha or 'created'} (atomic onboarding commit)")
    elif commit and dry_run:
        print("  • [dry-run] Would commit onboarded files atomically")
    if open_pr:
        print(f"  • Pull Request: {pr_msg}")
    if polluting_files:
        print(f"  • Warning: {len(polluting_files)} polluting files detected: {', '.join(polluting_files[:3])}")


def print_onboard_summary(
    *,
    ws: Path,
    dry_run: bool,
    refresh: bool,
    refresh_changed: bool,
    topology: Any,
    created_branch_name: Optional[str],
    planned_branch_name: Optional[str],
    switched_branch: bool,
    subproject: Optional[str],
    effective_stack: str,
    effective_role: Optional[str],
    rea_enabled: bool,
    skills_list: List[str],
    global_skill_count: int,
    pruned_skills: List[str],
    untracked_warning: Optional[str],
    safety_patch_path: Optional[str],
    purged_caches: List[str],
    skipped_caches: List[str],
    legacy_agent_dir_found: bool,
    effective_prune: bool,
    engine_check: Dict[str, Any],
    test_manifest_info: Optional[Dict[str, Any]],
    project_registry_res: Optional[Dict[str, Any]],
    db_check: Optional[Dict[str, Any]],
    verification_res: Optional[Dict[str, Any]],
    commit_created: bool,
    commit_sha: Optional[str],
    commit: bool,
    open_pr: bool,
    pr_msg: Optional[str],
    polluting_files: List[str],
) -> None:
    """Print human-readable or compact `--refresh` onboarding summary to stdout."""
    prefix = "[DRY-RUN] " if dry_run else ""
    if refresh and not refresh_changed:
        _print_onboard_refresh_summary(
            ws=ws,
            prefix=prefix,
            topology=topology,
            effective_stack=effective_stack,
            effective_role=effective_role,
            verification_res=verification_res,
            project_registry_res=project_registry_res,
            open_pr=open_pr,
            pr_msg=pr_msg,
        )
        return

    print(theme.badge("PASS", f"{prefix}Workspace onboarded: {ws}"))
    _print_onboard_env_lines(
        dry_run=dry_run,
        topology=topology,
        created_branch_name=created_branch_name,
        planned_branch_name=planned_branch_name,
        switched_branch=switched_branch,
        subproject=subproject,
        effective_stack=effective_stack,
        effective_role=effective_role,
        rea_enabled=rea_enabled,
        skills_list=skills_list,
        global_skill_count=global_skill_count,
        pruned_skills=pruned_skills,
        untracked_warning=untracked_warning,
        safety_patch_path=safety_patch_path,
        purged_caches=purged_caches,
        skipped_caches=skipped_caches,
        legacy_agent_dir_found=legacy_agent_dir_found,
        effective_prune=effective_prune,
    )
    _print_onboard_check_lines(
        dry_run=dry_run,
        engine_check=engine_check,
        test_manifest_info=test_manifest_info,
        project_registry_res=project_registry_res,
        db_check=db_check,
        verification_res=verification_res,
        commit_created=commit_created,
        commit_sha=commit_sha,
        commit=commit,
        open_pr=open_pr,
        pr_msg=pr_msg,
        polluting_files=polluting_files,
    )


def emit_onboard_result(
    *,
    ws: Path,
    subproject_path: Path,
    subproject: Optional[str],
    dry_run: bool,
    refresh: bool,
    refresh_changed: bool,
    json_output: bool,
    widget: bool,
    surface: Optional[str],
    artifact_dir: Optional[Union[Path, str]],
    effective_stack: str,
    effective_role: Optional[str],
    rea_enabled: bool,
    topology: Any,
    harm_res: Any,
    skills_list: List[str],
    pruned_skills: List[str],
    global_skill_count: int,
    purged_caches: List[str],
    skipped_caches: List[str],
    safety_patch_path: Optional[str],
    untracked_warning: Optional[str],
    created_branch_name: Optional[str],
    planned_branch_name: Optional[str],
    switched_branch: bool,
    db_check: Optional[Dict[str, Any]],
    engine_check: Dict[str, Any],
    readiness_warnings: List[str],
    test_manifest_info: Optional[Dict[str, Any]],
    project_registry_res: Optional[Dict[str, Any]],
    verification_res: Optional[Dict[str, Any]],
    commit_created: bool,
    commit_sha: Optional[str],
    commit: bool,
    open_pr: bool,
    pr_created: bool,
    pr_reused: bool,
    pr_url: Optional[str],
    pr_msg: Optional[str],
    polluting_files: List[str],
    effective_prune: bool,
) -> int:
    """Emit widget card, JSON payload, or formatted terminal summary and return 0."""
    out_data: Optional[Dict[str, Any]] = None
    if json_output or widget:
        out_data = {
            "success": True, "workspace": str(ws), "target_workspace": str(subproject_path),
            "subproject": subproject, "dry_run": dry_run, "refresh": refresh,
            "unchanged": not refresh_changed, "stack": effective_stack,
            "role": effective_role, "rea": rea_enabled,
            "topology": topology.to_dict(), "harmonize": harm_res.to_dict(),
            "skills_provisioned": skills_list, "skills_deduplicated": pruned_skills,
            "global_skills_count": global_skill_count,
            "caches_purged": purged_caches, "purged_caches": purged_caches,
            "skipped_caches": skipped_caches, "safety_patch": safety_patch_path,
            "untracked_warning": untracked_warning, "created_branch": created_branch_name,
            "planned_branch": planned_branch_name, "switched_branch": switched_branch,
            "database_port_check": db_check, "engine_check": engine_check,
            "readiness_warnings": readiness_warnings,
            "test_manifest": test_manifest_info,
            "project_registry": project_registry_res, "verification": verification_res,
            "committed": commit_created, "commit_sha": commit_sha,
            "polluting_files": polluting_files, "pr_opened": pr_created,
            "pr_reused": pr_reused, "pr_url": pr_url, "pr_message": pr_msg,
            "message": "Workspace onboarded successfully",
        }
    if widget and out_data is not None:
        from harness.ux.onboard_widget import build_onboard_widget_data, emit_onboard_widget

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

    print_onboard_summary(
        ws=ws, dry_run=dry_run, refresh=refresh, refresh_changed=refresh_changed,
        topology=topology, created_branch_name=created_branch_name,
        planned_branch_name=planned_branch_name, switched_branch=switched_branch,
        subproject=subproject, effective_stack=effective_stack, effective_role=effective_role,
        rea_enabled=rea_enabled, skills_list=skills_list, global_skill_count=global_skill_count,
        pruned_skills=pruned_skills, untracked_warning=untracked_warning,
        safety_patch_path=safety_patch_path, purged_caches=purged_caches,
        skipped_caches=skipped_caches, legacy_agent_dir_found=bool(harm_res.legacy_agent_dir_found),
        effective_prune=effective_prune, engine_check=engine_check,
        test_manifest_info=test_manifest_info, project_registry_res=project_registry_res,
        db_check=db_check, verification_res=verification_res, commit_created=commit_created,
        commit_sha=commit_sha, commit=commit, open_pr=open_pr, pr_msg=pr_msg,
        polluting_files=polluting_files,
    )
    return 0
