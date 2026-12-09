# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Onboarding Diagnostics, Visibility-Aware Privacy Shield & Issue Reporting (v1.2.2).

Collects structured onboarding diagnostics without ever enumerating `.dirtyroom/`,
resolves target repository visibility (fail-closed to `private`), applies strict
`Private -> OSS` or cross-linked `OSS -> OSS` sanitization, synthesizes optional
`tempfile.TemporaryDirectory()` MRE snippets, and previews/submits GitHub issues
via `gh issue create` (`dry_run=True` default).
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from typing import Any, Dict, Mapping, Optional, Tuple, Union

from harness.delivery.git_topology import GitTopology, GitTopologyProbe
from harness.delivery.onboard_report_render import (
    DEFAULT_TARGET_REPO,
    _assemble_report_payload,
    _extract_repo_slug,
    _format_raw_report_body,
    _mre_manifest_setup,
    _scrub_private_identifiers,
    synthesize_mre_snippet,
)
from harness.runtime.engine_checks import check_package_engines
from harness.runtime.hygiene_checks import (
    check_duplicate_skills,
    check_hooks_health,
    check_workspace_readiness,
)
from harness.telemetry.redaction import sanitize_crosstalk_payload


def _probe_systemd_summary() -> Dict[str, Any]:
    """Return a fast, bounded systemd availability summary."""
    systemctl_bin = shutil.which("systemctl")
    if not systemctl_bin:
        return {"available": False, "version": None}
    try:
        proc = subprocess.run(
            [systemctl_bin, "--version"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=1.5,
            check=False,
        )
        first_line = (proc.stdout or "").splitlines()[0].strip() if proc.stdout else ""
        return {"available": proc.returncode == 0, "version": first_line or None}
    except (OSError, subprocess.SubprocessError):
        return {"available": True, "version": None}


def _probe_git_short_sha(ws: Path) -> Optional[str]:
    """Resolve current HEAD short SHA cleanly without raising."""
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ws,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=2.0,
            check=False,
        )
        if proc.returncode == 0:
            sha = proc.stdout.strip()
            return sha or None
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _read_test_manifest_summary(subproject_path: Path) -> Dict[str, Any]:
    """Summarize `.agyis/test_manifest.json` if present."""
    manifest_file = subproject_path / ".agyis" / "test_manifest.json"
    if not manifest_file.is_file():
        return {"exists": False, "path": str(manifest_file)}
    try:
        data = json.loads(manifest_file.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return {"exists": True, "path": str(manifest_file), "valid": False, "error": str(exc)}
    if not isinstance(data, dict):
        return {"exists": True, "path": str(manifest_file), "valid": False, "error": "manifest root is not an object"}
    scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
    tiers = data.get("tiers") if isinstance(data.get("tiers"), dict) else {}
    return {
        "exists": True,
        "valid": True,
        "path": str(manifest_file),
        "framework": data.get("framework") or data.get("test_framework"),
        "package_manager": data.get("package_manager"),
        "manifest_type": data.get("manifest_type"),
        "script_keys": sorted(str(k) for k in scripts.keys()),
        "tier_keys": sorted(str(k) for k in tiers.keys()),
    }


def collect_onboard_diagnostics(
    workspace: Union[Path, str],
    *,
    subproject: Optional[str] = None,
    config_dir: Optional[Union[Path, str]] = None,
    upstream_remote: Optional[str] = None,
    last_failure_trace: Optional[str] = None,
    include_doctor: bool = True,
) -> Dict[str, Any]:
    """
    Collect onboarding diagnostics for a workspace without ever enumerating `.dirtyroom/`.

    Aggregates harness version, Python runtime, OS/systemd summary, targeted doctor checks
    (`engine_checks`, `duplicate_skills`, `hooks_health`), `GitTopologyProbe` metadata,
    `.agyis/test_manifest.json` summary, and optional caller-supplied failure trace.
    """
    import harness

    ws = Path(workspace).expanduser().resolve()
    subproject_path = (ws / subproject).resolve() if subproject else ws
    cfg_path = Path(config_dir).expanduser().resolve() if config_dir else None

    topology_dict: Dict[str, Any]
    short_sha: Optional[str] = None
    try:
        topo: GitTopology = GitTopologyProbe.probe(ws, upstream_remote=upstream_remote, dry_run=True)
        topology_dict = topo.to_dict()
        # Never surface .dirtyroom/ paths inside auto-collected diagnostics.
        for list_key in ("untracked_files", "modified_files"):
            raw_list = topology_dict.get(list_key)
            if isinstance(raw_list, list):
                topology_dict[list_key] = [
                    item for item in raw_list if ".dirtyroom" not in str(item).lower()
                ]
        short_sha = _probe_git_short_sha(ws)
        topology_dict["is_git_repo"] = True
        topology_dict["short_sha"] = short_sha
        topology_dict["repo_slug"] = _extract_repo_slug(topo)
    except Exception as exc:
        topology_dict = {
            "is_git_repo": False,
            "workspace": str(ws),
            "error": str(exc),
            "remotes": {},
            "current_branch": None,
            "active_base_branch": None,
            "short_sha": None,
            "repo_slug": None,
        }

    if include_doctor:
        engine_chk = check_package_engines(subproject_path)
        dup_skills = check_duplicate_skills(workspace_root=subproject_path, config_dir=cfg_path)
        hooks_chk = check_hooks_health()
    else:
        engine_chk = {"status": "SKIPPED", "details": "Doctor checks skipped."}
        dup_skills = {"status": "SKIPPED", "duplicates": []}
        hooks_chk = {"status": "SKIPPED", "failures": []}
    readiness = check_workspace_readiness(subproject_path, git_root=ws)

    return {
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "workspace": str(ws),
        "subproject": subproject,
        "subproject_path": str(subproject_path),
        "agyis_version": str(getattr(harness, "__version__", "unknown")),
        "python_runtime": {
            "version": platform.python_version(),
            "implementation": platform.python_implementation(),
            "executable": sys.executable,
        },
        "os_summary": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "systemd": _probe_systemd_summary(),
        },
        "doctor_checks": {
            "engine_checks": engine_chk,
            "duplicate_skills": dup_skills,
            "hooks_health": hooks_chk,
        },
        "readiness": readiness,
        "readiness_warnings": list(readiness.get("warnings") or []),
        "topology": topology_dict,
        "test_manifest": _read_test_manifest_summary(subproject_path),
        "last_failure_trace": str(last_failure_trace) if last_failure_trace else None,
    }


def detect_target_visibility(
    workspace: Optional[Union[Path, str]] = None,
    *,
    repo_slug: Optional[str] = None,
    explicit_visibility: Optional[str] = None,
    topology: Optional[Any] = None,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """
    Detect whether the diagnosed repository is `private` or `oss` (`isPrivate`).

    Respects explicit `--visibility {private,oss}` when provided; otherwise inspects
    `gh repo view <owner/repo> --json isPrivate` and **fails closed to `private`**
    whenever `gh` is missing, offline, errored, or no GitHub slug is available.
    """
    resolved_slug = repo_slug.strip() if isinstance(repo_slug, str) and repo_slug.strip() else None
    if not resolved_slug and topology is not None:
        resolved_slug = _extract_repo_slug(topology)

    if explicit_visibility is not None and str(explicit_visibility).strip():
        norm = str(explicit_visibility).strip().lower()
        if norm not in ("private", "oss"):
            raise ValueError(f"Unsupported visibility tier: {explicit_visibility!r}. Choose 'private' or 'oss'.")
        return {
            "visibility": norm,
            "is_private": norm == "private",
            "source": "explicit",
            "repo_slug": resolved_slug,
            "reason": f"Explicit --visibility {norm}",
        }

    if not resolved_slug and workspace is not None:
        try:
            probed = GitTopologyProbe.probe(Path(workspace).expanduser().resolve(), dry_run=True)
            resolved_slug = _extract_repo_slug(probed)
        except Exception:
            resolved_slug = None

    if not resolved_slug:
        return {
            "visibility": "private",
            "is_private": True,
            "source": "fail_closed",
            "repo_slug": None,
            "reason": "No GitHub owner/repo remote detected; failing closed to private.",
        }

    try:
        proc = subprocess.run(
            ["gh", "repo", "view", resolved_slug, "--json", "isPrivate"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (FileNotFoundError, OSError, subprocess.SubprocessError) as exc:
        return {
            "visibility": "private",
            "is_private": True,
            "source": "fail_closed",
            "repo_slug": resolved_slug,
            "reason": f"gh repo view unavailable ({exc}); failing closed to private.",
        }

    if proc.returncode != 0:
        err_detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        return {
            "visibility": "private",
            "is_private": True,
            "source": "fail_closed",
            "repo_slug": resolved_slug,
            "reason": f"gh repo view failed ({err_detail}); failing closed to private.",
        }

    try:
        payload = json.loads(proc.stdout or "{}")
    except (json.JSONDecodeError, ValueError):
        return {
            "visibility": "private",
            "is_private": True,
            "source": "fail_closed",
            "repo_slug": resolved_slug,
            "reason": "Malformed JSON from gh repo view; failing closed to private.",
        }

    is_priv = payload.get("isPrivate") if isinstance(payload, dict) else None
    if is_priv is False:
        return {
            "visibility": "oss",
            "is_private": False,
            "source": "gh_repo_view",
            "repo_slug": resolved_slug,
            "reason": "GitHub repository reported isPrivate=false.",
        }

    return {
        "visibility": "private",
        "is_private": True,
        "source": "gh_repo_view" if is_priv is True else "fail_closed",
        "repo_slug": resolved_slug,
        "reason": "GitHub repository reported isPrivate=true." if is_priv is True else "Missing isPrivate field; failing closed to private.",
    }


def build_onboard_report(
    workspace: Union[Path, str],
    *,
    diagnostics: Optional[Mapping[str, Any]] = None,
    visibility: Optional[str] = None,
    target_repo: str = DEFAULT_TARGET_REPO,
    issue_title: Optional[str] = None,
    include_mre: bool = False,
    last_failure_trace: Optional[str] = None,
    subproject: Optional[str] = None,
    config_dir: Optional[Union[Path, str]] = None,
    upstream_remote: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Build a visibility-aware, redacted onboarding issue report and `gh issue create` preview.

    Hard-blocks report generation (`dirtyroom_leakage`, `blocked=True`) whenever `.dirtyroom/`
    appears in attached diagnostics, failure trace, or MRE.
    """
    ws = Path(workspace).expanduser().resolve()
    diag = dict(diagnostics) if diagnostics is not None else collect_onboard_diagnostics(
        ws,
        subproject=subproject,
        config_dir=config_dir,
        upstream_remote=upstream_remote,
        last_failure_trace=last_failure_trace,
    )
    if last_failure_trace and not diag.get("last_failure_trace"):
        diag["last_failure_trace"] = str(last_failure_trace)

    vis_info = detect_target_visibility(
        ws,
        explicit_visibility=visibility,
        topology=diag.get("topology"),
    )
    eff_vis = vis_info["visibility"]
    is_private = eff_vis == "private"
    vis_badge = "Private -> OSS" if is_private else "OSS -> OSS"

    mre_snippet = synthesize_mre_snippet(diag, visibility=eff_vis) if include_mre else None
    raw_body, cross_link_line = _format_raw_report_body(diag, visibility=eff_vis, mre_snippet=mre_snippet)

    raw_dirtyroom = ".dirtyroom" in raw_body.lower()
    if mre_snippet and ".dirtyroom" in mre_snippet.lower():
        raw_dirtyroom = True
    if diag.get("last_failure_trace") and ".dirtyroom" in str(diag.get("last_failure_trace")).lower():
        raw_dirtyroom = True

    priv_scrubbed = 0
    working_body = raw_body
    if is_private:
        working_body, priv_scrubbed = _scrub_private_identifiers(working_body, diag)

    redacted_body, audit = sanitize_crosstalk_payload(
        working_body,
        source_ws=ws,
        strict=is_private,
    )
    return _assemble_report_payload(
        ws,
        diag,
        vis_info,
        target_repo=target_repo,
        issue_title=issue_title,
        mre_snippet=mre_snippet,
        cross_link_line=cross_link_line,
        redacted_body=redacted_body,
        audit=audit,
        raw_dirtyroom=raw_dirtyroom,
        priv_scrubbed=priv_scrubbed,
    )


def submit_onboard_issue(
    report: Mapping[str, Any],
    *,
    dry_run: bool = True,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """
    Preview or execute `gh issue create` for a validated onboarding report.

    Never invokes `gh` when `dry_run=True` or when preflight blocked the report
    (for example `dirtyroom_leakage`).
    """
    if report.get("blocked") or not report.get("can_submit", False):
        return {
            "success": False,
            "submitted": False,
            "dry_run": bool(dry_run),
            "blocked": True,
            "error_code": report.get("error_code") or "dirtyroom_leakage",
            "error": report.get("error") or "Issue submission blocked by Privacy & Safety Shield.",
            "target_repo": report.get("target_repo", DEFAULT_TARGET_REPO),
            "issue_title": report.get("issue_title", ""),
            "issue_url": None,
        }

    if dry_run:
        return {
            "success": True,
            "submitted": False,
            "dry_run": True,
            "blocked": False,
            "target_repo": report.get("target_repo", DEFAULT_TARGET_REPO),
            "issue_title": report.get("issue_title", ""),
            "gh_command": list(report.get("gh_command") or []),
            "gh_command_str": str(report.get("gh_command_str") or ""),
            "issue_url": None,
            "message": "Dry-run preview only; pass --submit-issue to execute gh issue create.",
        }

    cmd = list(report.get("gh_command") or [])
    if not cmd:
        return {"success": False, "submitted": False, "dry_run": False, "blocked": True, "error_code": "missing_command", "error": "No gh issue create command available.", "issue_url": None}

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, check=False)
    except FileNotFoundError:
        return {"success": False, "submitted": False, "dry_run": False, "blocked": False, "error_code": "gh_not_found", "error": "gh CLI not found on PATH.", "issue_url": None}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"success": False, "submitted": False, "dry_run": False, "blocked": False, "error_code": "gh_exec_error", "error": str(exc), "issue_url": None}

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"gh exited with {proc.returncode}").strip()
        return {"success": False, "submitted": False, "dry_run": False, "blocked": False, "error_code": "gh_submit_failed", "error": err, "issue_url": None}

    issue_url = (proc.stdout or "").strip().splitlines()[-1].strip() if proc.stdout and proc.stdout.strip() else None
    return {
        "success": True, "submitted": True, "dry_run": False, "blocked": False,
        "target_repo": report.get("target_repo", DEFAULT_TARGET_REPO),
        "issue_title": report.get("issue_title", ""),
        "issue_url": issue_url,
        "message": f"Created GitHub issue: {issue_url}" if issue_url else "Created GitHub issue.",
    }


def run_onboard_diagnostic_pipeline(
    workspace: Union[Path, str],
    *,
    subproject: Optional[str] = None,
    config_dir: Optional[Union[Path, str]] = None,
    upstream_remote: Optional[str] = None,
    diagnose: bool = False,
    report: bool = False,
    visibility: Optional[str] = None,
    mre: bool = False,
    submit_issue: bool = False,
    issue_title: Optional[str] = None,
    target_repo: str = DEFAULT_TARGET_REPO,
    last_failure_trace: Optional[str] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Run `--diagnose` / `--report` / `--submit-issue` pipeline and return `(exit_code, payload)`."""
    ws = Path(workspace).expanduser().resolve()
    diagnostics = collect_onboard_diagnostics(
        ws, subproject=subproject, config_dir=config_dir,
        upstream_remote=upstream_remote, last_failure_trace=last_failure_trace,
    )
    if report or submit_issue:
        report_res = build_onboard_report(
            ws, diagnostics=diagnostics, visibility=visibility, target_repo=target_repo,
            issue_title=issue_title, include_mre=mre, last_failure_trace=last_failure_trace,
            subproject=subproject, config_dir=config_dir, upstream_remote=upstream_remote,
        )
        submit_res = submit_onboard_issue(report_res, dry_run=not submit_issue)
        payload = {**report_res, "mode": "submit" if submit_issue else "report", "submission": submit_res}
        return (0 if (report_res.get("success") and submit_res.get("success")) else 1), payload

    vis_info = detect_target_visibility(ws, explicit_visibility=visibility, topology=diagnostics.get("topology"))
    return 0, {
        "success": True, "workspace": str(ws), "mode": "diagnose",
        "visibility": vis_info["visibility"], "visibility_info": vis_info, "diagnostics": diagnostics,
    }


__all__ = [
    "DEFAULT_TARGET_REPO",
    "build_onboard_report",
    "collect_onboard_diagnostics",
    "detect_target_visibility",
    "run_onboard_diagnostic_pipeline",
    "submit_onboard_issue",
    "synthesize_mre_snippet",
]
