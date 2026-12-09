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
    is_anti_synthetic = getattr(args, "anti_synthetic", False)

    # -1. Anti-Synthetic Verification Mode (Issue #88: SM001-SM005 + SM006 Assertion Evasion)
    if is_anti_synthetic:
        from harness.test_smells.smell_models import print_ansi_smell_report
        from harness.test_smells.test_smells import audit_workspace_test_smells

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

    # 0. Scaffold Mode: generate typed obligation ledger adhering to REA 6.9.0
    if is_scaffold:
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

    # 1. Spec Mode: explicitly validates cleanroom specifications in docs/specs/**
    if is_spec:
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

    # 2. Delegation to REA obligation engine if applicable
    ledger_dir = workspace / ".agents" / "ledger"
    typed_ledger_path = ledger_dir / "obligation_ledger.json"
    if not typed_ledger_path.is_file():
        alt_ledger_path = ledger_dir / "obligations.json"
        if alt_ledger_path.is_file() and not _is_legacy_manifest_file(alt_ledger_path):
            typed_ledger_path = alt_ledger_path
    if shutil.which("rea") and typed_ledger_path.is_file():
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
            else:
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

    # 3. Native cleanroom manifest and specifications validation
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

    # Return 1 if manifest/ledger exists but is invalid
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

    # Report success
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
