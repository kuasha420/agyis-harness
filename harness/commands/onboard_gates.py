# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Onboarding REA provisioning, native verification gate, and atomic git commit helpers (ADR-031).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

from harness.commands.onboard_helpers import (
    _resolve_workspace_config_file,
    checkout_onboarding_branch,
    collect_global_shadowed_skills,
    filter_non_harness_untracked,
    is_harness_managed_path,
    load_workspace_config_overrides,
    persist_workspace_config,
    record_pre_onboard_safety_patch,
    resolve_explicit_base_branch,
    resolve_workspace_rea_enabled,
)
from harness.commands.onboard_summary import (
    collect_onboard_readiness_warnings,
    format_readiness_warning,
    print_onboard_summary,
)

_MANIFEST_FILENAMES: Tuple[str, ...] = (
    "package.json",
    "Cargo.toml",
    "src-tauri/Cargo.toml",
    "native/Cargo.toml",
    "pyproject.toml",
    "Makefile",
    "makefile",
)


def _manifest_without_timestamp(data: Any) -> Optional[Dict[str, Any]]:
    """Return a copy of manifest dict without `generated_at` for idempotent diffing."""
    if not isinstance(data, dict):
        return None
    return {k: v for k, v in data.items() if k != "generated_at"}


def _extract_manifest_full_command(manifest_data: Any) -> Optional[str]:
    """Extract `full_command` from generated manifest data (None when no_test_script)."""
    if not isinstance(manifest_data, dict):
        return None
    if "full_command" in manifest_data:
        val = manifest_data.get("full_command")
        return str(val).strip() if isinstance(val, str) and val.strip() else None
    tiers = manifest_data.get("tiers")
    if isinstance(tiers, dict):
        for key in ("tier_2b_full", "tier_3_full"):
            entry = tiers.get(key)
            if isinstance(entry, dict) and entry.get("supported") is not False:
                cmd = entry.get("command")
                if isinstance(cmd, str) and cmd.strip():
                    return cmd.strip()
    scripts = manifest_data.get("scripts")
    if isinstance(scripts, dict):
        cmd = scripts.get("test:full")
        if isinstance(cmd, str) and cmd.strip():
            return cmd.strip()
    return None


def run_onboard_test_manifest_sync(
    subproject_path: Path,
    dry_run: bool = False,
    stack: Optional[str] = None,
    role: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Generate or preview `.agyis/test_manifest.json` idempotently without mutating project manifests."""
    has_known_manifest = any((subproject_path / rel).is_file() for rel in _MANIFEST_FILENAMES)
    if not has_known_manifest:
        return None

    from harness.harmonize.test_runner import harmonize_test_runners

    manifest_path = subproject_path / ".agyis" / "test_manifest.json"
    existing_manifest: Optional[Dict[str, Any]] = None
    if manifest_path.is_file():
        try:
            parsed = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                existing_manifest = parsed
        except (OSError, json.JSONDecodeError, ValueError):
            existing_manifest = None

    res = harmonize_test_runners(
        subproject_path,
        dry_run=dry_run,
        apply=not dry_run,
        backup=False,
        mutate_package_json=False,
        write_manifest=False,
        stack=stack,
        role=role,
    )
    manifest_path = res.manifest_path or manifest_path
    new_manifest = res.manifest_data if isinstance(res.manifest_data, dict) else None

    semantically_unchanged = (
        existing_manifest is not None
        and new_manifest is not None
        and _manifest_without_timestamp(existing_manifest) == _manifest_without_timestamp(new_manifest)
    )
    if not dry_run and new_manifest is not None and not semantically_unchanged:
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(
            json.dumps(new_manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    return {
        "generated": (not dry_run) and manifest_path.is_file(),
        "planned": bool(dry_run),
        "unchanged": bool(semantically_unchanged),
        "path": str(manifest_path),
        "manifest_type": res.audit.manifest_type,
        "framework": res.audit.test_framework,
        "package_manager": res.audit.package_manager,
        "status": new_manifest.get("status") if isinstance(new_manifest, dict) else None,
        "full_command": _extract_manifest_full_command(new_manifest),
        "tiers": new_manifest.get("tiers") if isinstance(new_manifest, dict) else None,
        "scripts": new_manifest.get("scripts") if isinstance(new_manifest, dict) else None,
    }


def _is_windows_platform() -> bool:
    """Return True when running on Windows."""
    return sys.platform == "win32"


def _resolve_win32_token_if_needed(
    run_tokens: Optional[List[str]],
    cmd_env: Optional[Dict[str, str]],
    use_shell: bool,
) -> Optional[List[str]]:
    if not use_shell and run_tokens and _is_windows_platform():
        search_path = cmd_env.get("PATH") if cmd_env is not None and "PATH" in cmd_env else None
        resolved = shutil.which(run_tokens[0], path=search_path)
        if resolved:
            return [resolved, *run_tokens[1:]]
    return run_tokens


def _guard_npx_no_download(
    cmd_tokens: Optional[List[str]],
    clean_cmd: str,
    cmd_env: Optional[Dict[str, str]],
    use_shell: bool,
) -> Tuple[Optional[List[str]], str, Optional[Dict[str, str]]]:
    """Ensure `npx` invocations inside onboard --verify never trigger network downloads."""
    env_out = dict(cmd_env) if cmd_env is not None else None
    if cmd_tokens and Path(cmd_tokens[0]).name == "npx":
        filtered = [tok for tok in cmd_tokens if tok not in ("-y", "--yes")]
        if "--no-install" not in filtered:
            filtered = [filtered[0], "--no-install", *filtered[1:]]
        if env_out is None:
            env_out = os.environ.copy()
        env_out["NPM_CONFIG_YES"] = "false"
        return filtered, " ".join(shlex.quote(t) for t in filtered), env_out

    if use_shell and re.search(r"\bnpx\b", clean_cmd):
        guarded = re.sub(
            r"\bnpx\b(?!\s+--no-install\b)",
            "npx --no-install",
            clean_cmd,
        )
        if env_out is None:
            env_out = os.environ.copy()
        env_out["NPM_CONFIG_YES"] = "false"
        return cmd_tokens, guarded, env_out

    return cmd_tokens, clean_cmd, env_out


def _is_manifest_no_test_script(
    subproject_path: Path,
    manifest_data: Optional[Dict[str, Any]],
    resolved_cmd: Optional[str],
) -> bool:
    """Return True when test_manifest explicitly declares `full_command: None` / `no_test_script`."""
    if not isinstance(manifest_data, dict) or resolved_cmd:
        return False
    if "full_command" in manifest_data and manifest_data.get("full_command") is None:
        return True
    if manifest_data.get("status") == "no_test_script" or manifest_data.get("reason") == "no_test_script":
        return True
    tiers = manifest_data.get("tiers")
    if isinstance(tiers, dict):
        t2b = tiers.get("tier_2b_full")
        if isinstance(t2b, dict) and t2b.get("supported") is False:
            return True
    return False


def run_onboard_verification(
    subproject_path: Path,
    dry_run: bool,
    manifest: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run native workspace test verification when configured, or skip/fail cleanly on unconfigured surfaces."""
    from harness.discovery import detect_project_test_runner, inject_non_interactive_guards
    from harness.discovery_manifest import (
        has_non_python_test_files,
        has_non_python_test_surface,
        has_python_unittest_files,
        read_test_manifest,
        resolve_manifest_full_command,
    )

    manifest_data = manifest if isinstance(manifest, dict) else read_test_manifest(subproject_path)
    manifest_cmd = (
        _extract_manifest_full_command(manifest_data)
        or resolve_manifest_full_command(subproject_path, manifest_data)
        if isinstance(manifest_data, dict)
        else None
    )
    if _is_manifest_no_test_script(subproject_path, manifest_data, manifest_cmd):
        mtype = str((manifest_data or {}).get("manifest_type") or "").strip().lower()
        fw = str((manifest_data or {}).get("framework") or "").strip().lower()
        is_python_manifest = mtype in (
            "pyproject.toml",
            "setup.py",
            "setup.cfg",
            "requirements.txt",
            "pytest.ini",
            "tests",
            "test",
        ) or fw in ("pytest", "unittest")
        has_unconfigured_tests = has_non_python_test_files(subproject_path) or (
            is_python_manifest
            and (
                has_python_unittest_files(subproject_path / "tests")
                or has_python_unittest_files(subproject_path / "test")
            )
        )
        if has_unconfigured_tests:
            return {
                "ran": False,
                "passed": False,
                "skipped": False,
                "status": "no_executable_runner",
                "command": None,
                "exit_code": 1,
                "reason": "no_executable_runner",
                "error": "Test files exist on disk, but test_manifest has no executable test runner command.",
            }
        return {
            "ran": False,
            "passed": True,
            "skipped": True,
            "status": "no_test_script",
            "command": None,
            "reason": "no_test_script",
        }

    runner = manifest_cmd or detect_project_test_runner(subproject_path)
    cmd_tokens: Optional[List[str]] = None
    cmd_env: Optional[Dict[str, str]] = None
    clean_cmd = ""
    use_shell = False

    if runner:
        clean_cmd, cmd_env = inject_non_interactive_guards(runner, cwd=subproject_path)
        if any(tok in clean_cmd for tok in ("&&", "||", ";", "*")):
            use_shell = True
        else:
            cmd_tokens = shlex.split(clean_cmd)
        cmd_tokens, clean_cmd, cmd_env = _guard_npx_no_download(cmd_tokens, clean_cmd, cmd_env, use_shell)
    elif has_python_unittest_files(subproject_path / "tests"):
        runner = "python3 -m unittest discover -s tests"
        clean_cmd, cmd_env = inject_non_interactive_guards(runner, cwd=subproject_path)
        cmd_tokens = [sys.executable, "-m", "unittest", "discover", "-s", "tests"]

    if not runner and not cmd_tokens:
        if has_non_python_test_surface(subproject_path):
            return {
                "ran": False,
                "passed": False,
                "skipped": False,
                "status": "no_executable_runner",
                "command": None,
                "exit_code": 1,
                "reason": "no_executable_runner",
                "error": "Non-Python manifest or test files found, but no executable test runner command resolved.",
            }
        return {"ran": False, "passed": True, "skipped": True, "command": None, "reason": "no_runner_detected"}
    if dry_run:
        return {"ran": False, "passed": True, "skipped": True, "command": runner, "reason": "dry-run"}

    run_tokens = _resolve_win32_token_if_needed(cmd_tokens, cmd_env, use_shell)

    try:
        proc = subprocess.run(
            clean_cmd if use_shell else run_tokens,
            shell=use_shell,
            cwd=subproject_path,
            env=cmd_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=120,
            check=False,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        return {"ran": True, "passed": False, "skipped": False, "command": runner, "exit_code": 1, "error": str(exc)}

    combined_out = "\n".join(
        part.strip() for part in (proc.stdout or "", proc.stderr or "") if part and part.strip()
    )
    out_tail = combined_out.strip()[-500:]
    return {
        "ran": True,
        "passed": proc.returncode == 0,
        "skipped": False,
        "command": runner,
        "exit_code": proc.returncode,
        "error": out_tail if proc.returncode != 0 else None,
    }


def commit_onboarded_files(
    ws: Path,
    subproject: Optional[str],
    include_legacy_agent: bool,
    refresh: bool = False,
) -> Tuple[bool, Optional[str], Optional[str]]:
    """Stage unignored onboarded artifacts (plus tracked-but-excluded configs) and commit atomically."""
    base = Path(subproject) if subproject else Path(".")

    # Check tracked .agyis/config.json and .psl/config.json BEFORE git check-ignore
    cfg_candidates = [
        (base / cfg_rel).as_posix() if base != Path(".") else cfg_rel
        for cfg_rel in (".agyis/config.json", ".psl/config.json")
    ]
    ls_cfg = subprocess.run(
        ["git", "ls-files", "--", *cfg_candidates],
        cwd=ws,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        timeout=10,
        check=False,
    )
    tracked_cfg_paths = [
        line.strip() for line in (ls_cfg.stdout or "").splitlines() if line.strip()
    ] if ls_cfg.returncode == 0 else []

    rels = [
        "AGENTS.md",
        ".agents/rules",
        ".agents/skills",
        ".agents/agents",
        ".agents/ledger",
    ]
    if include_legacy_agent:
        rels.append(".agent")
    candidates = [(base / r).as_posix() if base != Path(".") else r for r in rels]

    ign_proc = subprocess.run(
        ["git", "check-ignore", "--", *candidates],
        cwd=ws,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        timeout=10,
        check=False,
    )
    ignored_set = {
        line.strip().rstrip("/") for line in (ign_proc.stdout or "").splitlines() if line.strip()
    } if ign_proc.returncode in (0, 1) else set()

    stage_paths: List[str] = []
    missing_candidates: List[str] = []
    for cand in candidates:
        if cand in ignored_set:
            continue
        if (ws / cand).exists():
            stage_paths.append(cand)
        else:
            missing_candidates.append(cand)

    if missing_candidates:
        ls_missing = subprocess.run(
            ["git", "ls-files", "--", *missing_candidates],
            cwd=ws,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=10,
            check=False,
        )
        if ls_missing.returncode == 0 and ls_missing.stdout:
            tracked_missing = [
                line.strip() for line in ls_missing.stdout.splitlines() if line.strip()
            ]
            for cand in missing_candidates:
                if any(p == cand or p.startswith(f"{cand}/") for p in tracked_missing):
                    stage_paths.append(cand)

    if not stage_paths and not tracked_cfg_paths:
        return False, None, None

    if stage_paths:
        add_proc = subprocess.run(
            ["git", "add", "-A", "--", *stage_paths],
            cwd=ws,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            check=False,
        )
        if add_proc.returncode != 0:
            return False, None, (add_proc.stderr or add_proc.stdout or "git add failed").strip()

    if tracked_cfg_paths:
        add_u_proc = subprocess.run(
            ["git", "add", "-u", "--", *tracked_cfg_paths],
            cwd=ws,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            check=False,
        )
        if add_u_proc.returncode != 0:
            return False, None, (add_u_proc.stderr or add_u_proc.stdout or "git add -u failed").strip()

    diff_cached = subprocess.run(
        ["git", "diff", "--cached", "--quiet"],
        cwd=ws,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=10,
        check=False,
    )
    if diff_cached.returncode == 0:
        return False, None, None

    commit_msg = (
        "chore: refresh agyis-harness onboarding"
        if refresh
        else "chore: onboard workspace to Agyis Harness"
    )
    commit_proc = subprocess.run(
        ["git", "commit", "-m", commit_msg],
        cwd=ws,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=15,
        check=False,
    )
    if commit_proc.returncode != 0:
        return False, None, (commit_proc.stderr or commit_proc.stdout or "git commit failed").strip()

    sha_proc = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=ws,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=10,
        check=False,
    )
    sha = sha_proc.stdout.strip() if sha_proc.returncode == 0 else None
    return True, sha, None


__all__ = [
    "checkout_onboarding_branch",
    "collect_global_shadowed_skills",
    "collect_onboard_readiness_warnings",
    "commit_onboarded_files",
    "filter_non_harness_untracked",
    "format_readiness_warning",
    "is_harness_managed_path",
    "load_workspace_config_overrides",
    "persist_workspace_config",
    "print_onboard_summary",
    "record_pre_onboard_safety_patch",
    "resolve_explicit_base_branch",
    "resolve_workspace_rea_enabled",
    "run_onboard_test_manifest_sync",
    "run_onboard_verification",
]
