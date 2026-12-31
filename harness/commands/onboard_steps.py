# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Phase helpers for the unified workspace onboarding command (`harness.commands.onboard`).
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

_logger = logging.getLogger(__name__)


def prepare_onboard_git_context(
    ws: Path,
    opts: Dict[str, Any],
    onboard_mod: Any,
) -> Union[int, Tuple[Any, Optional[str], Dict[str, Any]]]:
    """Probe git topology, validate base branch/dirty tree, and isolate onboarding branch."""
    json_output = opts["json_output"]
    dry_run = opts["dry_run"]
    upstream_remote = opts["upstream_remote"]
    base_branch = opts["base_branch"]
    allow_dirty = opts["allow_dirty"]
    subproject = opts["subproject"]
    create_branch = opts["create_branch"]

    try:
        topology = onboard_mod.GitTopologyProbe.probe(ws, upstream_remote=upstream_remote, dry_run=dry_run)
    except Exception as exc:
        msg = str(exc)
        low = msg.lower()
        if "not a git repository" in low or "no git repository" in low:
            msg = f"{msg} Run 'git init' first, or pass the root of a git repository."
        return onboard_mod._emit_onboard_error(msg, ws, json_output)

    resolved_base_ref: Optional[str] = None
    if base_branch:
        resolved_base_ref = onboard_mod.resolve_explicit_base_branch(ws, base_branch)
        if resolved_base_ref is None:
            return onboard_mod._emit_onboard_error(
                f"Specified --base-branch '{base_branch}' was not found locally or on origin.",
                ws,
                json_output,
            )
        topology.pr_base_branch = base_branch
        topology.active_base_branch = base_branch

    for flag_key, flag_val, msg in (
        ("is_harness_host", topology.is_harness_host, "Notice: Workspace is the Agyis harness host repository. Skipping self-referential onboarding."),
        ("is_auxiliary_clone", topology.is_auxiliary_clone, "Notice: Workspace is an auxiliary clone. Skipping duplicate onboarding."),
    ):
        if flag_val:
            if json_output:
                print(json.dumps({"success": True, "workspace": str(ws), flag_key: True, "message": msg, "topology": topology.to_dict()}, indent=2))
            else:
                print(onboard_mod.theme.badge("WARN", msg))
            return 0

    safety_patch_path: Optional[str] = None
    untracked_warning: Optional[str] = None
    if topology.is_dirty:
        if not allow_dirty:
            return onboard_mod._emit_onboard_error(
                "Working tree has uncommitted changes. Commit/stash first, or run: agyis onboard . --allow-dirty (or --create-branch).",
                ws,
                json_output,
                is_dirty=True,
            )

        non_harness_untracked = onboard_mod.filter_non_harness_untracked(ws, topology.untracked_files, subproject)
        if non_harness_untracked:
            sample = ", ".join(non_harness_untracked[:5]) + ("..." if len(non_harness_untracked) > 5 else "")
            untracked_warning = (
                f"{len(non_harness_untracked)} untracked file(s) present ({sample}); "
                "untracked files are NOT included in pre_onboard_safety.patch."
            )
            sys.stderr.write(f"Warning: {untracked_warning}\n")

        if dry_run:
            if topology.modified_files:
                safety_patch_path = str(ws / ".agents" / "artifacts" / "pre_onboard_safety.patch")
        else:
            try:
                onboard_mod.configure_git_exclude(ws)
            except OSError as exc:
                _logger.debug("configure_git_exclude skipped before safety patch: %s", exc)
            safety_patch_path = onboard_mod.record_pre_onboard_safety_patch(ws)

    created_branch_name: Optional[str] = None
    planned_branch_name: Optional[str] = None
    switched_branch = False
    if create_branch:
        branch_name = (
            create_branch.strip()
            if isinstance(create_branch, str) and create_branch.strip()
            else "chore/agyis-harness-onboarding"
        )
        created_branch_name = branch_name
        if topology.current_branch != branch_name:
            if dry_run:
                planned_branch_name = branch_name
                topology.planned_branch = branch_name
            else:
                checkout_err = onboard_mod.checkout_onboarding_branch(ws, branch_name, resolved_base_ref or "HEAD")
                if checkout_err:
                    return onboard_mod._emit_onboard_error(f"Failed to checkout branch '{branch_name}': {checkout_err}", ws, json_output)
                topology.apply_checked_out_branch(branch_name)
                switched_branch = True

    return topology, resolved_base_ref, {
        "safety_patch_path": safety_patch_path,
        "untracked_warning": untracked_warning,
        "created_branch_name": created_branch_name,
        "planned_branch_name": planned_branch_name,
        "switched_branch": switched_branch,
    }


def resolve_subproject_and_runtime(
    ws: Path,
    topology: Any,
    opts: Dict[str, Any],
    onboard_mod: Any,
) -> Union[int, Dict[str, Any]]:
    """Resolve subproject path, stack/role overrides, engine checks, cache purge, and git excludes."""
    subproject = opts["subproject"]
    json_output = opts["json_output"]
    dry_run = opts["dry_run"]
    lang = opts["lang"]
    role = opts["role"]

    subproject_path = (ws / subproject).resolve() if subproject else ws
    if subproject and not subproject_path.is_dir():
        return onboard_mod._emit_onboard_error(f"Subproject directory '{subproject}' does not exist in {ws}", ws, json_output)

    was_previously_onboarded = (
        (subproject_path / "AGENTS.md").is_file()
        and (subproject_path / ".agyis" / "test_manifest.json").is_file()
    )
    persisted_cfg = onboard_mod.load_workspace_config_overrides(ws, subproject_path)
    explicit_stack = lang.strip() if isinstance(lang, str) and lang.strip() else None
    explicit_role_raw = role.strip() if isinstance(role, str) and role.strip() else None
    persisted_stack = (
        str(persisted_cfg["stack"]).strip()
        if isinstance(persisted_cfg.get("stack"), str) and str(persisted_cfg["stack"]).strip()
        else None
    )
    persisted_role_raw = (
        str(persisted_cfg["role"]).strip()
        if isinstance(persisted_cfg.get("role"), str) and str(persisted_cfg["role"]).strip()
        else None
    )
    override_stack = explicit_stack or persisted_stack
    override_role_raw = explicit_role_raw or persisted_role_raw
    role_suppressed = bool(override_role_raw and override_role_raw.lower() == "none")
    override_role = None if role_suppressed else override_role_raw
    explicit_role = "none" if explicit_role_raw and explicit_role_raw.lower() == "none" else explicit_role_raw

    rea_enabled = onboard_mod.resolve_workspace_rea_enabled(ws, subproject_path, rea=opts["rea"])
    engine_check = onboard_mod.check_package_engines(subproject_path)

    purged_caches: List[str] = []
    skipped_caches: List[str] = []
    if opts["effective_purge_caches"]:
        purged_caches = onboard_mod.purge_build_caches(
            ws,
            subproject=subproject,
            dry_run=dry_run,
            skipped_tracked=skipped_caches,
        )

    if not dry_run:
        try:
            exclude_file = onboard_mod.configure_git_exclude(ws)
            onboard_mod._ensure_turbo_cache_excluded(exclude_file, subproject=subproject)
        except OSError as exc:
            _logger.debug("configure_git_exclude skipped: %s", exc)

    should_verify = bool((opts["verify"] or opts["open_pr"]) and not opts["no_verify"])
    pre_manifest_file = subproject_path / ".agyis" / "test_manifest.json"
    pre_manifest_existed = pre_manifest_file.is_file()
    pre_manifest_bytes: Optional[bytes] = None
    if should_verify and not dry_run and not topology.is_dirty and not opts["allow_dirty"] and pre_manifest_existed:
        try:
            pre_manifest_bytes = pre_manifest_file.read_bytes()
        except OSError:
            pre_manifest_bytes = None

    return {
        "subproject_path": subproject_path,
        "was_previously_onboarded": was_previously_onboarded,
        "explicit_stack": explicit_stack,
        "explicit_role": explicit_role,
        "override_stack": override_stack,
        "override_role": override_role,
        "role_suppressed": role_suppressed,
        "rea_enabled": rea_enabled,
        "engine_check": engine_check,
        "purged_caches": purged_caches,
        "skipped_caches": skipped_caches,
        "should_verify": should_verify,
        "pre_manifest_existed": pre_manifest_existed,
        "pre_manifest_bytes": pre_manifest_bytes,
    }


def install_and_harmonize_workspace(
    ws: Path,
    opts: Dict[str, Any],
    runtime_ctx: Dict[str, Any],
    git_ctx: Dict[str, Any],
    onboard_mod: Any,
) -> Union[int, Dict[str, Any]]:
    """Harmonize workspace, provision skills, deduplicate, persist config, and collect readiness warnings."""
    from harness.delivery.skill_dedup import canonical_skill_key, normalize_skill_name
    from harness.delivery.surfaces import resolve_canonical_config_dir

    subproject_path = runtime_ctx["subproject_path"]
    dry_run = opts["dry_run"]
    json_output = opts["json_output"]
    rea_enabled = runtime_ctx["rea_enabled"]
    override_stack = runtime_ctx["override_stack"]
    override_role = runtime_ctx["override_role"]
    role_suppressed = runtime_ctx["role_suppressed"]

    raw_cfg = opts["config_dir"]
    config_dir_path = resolve_canonical_config_dir(Path(raw_cfg) if raw_cfg else None)

    harm_res = onboard_mod.harmonize_workspace(
        workspace_dir=subproject_path,
        dry_run=dry_run,
        prune_legacy=opts["effective_prune"],
        backup=True,
        stack=None,
        rea_enabled=rea_enabled,
    )
    if not harm_res.success:
        return onboard_mod._emit_onboard_error(harm_res.message, ws, json_output)

    detected_stacks = onboard_mod.detect_workspace_stacks(subproject_path)
    effective_stack = override_stack or (",".join(detected_stacks) if detected_stacks else "generic")
    effective_role = None if role_suppressed else (override_role or onboard_mod.detect_workspace_role(subproject_path))

    skills_list = onboard_mod.select_workspace_skills(
        ws,
        subproject_path,
        skills=opts["skills"],
        subproject=opts["subproject"],
        override_stack=override_stack,
        override_role=override_role,
        role_suppressed=role_suppressed,
        effective_stack=effective_stack,
        detected_stacks=detected_stacks,
    )

    db_check: Optional[Dict[str, Any]] = None
    if effective_role in ("backend", "fullstack"):
        from harness.runtime.hygiene_checks import check_database_port_conflicts

        db_check = check_database_port_conflicts(workspace_root=subproject_path)

    plugin_shadowed = onboard_mod.collect_global_shadowed_skills(
        config_dir_path,
        workspace_root=subproject_path,
    )
    global_skill_count = len(plugin_shadowed)
    skills_to_install = [
        s
        for s in skills_list
        if normalize_skill_name(s) not in plugin_shadowed
        and canonical_skill_key(s) not in plugin_shadowed
    ]

    install_res = None
    if skills_to_install:
        install_res = onboard_mod.install_workspace(
            workspace_dir=subproject_path,
            stack=effective_stack,
            role=override_role,
            skills=skills_to_install,
            include_agents=False,
            dedup=True,
            dry_run=dry_run,
            update_rules=False,
        )
    skills_list = skills_to_install

    pruned_skills = onboard_mod.enforce_single_source_skills(
        config_dir=config_dir_path,
        workspace_dir=subproject_path,
        dry_run=dry_run,
    )
    rule_dedup_res = onboard_mod.enforce_single_source_rules(
        workspace_dir=subproject_path,
        config_dir=config_dir_path,
        dry_run=dry_run,
    )

    rea_provisioned = False
    if rea_enabled:
        rea_provisioned, _ = onboard_mod.provision_workspace_rea(subproject_path, dry_run=dry_run, config_dir=config_dir_path)

    config_changed = False
    if runtime_ctx["explicit_stack"] or runtime_ctx["explicit_role"]:
        config_changed, _ = onboard_mod.persist_workspace_config(
            subproject_path,
            stack=runtime_ctx["explicit_stack"],
            role=runtime_ctx["explicit_role"],
            dry_run=dry_run,
        )

    test_manifest_info = onboard_mod.run_onboard_test_manifest_sync(
        subproject_path,
        dry_run=dry_run,
        stack=effective_stack,
        role="none" if role_suppressed else effective_role,
    )
    readiness_warnings = onboard_mod.collect_onboard_readiness_warnings(
        runtime_ctx["engine_check"],
        db_check,
        test_manifest_info,
        git_ctx["untracked_warning"],
        subproject_path=subproject_path,
        git_root=ws,
    )
    runtime_path_hints = onboard_mod._collect_scoped_runtime_path_hints(ws, subproject_path, runtime_ctx["engine_check"])
    for r_hint in runtime_path_hints:
        if r_hint not in readiness_warnings:
            readiness_warnings.append(r_hint)

    return {
        "config_dir_path": config_dir_path,
        "harm_res": harm_res,
        "effective_stack": effective_stack,
        "effective_role": effective_role,
        "skills_list": skills_list,
        "db_check": db_check,
        "global_skill_count": global_skill_count,
        "install_res": install_res,
        "pruned_skills": pruned_skills,
        "rule_dedup_res": rule_dedup_res,
        "rea_provisioned": rea_provisioned,
        "config_changed": config_changed,
        "test_manifest_info": test_manifest_info,
        "readiness_warnings": readiness_warnings,
        "runtime_path_hints": runtime_path_hints,
    }


def verify_and_register_workspace(
    ws: Path,
    topology: Any,
    opts: Dict[str, Any],
    runtime_ctx: Dict[str, Any],
    install_ctx: Dict[str, Any],
    onboard_mod: Any,
) -> Union[int, Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]]:
    """Run optional native verification gate (with clean rollback on failure) and project registration."""
    subproject_path = runtime_ctx["subproject_path"]
    dry_run = opts["dry_run"]
    json_output = opts["json_output"]
    allow_dirty = opts["allow_dirty"]
    engine_check = runtime_ctx["engine_check"]
    runtime_path_hints = install_ctx["runtime_path_hints"]

    verification_res: Optional[Dict[str, Any]] = None
    if runtime_ctx["should_verify"]:
        verification_res = onboard_mod.run_onboard_verification(
            subproject_path,
            dry_run=dry_run,
            manifest=install_ctx["test_manifest_info"],
        )
        if not verification_res.get("passed", False):
            rolled_back_files: List[str] = []
            rolled_back = False
            if not dry_run and not topology.is_dirty and not allow_dirty:
                rolled_back_files = onboard_mod._rollback_clean_onboard_mutations(
                    ws,
                    subproject_path,
                    subproject=opts["subproject"],
                    pre_manifest_existed=runtime_ctx["pre_manifest_existed"],
                    pre_manifest_bytes=runtime_ctx["pre_manifest_bytes"],
                )
                rolled_back = True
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
                    "runtime_path_hints": runtime_path_hints,
                    "rolled_back": rolled_back,
                    "rolled_back_files": rolled_back_files,
                }, indent=2))
            else:
                sys.stderr.write(onboard_mod.theme.badge("FAIL", f"Error: {err_msg}", stream=sys.stderr) + "\n")
                err_tail = str(verification_res.get("error") or "").strip()
                if err_tail:
                    sys.stderr.write(f"{err_tail[-500:]}\n")
                for hint in engine_check.get("fix_hints") or []:
                    sys.stderr.write(f"  Fix hint: {hint}\n")
                for r_hint in runtime_path_hints:
                    sys.stderr.write(f"  Runtime hint: {r_hint}\n")
                if rolled_back:
                    sys.stderr.write(
                        f"  Rolled back {len(rolled_back_files)} managed file(s) to clean HEAD state.\n"
                    )
            return 1

    project_registry_res: Optional[Dict[str, Any]] = None
    if opts["ensure_project"] or opts["update_project"]:
        project_registry_res = onboard_mod.ensure_project_registered(
            ws,
            config_dir=install_ctx["config_dir_path"],
            default_branch=topology.active_base_branch,
            dry_run=dry_run,
            update=True,
        )

    return verification_res, project_registry_res


def commit_and_open_pr(
    ws: Path,
    topology: Any,
    opts: Dict[str, Any],
    runtime_ctx: Dict[str, Any],
    install_ctx: Dict[str, Any],
    onboard_mod: Any,
) -> Union[int, Dict[str, Any]]:
    """Commit onboarded files and create or reuse a GitHub Pull Request when requested."""
    dry_run = opts["dry_run"]
    json_output = opts["json_output"]
    commit = opts["commit"]
    open_pr = opts["open_pr"]
    is_refresh_mode = bool(opts["refresh"] or runtime_ctx["was_previously_onboarded"])

    commit_created = False
    commit_sha: Optional[str] = None
    if (commit or open_pr) and not dry_run:
        commit_created, commit_sha, commit_err = onboard_mod.commit_onboarded_files(
            ws,
            subproject=opts["subproject"],
            include_legacy_agent=bool(install_ctx["harm_res"].legacy_agent_dir_found),
            refresh=is_refresh_mode,
        )
        if commit_err:
            return onboard_mod._emit_onboard_error(f"Failed to commit onboarded files: {commit_err}", ws, json_output)

    pr_created = False
    pr_reused = False
    pr_url: Optional[str] = None
    pr_msg: Optional[str] = None

    if open_pr:
        if dry_run:
            pr_msg = f"[dry-run] Would push to '{topology.push_target_remote}' and create PR against '{topology.pr_target_repo}' ({topology.pr_base_branch})"
        else:
            push_cmd = ["git", "push", "-u", topology.push_target_remote or "origin", topology.current_branch]
            try:
                onboard_mod.subprocess.run(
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

            fork_owner: Optional[str] = None
            if topology.requires_fork:
                if topology.pr_head_branch and ":" in topology.pr_head_branch:
                    fork_owner = topology.pr_head_branch.split(":", 1)[0]
                elif topology.authenticated_user:
                    fork_owner = topology.authenticated_user
                elif "fork" in topology.remotes and topology.remotes["fork"].owner:
                    fork_owner = topology.remotes["fork"].owner
            existing_pr = onboard_mod._find_existing_open_pr(
                ws,
                topology.current_branch,
                topology.pr_target_repo,
                fork_owner=fork_owner,
                requires_fork=topology.requires_fork,
            )
            if existing_pr is not None:
                pr_num, existing_url = existing_pr
                pr_created = True
                pr_reused = True
                pr_url = existing_url
                pr_msg = f"Reused existing open PR #{pr_num}: {existing_url}"
            else:
                title = (
                    "chore: refresh agyis-harness onboarding"
                    if is_refresh_mode
                    else "chore: onboard workspace to Agyis Harness"
                )
                skills_list = install_ctx["skills_list"]
                body = (
                    f"Onboards `{ws.name}` to the Agyis Harness runtime.\n\n"
                    f"- Harmonized `.agents/` structure\n"
                    f"- Tagged AGYIS-HARNESS invariant rules injected\n"
                    f"- Stack skills provisioned: {', '.join(skills_list) if skills_list else 'inherited from global plugin'}\n"
                )
                ok, res_str = onboard_mod.create_pull_request(
                    topology=topology,
                    title=title,
                    body=body,
                    draft=False,
                    base=topology.pr_base_branch,
                )
                pr_created = ok
                pr_msg = res_str
                if not ok:
                    return onboard_mod._emit_onboard_error(
                        f"Failed to create pull request: {res_str}",
                        ws,
                        json_output,
                        pr_opened=False,
                        pr_message=res_str,
                    )
                pr_url = res_str

    return {
        "commit_created": commit_created,
        "commit_sha": commit_sha,
        "pr_created": pr_created,
        "pr_reused": pr_reused,
        "pr_url": pr_url,
        "pr_msg": pr_msg,
    }
