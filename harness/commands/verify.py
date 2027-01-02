# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Cleanroom and specification verification CLI command (ADR-028).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any, Dict

from harness.hooks.completion_fence_hook import clear_spec_dirty, is_manifest_verified
from harness.hooks.fence_classifiers import resolve_cleanroom_ledger_path
from harness.utils import theme


def _is_legacy_manifest_file(path: Path) -> bool:
    """Return True when file uses the legacy verified manifest shape rather than typed REA ledger."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    if "evidence_bundle" in data or "reviewed_obligations" in data:
        return False
    return "evidence_hash" in data and "obligations" in data


def _verify_anti_synthetic(args: argparse.Namespace, workspace: Path, is_json: bool) -> int:
    """Runs anti-synthetic and assertion-evasion verification (SM001-SM007).

    Deprecated in v2.3.x (A3): shares the blake2b disk cache with
    `agyis audit aff --tests`; will become an alias in v3.0.
    """
    from harness.test_smells.smell_models import print_ansi_smell_report
    from harness.test_smells.test_smells import audit_workspace_test_smells

    if not is_json:
        print(
            theme.badge(
                "WARN",
                "Deprecation note (v2.3.x): 'agyis verify --anti-synthetic' shares the blake2b cache with "
                "'agyis audit aff --tests' and will become an alias in v3.0.",
                stream=sys.stderr,
            ),
            file=sys.stderr,
        )

    test_path = getattr(args, "test_path", None)
    report = audit_workspace_test_smells(
        target_path=test_path,
        workspace_root=workspace,
        include_assertion_evasion=True,
    )
    if is_json:
        payload = report.to_dict()
        payload["status"] = "verified" if report.passed else "failed"
        payload["anti_synthetic"] = True
        print(json.dumps(payload, indent=2))
    else:
        print_ansi_smell_report(report)
        if report.passed:
            print(theme.badge("PASS", "Anti-synthetic & assertion-evasion verification passed."))
        else:
            print(
                theme.badge(
                    "FAIL",
                    f"Anti-synthetic verification failed ({len(report.hard_rejections)} hard rejection(s)).",
                    stream=sys.stderr,
                ),
                file=sys.stderr,
            )
    return 0 if report.passed else 1


def _verify_sync(args: argparse.Namespace, workspace: Path, is_json: bool) -> int:
    """Promotes declarative cleanroom specs and fixtures into a validated REA 6.9.0 ledger."""
    from harness.cleanroom.ledger_sync import sync_obligation_ledger

    fixtures_dir = getattr(args, "fixtures_dir", None)
    out_path = getattr(args, "out", None)
    dry_run = bool(getattr(args, "dry_run", False))
    result = sync_obligation_ledger(
        workspace,
        fixtures_dir=Path(fixtures_dir) if fixtures_dir is not None else None,
        out_path=Path(out_path) if out_path is not None else None,
        dry_run=dry_run,
    )
    if is_json:
        print(json.dumps(result, indent=2))
    elif result["success"]:
        verb = "Dry-run validated" if dry_run else "Synced"
        print(
            theme.badge(
                "PASS",
                (
                    f"{verb} obligation ledger at {result['out_path']} "
                    f"({result['specs_count']} specs, {result['fixtures_count']} fixtures, "
                    f"{result['resolved_unknowns_count']} resolved unknowns)."
                ),
            )
        )
    else:
        print(
            theme.badge("FAIL", f"Ledger sync failed: {result.get('reason', 'unknown error')}", stream=sys.stderr),
            file=sys.stderr,
        )
    if result["success"] and not dry_run:
        try:
            clear_spec_dirty(clear_all=True)
        except OSError:
            pass
    return 0 if result["success"] else 1


def _verify_scaffold(workspace: Path, is_json: bool) -> int:
    """Scaffolds a typed obligation ledger adhering to REA 6.9.0."""
    ledger_path = workspace / ".agents" / "ledger" / "obligation_ledger.json"
    from harness.cleanroom.obligation import scaffold_obligation_ledger
    scaffold_obligation_ledger(ledger_path)
    if is_json:
        print(
            json.dumps(
                {
                    "status": "scaffolded",
                    "workspace": str(workspace),
                    "path": str(ledger_path),
                },
                indent=2,
            )
        )
    else:
        print(theme.badge("PASS", f"Scaffolded typed obligation ledger at {ledger_path}"))
    return 0


def _verify_spec(workspace: Path, is_json: bool) -> int:
    """Validates cleanroom specifications in docs/specs/**."""
    specs_dir = workspace / "docs" / "specs"
    spec_files = [p for p in specs_dir.rglob("*") if p.is_file()] if specs_dir.is_dir() else []

    code_exts = {".py", ".ts", ".js", ".rs", ".go", ".sh", ".c", ".cpp"}
    code_specs = [p for p in spec_files if p.suffix.lower() in code_exts]
    if code_specs:
        if is_json:
            print(
                json.dumps(
                    {
                        "status": "failed",
                        "reason": "Executable code files detected inside cleanroom specifications directory.",
                        "workspace": str(workspace),
                        "code_specs": [str(p.relative_to(workspace)) for p in code_specs],
                    },
                    indent=2,
                )
            )
        else:
            print(
                theme.badge(
                    "FAIL",
                    f"Verification failed: Code files detected in docs/specs: {[str(p.name) for p in code_specs]}",
                    stream=sys.stderr,
                ),
                file=sys.stderr,
            )
        return 1

    if is_json:
        print(
            json.dumps(
                {
                    "status": "verified",
                    "workspace": str(workspace),
                    "specs_dir": str(specs_dir) if specs_dir.is_dir() else None,
                    "specs_count": len(spec_files),
                    "spec_files": [str(p.relative_to(workspace)) for p in spec_files],
                },
                indent=2,
            )
        )
    else:
        print(
            theme.badge(
                "PASS",
                f"Cleanroom specifications verified ({len(spec_files)} specifications found in docs/specs/).",
            )
        )
    try:
        clear_spec_dirty(clear_all=True)
    except OSError:
        pass
    return 0


def _verify_rea_delegated(workspace: Path, typed_ledger_path: Path, is_json: bool) -> int:
    """Delegates cleanroom obligation verification to the external REA CLI."""
    try:
        res_build = subprocess.run(
            ["rea", "build-reconstruction-obligation-ledger", str(typed_ledger_path)],
            cwd=str(workspace),
            capture_output=True,
            text=True,
            timeout=30.0,
        )
        if res_build.returncode == 0:
            if is_json:
                print(
                    json.dumps(
                        {
                            "status": "verified",
                            "delegated": "rea",
                            "command": "rea build-reconstruction-obligation-ledger",
                            "output": (res_build.stdout or "").strip(),
                        },
                        indent=2,
                    )
                )
            else:
                if (res_build.stdout or "").strip():
                    print(res_build.stdout.strip())
                print(theme.badge("PASS", "Cleanroom reconstruction verified via REA obligation engine."))
            try:
                clear_spec_dirty(clear_all=True)
            except OSError:
                pass
            return 0

        err_code = res_build.returncode
        err_out = (res_build.stderr or "").strip()
        if is_json:
            print(
                json.dumps(
                    {
                        "status": "failed",
                        "delegated": "rea",
                        "command": "rea build-reconstruction-obligation-ledger",
                        "returncode": err_code,
                        "stderr": err_out,
                    },
                    indent=2,
                )
            )
        else:
            if err_out:
                print(err_out, file=sys.stderr)
            print(
                theme.badge("FAIL", f"Verification failed: REA command returned exit code {err_code}.", stream=sys.stderr),
                file=sys.stderr,
            )
        return err_code if err_code != 0 else 1
    except (OSError, subprocess.TimeoutExpired) as exc:
        if is_json:
            print(
                json.dumps(
                    {
                        "status": "failed",
                        "delegated": "rea",
                        "command": "rea build-reconstruction-obligation-ledger",
                        "error": str(exc),
                    },
                    indent=2,
                )
            )
        else:
            print(theme.badge("FAIL", f"Verification failed: REA execution error: {exc}", stream=sys.stderr), file=sys.stderr)
        return 1


def _verify_native_ledger(workspace: Path, is_json: bool) -> int:
    """Validates native cleanroom obligation ledger/manifest and specifications."""
    target_ledger = resolve_cleanroom_ledger_path(workspace)
    ledger_exists = target_ledger is not None and target_ledger.is_file()
    if not ledger_exists:
        if is_json:
            print(
                json.dumps(
                    {
                        "status": "failed",
                        "reason": (
                            "No cleanroom obligation ledger or manifest found "
                            "(.agents/ledger/obligation_ledger.json, obligations.json, or manifest.json)."
                        ),
                        "workspace": str(workspace),
                        "manifest": None,
                        "manifest_verified": False,
                    },
                    indent=2,
                )
            )
        else:
            print(
                theme.badge(
                    "FAIL",
                    "Verification failed: No cleanroom obligation ledger or manifest found "
                    "(run 'agyis verify --scaffold' or 'agyis verify --spec').",
                    stream=sys.stderr,
                ),
                file=sys.stderr,
            )
        return 1

    manifest_verified = is_manifest_verified(workspace)
    if ledger_exists and not manifest_verified:
        if is_json:
            print(
                json.dumps(
                    {
                        "status": "failed",
                        "reason": f"Ledger at {target_ledger} exists but failed formal cleanroom verification.",
                        "workspace": str(workspace),
                        "manifest": str(target_ledger),
                        "manifest_verified": False,
                    },
                    indent=2,
                )
            )
        else:
            print(
                theme.badge("FAIL", f"Verification failed: Ledger at {target_ledger} exists but is invalid.", stream=sys.stderr),
                file=sys.stderr,
            )
        return 1

    specs_dir = workspace / "docs" / "specs"
    spec_files = [p for p in specs_dir.rglob("*") if p.is_file()] if specs_dir.is_dir() else []

    if is_json:
        print(
            json.dumps(
                {
                    "status": "verified",
                    "workspace": str(workspace),
                    "manifest_path": str(target_ledger) if ledger_exists else None,
                    "manifest_verified": manifest_verified,
                    "specs_dir": str(specs_dir) if specs_dir.is_dir() else None,
                    "specs_count": len(spec_files),
                    "spec_files": [str(p.relative_to(workspace)) for p in spec_files],
                },
                indent=2,
            )
        )
    else:
        manifest_desc = "verified" if manifest_verified else ("none" if not ledger_exists else "invalid")
        print(
            theme.badge(
                "PASS",
                f"Cleanroom verification passed ({len(spec_files)} specifications found, manifest: {manifest_desc}).",
            )
        )

    try:
        clear_spec_dirty(clear_all=True)
    except OSError:
        pass
    return 0


def _verify_ci_static(args: argparse.Namespace, workspace: Path, is_json: bool) -> int:
    """Run all static governance checks in a single Python process for fast CI.

    Bundles:
      1. Cleanroom spec check (read-only)
      2. Agent manifest validation
      3. Rule echo lint
      4. Architectural fitness + cached test smells (shared blake2b cache; no duplicate scan)
      5. Optional ``--include-site`` SSOT sync-check
    """
    from harness.delivery.surfaces import lint_rule_echo
    from harness.runtime.aff import audit_architectural_fitness
    from harness.runtime.aff_test_fitness import audit_test_fitness
    from harness.subagents import DEFAULT_AGENTS_DIR, list_agent_specs, list_role_playbooks, validate_agent_spec

    t0 = time.perf_counter()
    checks: Dict[str, Dict[str, Any]] = {}

    # 1. Cleanroom specs check (read-only)
    specs_dir = workspace / "docs" / "specs"
    spec_files = [p for p in specs_dir.rglob("*") if p.is_file()] if specs_dir.is_dir() else []
    code_exts = {".py", ".ts", ".js", ".rs", ".go", ".sh", ".c", ".cpp"}
    code_specs = [str(p.relative_to(workspace)) for p in spec_files if p.suffix.lower() in code_exts]
    checks["spec"] = {
        "passed": len(code_specs) == 0,
        "specs_count": len(spec_files),
        "code_specs": code_specs,
    }

    # 2. Agent manifest validation
    agent_specs = list_agent_specs(DEFAULT_AGENTS_DIR)
    ws_agents_dir = workspace / ".agents" / "agents"
    if ws_agents_dir.is_dir():
        agent_specs.extend(list_agent_specs(ws_agents_dir))
    agent_errors: Dict[str, list[str]] = {}
    for spec in agent_specs:
        if spec.source_file and spec.source_file.is_file():
            errs = validate_agent_spec(spec.source_file)
            if errs:
                agent_errors[spec.source_file.name] = errs
    checks["agents_validate"] = {
        "passed": len(agent_errors) == 0,
        "custom_agent_files": len(agent_specs),
        "playbooks": len(list_role_playbooks()),
        "errors": agent_errors,
    }

    # 3. Rule echo lint
    echo_res = lint_rule_echo(workspace)
    checks["rules_lint"] = {
        "passed": bool(echo_res.get("clean", False)),
        "files_scanned": int(echo_res.get("files_scanned", 0)),
        "echoes": echo_res.get("echoes", []),
    }

    # 4. Architectural fitness + cached test smells (single shared blake2b pass)
    aff_report = audit_architectural_fitness(workspace_root=workspace)
    test_fitness = audit_test_fitness(workspace_root=workspace)
    test_fitness_passed = bool(test_fitness.get("passed", test_fitness.get("hard_rejects_count", 0) == 0))
    aff_passed = aff_report.status != "FAIL" and test_fitness_passed
    checks["aff_tests"] = {
        "passed": aff_passed,
        "status": aff_report.status,
        "score": aff_report.score,
        "test_fitness_passed": test_fitness_passed,
        "hard_rejects_count": int(test_fitness.get("hard_rejects_count", 0)),
    }

    # 5. Optional SSOT sync-check
    if getattr(args, "include_site", False):
        from harness.release.sync_check import run_sync_check

        sync_res = run_sync_check(workspace, include_site=True)
        mismatches = sync_res.get("mismatches", [])
        checks["sync_check"] = {
            "passed": sync_res.get("status") == "PASS" and not mismatches,
            "include_site": True,
            "mismatches_count": len(mismatches),
            "mismatches": mismatches,
        }

    all_passed = all(bool(item.get("passed", False)) for item in checks.values())
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    payload: Dict[str, Any] = {
        "status": "passed" if all_passed else "failed",
        "checks": checks,
        "elapsed_ms": elapsed_ms,
    }
    if is_json:
        print(json.dumps(payload, indent=2))
    else:
        for name, detail in checks.items():
            badge = "PASS" if detail["passed"] else "FAIL"
            print(theme.badge(badge, f"{name}: {'ok' if detail['passed'] else 'failed'}"))
        summary_badge = "PASS" if all_passed else "FAIL"
        print(theme.badge(summary_badge, f"ci-static completed in {elapsed_ms:.1f}ms"))
    return 0 if all_passed else 1


def cmd_verify(args: argparse.Namespace) -> int:
    """
    Verifies cleanroom specifications in docs/specs/** and reconstruction ledger/manifest
    in .agents/ledger/{obligation_ledger.json,obligations.json,manifest.json} (ADR-028).

    - If 'rea' executable is found and not in explicit spec mode, delegates to
      'rea build-reconstruction-obligation-ledger' when typed obligation ledger exists.
    - Otherwise validates cleanroom manifest/ledger.
    - Returns 0 on valid/clean specs (--spec) or verified manifest/ledger.
    - Returns 1 if manifest/ledger is missing or invalid, or if REA fails/times out.
    """
    workspace_val = getattr(args, "workspace", None)
    workspace = Path(workspace_val).resolve() if workspace_val else Path.cwd().resolve()
    is_spec = getattr(args, "spec", False)
    is_json = getattr(args, "json", False)
    is_scaffold = getattr(args, "scaffold", False)
    is_sync = getattr(args, "sync", False)
    is_anti_synthetic = getattr(args, "anti_synthetic", False)
    is_ci_static = getattr(args, "ci_static", False)

    if is_ci_static:
        return _verify_ci_static(args, workspace, is_json)
    if is_anti_synthetic:
        return _verify_anti_synthetic(args, workspace, is_json)
    if is_sync:
        return _verify_sync(args, workspace, is_json)
    if is_scaffold:
        return _verify_scaffold(workspace, is_json)
    if is_spec:
        return _verify_spec(workspace, is_json)

    ledger_dir = workspace / ".agents" / "ledger"
    typed_ledger_path = ledger_dir / "obligation_ledger.json"
    if not typed_ledger_path.is_file():
        alt_ledger_path = ledger_dir / "obligations.json"
        if alt_ledger_path.is_file() and not _is_legacy_manifest_file(alt_ledger_path):
            typed_ledger_path = alt_ledger_path
    if shutil.which("rea") and typed_ledger_path.is_file():
        return _verify_rea_delegated(workspace, typed_ledger_path, is_json)

    return _verify_native_ledger(workspace, is_json)
