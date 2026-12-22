# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Execution phase helpers for the test suite runner CLI command (`harness.commands.test`).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import io
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Tuple, Union


def run_harmonize_step(
    cwd: Path,
    args: argparse.Namespace,
    as_json: bool,
    test_mod: Any,
) -> Optional[int]:
    """Run test runner harmonization pre-step if requested; returns exit code to stop or None to continue."""
    if not getattr(args, "harmonize", False):
        return None
    from harness.harmonize.test_runner import harmonize_test_runners

    dry_run = getattr(args, "dry_run", False)
    res = harmonize_test_runners(workspace_dir=cwd, dry_run=dry_run, apply=not dry_run)
    if not res.success:
        if as_json:
            test_mod._emit_test_json({"passed": False, "success": False, "mode": "harmonize", "error": res.message})
        else:
            sys.stderr.write(f"Harmonization error: {res.message}\n")
        return 1
    if dry_run:
        if as_json:
            test_mod._emit_test_json({"passed": True, "success": True, "mode": "harmonize", "dry_run": True, "message": res.message})
        else:
            print(test_mod.theme.badge("PASS", f"[DRY-RUN] {res.message}"))
        return 0
    return None


def _mutation_meta(res: Any) -> Dict[str, Any]:
    return {
        "candidates_generated": res.candidates_generated,
        "sampled": res.sampled,
        "scope": res.scope,
        "diff_hash": res.diff_hash,
        "file_hashes": res.file_hashes,
        "mutants_by_file": res.mutants_by_file,
        "selected_by_file": res.selected_by_file,
        "scoped_files": res.scoped_files,
        "dry_run": res.dry_run,
        "planned_mutants": res.planned_mutants,
    }


def run_mutation_step(
    cwd: Path,
    args: argparse.Namespace,
    as_json: bool,
    test_mod: Any,
) -> int:
    """Execute micro-mutation testing gate and record verification receipt."""
    from harness.mutation.micro_probe import MutationConfig, run_micro_mutation

    raw_files = getattr(args, "files", None)
    scoped_files: Optional[List[str]] = None
    if raw_files:
        scoped_files = [
            item.strip()
            for entry in raw_files
            for item in str(entry).split(",")
            if item.strip()
        ] or None

    is_dry_run = bool(getattr(args, "dry_run", False))
    raw_max_mutants = getattr(args, "max_mutants", None)
    max_mutants_explicit = raw_max_mutants is not None
    resolved_max_mutants = max(1, int(raw_max_mutants if raw_max_mutants is not None else 20))
    config = MutationConfig(
        max_mutants_total=resolved_max_mutants,
        max_mutants_explicit=max_mutants_explicit,
        timeout_sec=getattr(args, "timeout", None),
        verbose=getattr(args, "verbose", False),
        repo_root=cwd,
        strict_cap=bool(getattr(args, "strict_cap", False)),
        sample_strategy=str(getattr(args, "sample", "stratified") or "stratified"),
        staged=bool(getattr(args, "staged", False)),
        working_tree=bool(getattr(args, "working_tree", False)),
        branch=getattr(args, "branch", None),
        dry_run=is_dry_run,
        json_output=as_json,
    )
    result = run_micro_mutation(files=scoped_files, config=config)

    if result.error_message:
        if as_json:
            test_mod._emit_test_json({
                "error": result.error_message,
                "passed": False,
                "total_mutants": result.total_mutants,
                "killed": result.killed_mutants,
                "survived": len(result.survived_mutants),
                "exit_code": result.exit_code,
                **_mutation_meta(result),
            })
        else:
            sys.stderr.write(test_mod.theme.badge("FAIL", result.error_message, stream=sys.stderr) + "\n")
        if not is_dry_run:
            test_mod._record_verification_all(success=False, tier="mutation")
        return result.exit_code or 1

    if is_dry_run:
        if as_json:
            test_mod._emit_test_json({
                "total_mutants": result.total_mutants,
                "killed": 0,
                "killed_mutants": 0,
                "survived": 0,
                "surviving_mutants": [],
                "score": 100.0,
                "passed": True,
                **_mutation_meta(result),
            })
        else:
            print(
                test_mod.theme.badge(
                    "PASS",
                    f"[DRY-RUN] Scope={result.scope}, planned {result.total_mutants}/{result.candidates_generated} mutants (sampled={result.sampled}).",
                )
            )
        return 0

    passed = len(result.survived_mutants) == 0
    receipt: Optional[Dict[str, Any]] = None
    if passed:
        receipt = {
            "passed": True,
            "scope": result.scope,
            "diff_hash": result.diff_hash,
            "file_hashes": result.file_hashes,
            "files": result.scoped_files,
            "total_mutants": result.total_mutants,
            "candidates_generated": result.candidates_generated,
            "sampled": result.sampled,
            "verified_at": datetime.now(timezone.utc).isoformat(),
        }

    if as_json:
        score = 100.0 if result.total_mutants == 0 else (result.killed_mutants / result.total_mutants) * 100.0
        test_mod._emit_test_json({
            "total_mutants": result.total_mutants,
            "killed": result.killed_mutants,
            "killed_mutants": result.killed_mutants,
            "survived": len(result.survived_mutants),
            "surviving_mutants": [sm.to_dict() if hasattr(sm, "to_dict") else str(sm) for sm in result.survived_mutants],
            "score": score,
            "passed": passed,
            **_mutation_meta(result),
        })
        test_mod._record_verification_all(success=passed, tier="mutation", mutation_receipt=receipt)
        return 0 if passed else 1

    if result.total_mutants == 0:
        print(test_mod.theme.badge("PASS", "0 mutants generated (clean working tree or only arid lines modified)."))
        test_mod._record_verification_all(success=True, tier="mutation", mutation_receipt=receipt)
        return 0

    print(f"\nMicro-mutation testing complete: {result.killed_mutants}/{result.total_mutants} killed.")
    if result.survived_mutants:
        for sm in result.survived_mutants:
            print(sm.to_actionable_report())
        test_mod._record_verification_all(success=False, tier="mutation")
        return 1
    print(test_mod.theme.badge("PASS", "All mutants killed! Test suite verified."))
    test_mod._record_verification_all(success=True, tier="mutation", mutation_receipt=receipt)
    return 0


def run_diff_affected_step(
    cwd: Path,
    args: argparse.Namespace,
    as_json: bool,
    allow_no_tests: bool,
    test_mod: Any,
) -> int:
    """Resolve and execute diff/affected/branch/pkg scoped tests."""
    is_affected = getattr(args, "affected", False)
    branch = getattr(args, "branch", None)
    pkg = getattr(args, "pkg", None)

    mode = "affected" if is_affected else "diff"
    resolved = test_mod.resolve_affected_tests(
        repo_root=cwd,
        mode=mode,
        branch=branch,
        pkg=pkg,
    )

    tier_to_record = "affected" if is_affected else ("pkg" if pkg else "diff")
    out_mode = "pkg" if pkg else mode

    if resolved.is_empty:
        test_mod._record_verification_all(success=True, tier=tier_to_record)
        if as_json:
            test_mod._emit_test_json({
                "passed": True,
                "success": True,
                "mode": out_mode,
                "tier": tier_to_record,
                "empty": True,
                "tests_run": 0,
                "exit_code": 0,
            })
        else:
            print(test_mod.theme.badge("PASS", f"0 affected tests detected for {mode} scope on clean working tree."))
        return 0

    if not resolved.runner_cmd:
        if allow_no_tests:
            return test_mod._emit_allow_no_tests_pass(
                as_json=as_json,
                mode=out_mode,
                tier=tier_to_record,
                message=f"No executable test runner found for affected files in {cwd}; skipping cleanly (--allow-no-tests).",
            )
        err_msg = f"Error: No executable test runner found for affected files in {cwd}."
        test_mod._record_verification_all(success=False, tier=tier_to_record)
        if as_json:
            test_mod._emit_test_json({
                "passed": False,
                "success": False,
                "status": "no_executable_runner",
                "mode": out_mode,
                "tier": tier_to_record,
                "error": err_msg,
                "exit_code": 1,
            })
        else:
            sys.stderr.write(f"{err_msg}\n")
        return 1

    if (
        allow_no_tests
        and resolved.runner_cmd == "python3 -m unittest discover -s tests"
        and not test_mod.has_python_unittest_files(cwd / "tests")
    ):
        return test_mod._emit_allow_no_tests_pass(
            as_json=as_json,
            mode=out_mode,
            tier=tier_to_record,
            message=f"No Python tests found under {cwd / 'tests'} for {out_mode} scope; skipping cleanly (--allow-no-tests).",
        )

    exec_cwd = cwd
    if getattr(resolved, "cwd", None):
        cand_cwd = (cwd / resolved.cwd).resolve()
        if cand_cwd.is_relative_to(cwd.resolve()) and cand_cwd.is_dir():
            exec_cwd = cand_cwd

    return test_mod._run_guarded_shell_runner(
        runner_cmd=resolved.runner_cmd,
        cwd=exec_cwd,
        as_json=as_json,
        mode=out_mode,
        tier=tier_to_record,
        dry_run=bool(getattr(args, "dry_run", False)),
        dry_run_label=test_mod.theme.badge("PASS", f"[DRY-RUN] Would execute: {resolved.runner_cmd} (Tier {resolved.tier}: {resolved.tier_name})"),
    )


def resolve_full_test_dir(
    cwd: Path,
    args: argparse.Namespace,
    as_json: bool,
    allow_no_tests: bool,
    test_mod: Any,
) -> Union[int, Tuple[Path, bool]]:
    """Resolve full test execution target or run configured external polyglot runner."""
    start_dir = getattr(args, "start_dir", None)
    if start_dir:
        return test_mod.Path(start_dir), False
    if test_mod._is_agyis_source_repo(cwd):
        return cwd / "tests", False

    external_runner = test_mod.resolve_manifest_full_command(cwd) or test_mod.detect_project_test_runner(cwd)
    if external_runner:
        return test_mod._run_guarded_shell_runner(
            runner_cmd=external_runner,
            cwd=cwd,
            as_json=as_json,
            mode="external",
            tier="full",
            dry_run=bool(getattr(args, "dry_run", False)),
            dry_run_label=test_mod.theme.badge("PASS", f"[DRY-RUN] Would execute full project runner: {external_runner}"),
        )

    local_tests_dir = cwd / "tests"
    has_py_tests = test_mod.has_python_unittest_files(local_tests_dir)
    has_non_py_surface = test_mod.has_non_python_test_surface(cwd)
    if has_non_py_surface and not has_py_tests:
        if allow_no_tests:
            return test_mod._emit_allow_no_tests_pass(
                as_json=as_json,
                mode="external",
                tier="full",
                message=f"No executable test runner found for non-Python surface in {cwd}; skipping cleanly (--allow-no-tests).",
            )
        err_msg = (
            f"Error: Non-Python manifests or test files detected in {cwd}, "
            "but no executable test runner command is configured."
        )
        if as_json:
            test_mod._emit_test_json({
                "passed": False,
                "success": False,
                "status": "no_executable_runner",
                "mode": "external",
                "error": err_msg,
                "exit_code": 1,
            })
        else:
            sys.stderr.write(f"{err_msg}\n")
        return 1

    if not local_tests_dir.is_dir() or not has_py_tests:
        if allow_no_tests:
            return test_mod._emit_allow_no_tests_pass(
                as_json=as_json,
                mode="unittest",
                tier="full",
                message=f"No recognized test runner or Python tests found in {cwd}; skipping cleanly (--allow-no-tests).",
            )
        err_msg = f"Error: No recognized test runner or Python tests found in {cwd}"
        if as_json:
            test_mod._emit_test_json({
                "passed": False,
                "success": False,
                "status": "no_executable_runner",
                "mode": "unittest",
                "error": err_msg,
                "exit_code": 1,
            })
        else:
            sys.stderr.write(f"{err_msg}\n")
        return 1
    return local_tests_dir, True


def run_unittest_discovery(
    cwd: Path,
    test_dir: Path,
    external_fallback_mode: bool,
    args: argparse.Namespace,
    as_json: bool,
    allow_no_tests: bool,
    test_mod: Any,
) -> int:
    """Execute standard Python unittest discovery and record verification state."""
    if not test_dir.exists():
        if allow_no_tests:
            return test_mod._emit_allow_no_tests_pass(
                as_json=as_json,
                mode="unittest",
                tier="full",
                message=f"Test directory not found at {test_dir}; skipping cleanly (--allow-no-tests).",
            )
        err_msg = f"Error: test directory not found at {test_dir}"
        if as_json:
            test_mod._emit_test_json({"passed": False, "success": False, "mode": "unittest", "error": err_msg, "exit_code": 1})
        else:
            sys.stderr.write(f"{err_msg}\n")
        return 1

    resolved_test_dir = test_dir.resolve()
    has_pkg_init = (resolved_test_dir / "__init__.py").is_file()
    top_dir = cwd if (resolved_test_dir == (cwd / "tests").resolve() and has_pkg_init) else resolved_test_dir

    orig_sys_path = list(sys.path)
    try:
        if str(cwd) in sys.path:
            sys.path.remove(str(cwd))
        sys.path.insert(0, str(cwd))
        if str(top_dir) != str(cwd) and str(top_dir) not in sys.path:
            sys.path.insert(1, str(top_dir))

        loader = test_mod.unittest.TestLoader()
        suite = loader.discover(
            start_dir=str(test_dir),
            pattern="test_*.py",
            top_level_dir=str(top_dir),
        )
        if str(cwd) in sys.path:
            sys.path.remove(str(cwd))
        sys.path.insert(0, str(cwd))

        verbosity = 2 if getattr(args, "verbose", False) else 1
        buffer_output = not getattr(args, "no_buffer", False)
        if as_json:
            stream = io.StringIO()
            runner = test_mod.unittest.TextTestRunner(stream=stream, verbosity=verbosity, buffer=True)
            result = runner.run(suite)
            tests_run = getattr(result, "testsRun", 0)
            success = bool(result.wasSuccessful()) and not (external_fallback_mode and not allow_no_tests and tests_run == 0)
            test_mod._record_verification_all(success=success, tier="full")
            payload: Dict[str, Any] = {
                "passed": success,
                "success": success,
                "mode": "unittest",
                "test_dir": str(test_dir),
                "tests_run": tests_run,
                "failures": len(getattr(result, "failures", [])),
                "errors": len(getattr(result, "errors", [])),
                "skipped": len(getattr(result, "skipped", [])),
                "exit_code": 0 if success else 1,
                "output": stream.getvalue(),
            }
            if external_fallback_mode and not allow_no_tests and tests_run == 0:
                payload["status"] = "no_executable_runner"
            elif allow_no_tests and tests_run == 0 and success:
                payload["status"] = "skipped_no_tests"
                payload["skipped_no_tests"] = True
                payload["runner"] = "none"
            test_mod._emit_test_json(payload)
            return 0 if success else 1

        runner = test_mod.unittest.TextTestRunner(verbosity=verbosity, buffer=buffer_output)
        result = runner.run(suite)

        tests_run = getattr(result, "testsRun", 0)
        success = bool(result.wasSuccessful()) and not (external_fallback_mode and not allow_no_tests and tests_run == 0)
        test_mod._record_verification_all(success=success, tier="full")
        return 0 if success else 1
    finally:
        sys.path[:] = orig_sys_path
