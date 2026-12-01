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
    harmonize_workspace,
    install_workspace,
    purge_build_caches,
    verify_zero_git_pollution,
)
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
    refresh: bool = False,
) -> int:
    """
    Onboards a repository to the Agyis harness runtime.

    Probes git remote topology, runs legacy harmonization and pruning,
    provisions decoupled stack & role modular skills, configures exclusions,
    and optionally opens a GitHub Pull Request against the active base branch.
    """
    opts = parse_onboard_options(
        workspace,
        lang=lang, role=role, subproject=subproject, skills=skills,
        prune_legacy=prune_legacy, no_prune=no_prune, allow_dirty=allow_dirty,
        create_branch=create_branch, purge_caches=purge_caches, no_cache_purge=no_cache_purge,
        dry_run=dry_run, json_output=json_output, open_pr=open_pr,
        upstream_remote=upstream_remote, base_branch=base_branch, config_dir=config_dir,
        verify=verify, no_verify=no_verify, commit=commit, rea=rea,
        experimental_rea=experimental_rea, ensure_project=ensure_project,
        update_project=update_project, diagnose=diagnose, report=report,
        visibility=visibility, mre=mre, submit_issue=submit_issue, issue_title=issue_title,
        target_repo=target_repo, last_failure_trace=last_failure_trace,
        widget=widget, surface=surface, artifact_dir=artifact_dir, refresh=refresh,
        default_target_repo=DEFAULT_TARGET_REPO,
    )
    target_path = opts["target_path"]
    lang = opts["lang"]
    role = opts["role"]
    subproject = opts["subproject"]
    skills = opts["skills"]
    effective_prune = opts["effective_prune"]
    allow_dirty = opts["allow_dirty"]
    create_branch = opts["create_branch"]
    effective_purge_caches = opts["effective_purge_caches"]
    dry_run = opts["dry_run"]
    json_output = opts["json_output"]
    open_pr = opts["open_pr"]
    upstream_remote = opts["upstream_remote"]
    base_branch = opts["base_branch"]
    config_dir = opts["config_dir"]
    verify = opts["verify"]
    no_verify = opts["no_verify"]
    commit = opts["commit"]
    rea = opts["rea"]
    experimental_rea = opts["experimental_rea"]
    ensure_project = opts["ensure_project"]
    update_project = opts["update_project"]
    diagnose = opts["diagnose"]
    report = opts["report"]
    visibility = opts["visibility"]
    mre = opts["mre"]
    submit_issue = opts["submit_issue"]
    issue_title = opts["issue_title"]
    target_repo = opts["target_repo"]
    last_failure_trace = opts["last_failure_trace"]
    widget = opts["widget"]
    surface = opts["surface"]
    artifact_dir = opts["artifact_dir"]
    refresh = opts["refresh"]

    ws = target_path.resolve()
    if not ws.exists() or not ws.is_dir():
        return _emit_onboard_error(f"Workspace directory does not exist: {ws}", ws, json_output)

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
        return _emit_onboard_error(str(exc), ws, json_output)

    resolved_base_ref: Optional[str] = None
    if base_branch:
        resolved_base_ref = resolve_explicit_base_branch(ws, base_branch)
        if resolved_base_ref is None:
            return _emit_onboard_error(
                f"Specified --base-branch '{base_branch}' was not found locally or on origin.",
                ws,
                json_output,
            )
        topology.pr_base_branch = base_branch
        topology.active_base_branch = base_branch

    # 2-3. Self-referential harness host & auxiliary clone checks
    for flag_key, flag_val, msg in (
        ("is_harness_host", topology.is_harness_host, "Notice: Workspace is the Agyis harness host repository. Skipping self-referential onboarding."),
        ("is_auxiliary_clone", topology.is_auxiliary_clone, "Notice: Workspace is an auxiliary clone. Skipping duplicate onboarding."),
    ):
        if flag_val:
            if json_output:
                print(json.dumps({"success": True, "workspace": str(ws), flag_key: True, "message": msg, "topology": topology.to_dict()}, indent=2))
            else:
                print(theme.badge("WARN", msg))
            return 0

    # 4. Working tree dirty safety check
    safety_patch_path: Optional[str] = None
    untracked_warning: Optional[str] = None
    if topology.is_dirty:
        if not allow_dirty:
            return _emit_onboard_error(
                "Working tree has uncommitted changes. Stash/commit your changes or use --allow-dirty.",
                ws,
                json_output,
                is_dirty=True,
            )

        non_harness_untracked = filter_non_harness_untracked(ws, topology.untracked_files, subproject)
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
                configure_git_exclude(ws)
            except OSError as exc:
                _logger.debug("configure_git_exclude skipped before safety patch: %s", exc)
            safety_patch_path = record_pre_onboard_safety_patch(ws)

    # 5. Dedicated branch isolation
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
                checkout_err = checkout_onboarding_branch(ws, branch_name, resolved_base_ref or "HEAD")
                if checkout_err:
                    return _emit_onboard_error(f"Failed to checkout branch '{branch_name}': {checkout_err}", ws, json_output)
                topology.apply_checked_out_branch(branch_name)
                switched_branch = True

    # 6. Monorepo subproject path resolution & pre-flight checks
    subproject_path = (ws / subproject).resolve() if subproject else ws
    if subproject and not subproject_path.is_dir():
        return _emit_onboard_error(f"Subproject directory '{subproject}' does not exist in {ws}", ws, json_output)

    was_previously_onboarded = (
        (subproject_path / "AGENTS.md").is_file()
        and (subproject_path / ".agyis" / "test_manifest.json").is_file()
    )
    persisted_cfg = load_workspace_config_overrides(ws, subproject_path)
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
    explicit_role = (
        "none"
        if explicit_role_raw and explicit_role_raw.lower() == "none"
        else explicit_role_raw
    )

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
            exclude_file = configure_git_exclude(ws)
            _ensure_turbo_cache_excluded(exclude_file, subproject=subproject)
        except OSError as exc:
            _logger.debug("configure_git_exclude skipped: %s", exc)

    should_verify = bool((verify or open_pr) and not no_verify)
    pre_manifest_file = subproject_path / ".agyis" / "test_manifest.json"
    pre_manifest_existed = pre_manifest_file.is_file()
    pre_manifest_bytes: Optional[bytes] = None
    if should_verify and not dry_run and not topology.is_dirty and not allow_dirty and pre_manifest_existed:
        try:
            pre_manifest_bytes = pre_manifest_file.read_bytes()
        except OSError:
            pre_manifest_bytes = None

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
        return _emit_onboard_error(harm_res.message, ws, json_output)

    detected_stacks = detect_workspace_stacks(subproject_path)
    effective_stack = override_stack or (",".join(detected_stacks) if detected_stacks else "generic")
    effective_role = None if role_suppressed else (override_role or detect_workspace_role(subproject_path))

    # 10. Provision skills with decoupled presets or explicit list
    skills_list = select_workspace_skills(
        ws,
        subproject_path,
        skills=skills,
        subproject=subproject,
        override_stack=override_stack,
        override_role=override_role,
        role_suppressed=role_suppressed,
        effective_stack=effective_stack,
        detected_stacks=detected_stacks,
    )

    # 11. Database port collision audit for backend/fullstack roles
    db_check: Optional[Dict[str, Any]] = None
    if effective_role in ("backend", "fullstack"):
        from harness.runtime.hygiene_checks import check_database_port_conflicts

        db_check = check_database_port_conflicts(workspace_root=subproject_path)

    # Filter out skills already supplied by global plugins or standalone config_dir/skills before writing
    plugin_shadowed = collect_global_shadowed_skills(config_dir_path)
    global_skill_count = len(plugin_shadowed)
    skills_to_install = [
        s for s in skills_list if s.strip().lower().replace("_", "-") not in plugin_shadowed
    ]

    install_res = None
    if skills_to_install:
        install_res = install_workspace(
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

    # 12c. Provision REA config, ledger & re-ops skill when REA is active; persist explicit stack/role
    rea_provisioned = False
    if rea_enabled:
        rea_provisioned, _ = provision_workspace_rea(subproject_path, dry_run=dry_run, config_dir=config_dir_path)

    config_changed = False
    if explicit_stack or explicit_role:
        config_changed, _ = persist_workspace_config(
            subproject_path,
            stack=explicit_stack,
            role=explicit_role,
            dry_run=dry_run,
        )

    # 12d. Auto-write .agyis/test_manifest.json idempotently without mutating package.json
    test_manifest_info = run_onboard_test_manifest_sync(
        subproject_path,
        dry_run=dry_run,
        stack=effective_stack,
        role="none" if role_suppressed else effective_role,
    )
    readiness_warnings = collect_onboard_readiness_warnings(
        engine_check,
        db_check,
        test_manifest_info,
        untracked_warning,
        subproject_path=subproject_path,
        git_root=ws,
    )
    runtime_path_hints = _collect_scoped_runtime_path_hints(ws, subproject_path, engine_check)
    for r_hint in runtime_path_hints:
        if r_hint not in readiness_warnings:
            readiness_warnings.append(r_hint)

    # 13a. Optional native test verification gate before commit / PR
    verification_res: Optional[Dict[str, Any]] = None
    if should_verify:
        verification_res = run_onboard_verification(
            subproject_path,
            dry_run=dry_run,
            manifest=test_manifest_info,
        )
        if not verification_res.get("passed", False):
            rolled_back_files: List[str] = []
            rolled_back = False
            if not dry_run and not topology.is_dirty and not allow_dirty:
                rolled_back_files = _rollback_clean_onboard_mutations(
                    ws,
                    subproject_path,
                    subproject=subproject,
                    pre_manifest_existed=pre_manifest_existed,
                    pre_manifest_bytes=pre_manifest_bytes,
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
                sys.stderr.write(theme.badge("FAIL", f"Error: {err_msg}", stream=sys.stderr) + "\n")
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
    is_refresh_mode = bool(refresh or was_previously_onboarded)
    commit_created = False
    commit_sha: Optional[str] = None
    if (commit or open_pr) and not dry_run:
        commit_created, commit_sha, commit_err = commit_onboarded_files(
            ws,
            subproject=subproject,
            include_legacy_agent=bool(harm_res.legacy_agent_dir_found),
            refresh=is_refresh_mode,
        )
        if commit_err:
            return _emit_onboard_error(f"Failed to commit onboarded files: {commit_err}", ws, json_output)

    # 13c. Pull Request creation / reuse if requested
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

            fork_owner: Optional[str] = None
            if topology.requires_fork:
                if topology.pr_head_branch and ":" in topology.pr_head_branch:
                    fork_owner = topology.pr_head_branch.split(":", 1)[0]
                elif topology.authenticated_user:
                    fork_owner = topology.authenticated_user
                elif "fork" in topology.remotes and topology.remotes["fork"].owner:
                    fork_owner = topology.remotes["fork"].owner
            existing_pr = _find_existing_open_pr(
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
                body = (
                    f"Onboards `{ws.name}` to the Agyis Harness runtime.\n\n"
                    f"- Harmonized `.agents/` structure\n"
                    f"- Tagged AGYIS-HARNESS invariant rules injected\n"
                    f"- Stack skills provisioned: {', '.join(skills_list) if skills_list else 'inherited from global plugin'}\n"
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
                if not ok:
                    return _emit_onboard_error(
                        f"Failed to create pull request: {res_str}",
                        ws,
                        json_output,
                        pr_opened=False,
                        pr_message=res_str,
                    )
                pr_url = res_str

    polluting_files = verify_zero_git_pollution(ws)
    refresh_changed = bool(
        harm_res.modified
        or (install_res and install_res.skills_installed)
        or pruned_skills
        or (rule_dedup_res or {}).get("pruned_files")
        or rea_provisioned
        or config_changed
        or (test_manifest_info and not test_manifest_info.get("unchanged"))
        or purged_caches
        or commit_created
        or switched_branch
    )

    # 14. Return JSON output, widget card, or formatted terminal summary
    return emit_onboard_result(
        ws=ws, subproject_path=subproject_path, subproject=subproject,
        dry_run=dry_run, refresh=refresh, refresh_changed=refresh_changed,
        json_output=json_output, widget=widget, surface=surface, artifact_dir=artifact_dir,
        effective_stack=effective_stack, effective_role=effective_role, rea_enabled=rea_enabled,
        topology=topology, harm_res=harm_res, skills_list=skills_list,
        pruned_skills=pruned_skills, global_skill_count=global_skill_count,
        purged_caches=purged_caches, skipped_caches=skipped_caches,
        safety_patch_path=safety_patch_path, untracked_warning=untracked_warning,
        created_branch_name=created_branch_name, planned_branch_name=planned_branch_name,
        switched_branch=switched_branch, db_check=db_check, engine_check=engine_check,
        readiness_warnings=readiness_warnings, test_manifest_info=test_manifest_info,
        project_registry_res=project_registry_res, verification_res=verification_res,
        commit_created=commit_created, commit_sha=commit_sha, commit=commit,
        open_pr=open_pr, pr_created=pr_created, pr_reused=pr_reused,
        pr_url=pr_url, pr_msg=pr_msg, polluting_files=polluting_files,
        effective_prune=effective_prune,
    )


__all__ = ["_emit_onboard_error", "_find_existing_open_pr", "_handle_diagnose_or_report", "cmd_onboard"]
