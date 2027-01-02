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


def _collect_mutation_candidate_files(cwd: Path, args: argparse.Namespace) -> List[str]:
    """Collect changed file paths for --risk-only mutation scoping via git diff --name-only."""
    import subprocess

    staged = bool(getattr(args, "staged", False))
    working_tree = bool(getattr(args, "working_tree", False))
    branch = getattr(args, "branch", None)

    def _git_names(git_args: List[str]) -> Optional[List[str]]:
        try:
            proc = subprocess.run(
                ["git", *git_args],
                cwd=str(cwd),
                capture_output=True,
                text=True,
                timeout=10,
            )
            if proc.returncode != 0:
                return None
            return [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        except (subprocess.SubprocessError, OSError):
            return None

    if staged:
        return _git_names(["diff", "--cached", "--name-only"]) or []
    if branch:
        mb = _git_names(["merge-base", "HEAD", str(branch)])
        base = mb[0] if mb else str(branch)
        return _git_names(["diff", "--name-only", base]) or []
    if working_tree:
        names = _git_names(["diff", "--name-only", "HEAD"])
        return names if names is not None else (_git_names(["diff", "--cached", "--name-only"]) or [])
    cached = _git_names(["diff", "--cached", "--name-only"])
    if cached:
        return cached
    names = _git_names(["diff", "--name-only", "HEAD"])
    return names if names is not None else []


def run_mutation_step(
    cwd: Path,
    args: argparse.Namespace,
    as_json: bool,
    test_mod: Any,
) -> int:
    """Execute micro-mutation testing gate and record verification receipt."""
    from harness.mutation.micro_probe import MutationConfig, run_micro_mutation
    from harness.mutation.probe_safety import should_trigger_mutation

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
    risk_only = bool(getattr(args, "risk_only", False))
    force_mutation = bool(getattr(args, "force", False)) or bool(getattr(args, "all_mutants", False)) or bool(scoped_files)
    raw_max_mutants = getattr(args, "max_mutants", None)
    max_mutants_explicit = raw_max_mutants is not None
    resolved_max_mutants = max(1, int(raw_max_mutants if raw_max_mutants is not None else 10))
    if risk_only and not force_mutation:
        candidates = _collect_mutation_candidate_files(cwd, args)
        should_run, reason, matched_files = should_trigger_mutation(cwd, candidates, force=False)
        if not should_run:
            if as_json:
                test_mod._emit_test_json({
                    "passed": True,
                    "success": True,
                    "status": "skipped_low_risk",
                    "skipped_reason": reason,
                    "total_mutants": 0,
                    "killed": 0,
                    "killed_mutants": 0,
                    "survived": 0,
                    "surviving_mutants": [],
                    "score": 100.0,
                    "scoped_files": [],
                    "dry_run": is_dry_run,
                    "exit_code": 0,
                })
            else:
                print(
                    test_mod.theme.badge(
                        "PASS",
                        f"Mutation skipped cleanly (status=skipped_low_risk, reason={reason}).",
                    )
                )
            return 0
        scoped_files = matched_files

    config = MutationConfig(
        max_mutants_total=resolved_max_mutants,
        max_mutants_explicit=max_mutants_explicit,
        timeout_sec=getattr(args, "timeout", None),
        wallclock_budget_sec=90.0,
        fail_fast=not bool(getattr(args, "all_mutants", False)),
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


def _resolve_diff_via_code_index(
    cwd: Path,
    *,
    mode: str,
    branch: Optional[str],
    pkg: Optional[str],
) -> Any:
    """Resolve affected tests via `agyis code impacted` when index exists or `--use-index` is active."""
    import json as _json
    import shlex
    import sqlite3

    from harness.code.parsers import is_supported_file
    from harness.code.queries import query_impacted
    from harness.discovery import ResolvedTests
    from harness.discovery_subpkg import (
        is_excluded_from_mutation,
        resolve_nested_js_test_command,
        resolve_python_test_cmd,
    )

    try:
        impacted = query_impacted(cwd, git_ref=branch, refresh=True)
    except (OSError, sqlite3.Error, ValueError):
        return None

    changed = [f for f in impacted.get("changed_files", []) if not is_excluded_from_mutation(cwd, f)]
    tests = [t for t in impacted.get("affected_tests", []) if not is_excluded_from_mutation(cwd, t)]
    if pkg:
        prefixes = (f"packages/{pkg}/", f"apps/{pkg}/", f"{pkg}/")
        changed = [f for f in changed if any(f.startswith(p) for p in prefixes)]
        tests = [t for t in tests if any(t.startswith(p) for p in prefixes)]

    if not changed:
        return ResolvedTests(
            runner_cmd="",
            test_files=[],
            source_files=[],
            tier=0,
            tier_name="empty",
            scope=mode,
            package=pkg,
            is_empty=True,
        )

    if not tests or not all(is_supported_file(f) for f in changed):
        return None

    sorted_tests = sorted(dict.fromkeys(tests))
    quoted = " ".join(shlex.quote(t) for t in sorted_tests)
    resolved_cwd: Optional[str] = None
    resolved_pkg: Optional[str] = pkg

    if all(t.endswith(".py") for t in sorted_tests):
        cmd = resolve_python_test_cmd(cwd, quoted)
    elif all(t.endswith((".ts", ".tsx", ".js", ".jsx", ".mts", ".mjs", ".cts", ".cjs")) for t in sorted_tests):
        pkg_data: Optional[Dict[str, Any]] = None
        pkg_json = cwd / "package.json"
        if pkg_json.is_file():
            try:
                loaded = _json.loads(pkg_json.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    pkg_data = loaded
            except (OSError, ValueError):
                pkg_data = None
        cmd, resolved_cwd, nested_pkg = resolve_nested_js_test_command(cwd, sorted_tests, pkg_data)
        resolved_pkg = pkg or nested_pkg
    elif all(t.endswith(".go") for t in sorted_tests):
        go_pkgs = sorted({f"./{Path(t).parent.as_posix()}" if Path(t).parent != Path(".") else "." for t in sorted_tests})
        cmd = "go test " + " ".join(shlex.quote(gp) for gp in go_pkgs)
    else:
        return None

    return ResolvedTests(
        runner_cmd=cmd,
        test_files=sorted_tests,
        source_files=changed,
        tier=2,
        tier_name="code-index",
        scope=mode,
        package=resolved_pkg,
        cwd=resolved_cwd,
    )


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
    use_index = bool(getattr(args, "use_index", False))

    mode = "affected" if is_affected else "diff"
    resolved = None
    if use_index or (cwd / ".agyis" / "code_index.db").is_file():
        resolved = _resolve_diff_via_code_index(cwd, mode=mode, branch=branch, pkg=pkg)
    if resolved is None:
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

    is_dry_run = bool(getattr(args, "dry_run", False))
    runner_cmd = resolved.runner_cmd
    if not is_dry_run:
        from harness.discovery_py_imports import resolve_runnable_pytest_fallback_cmd

        runner_cmd = resolve_runnable_pytest_fallback_cmd(
            runner_cmd,
            cwd=exec_cwd,
            python_executable=sys.executable,
        )

    return test_mod._run_guarded_shell_runner(
        runner_cmd=runner_cmd,
        cwd=exec_cwd,
        as_json=as_json,
        mode=out_mode,
        tier=tier_to_record,
        dry_run=is_dry_run,
        dry_run_label=test_mod.theme.badge("PASS", f"[DRY-RUN] Would execute: {resolved.runner_cmd} (Tier {resolved.tier}: {resolved.tier_name})"),
    )


def _can_run_pytest_xdist() -> bool:
    """Return True when both pytest and pytest-xdist are importable in the active interpreter."""
    import importlib.util

    return (
        importlib.util.find_spec("pytest") is not None
        and importlib.util.find_spec("xdist") is not None
    )


def _run_pytest_parallel_full(
    cwd: Path,
    args: argparse.Namespace,
    test_mod: Any,
    *,
    as_json: bool = False,
) -> int:
    """Run full or unit source-repo test suite via pytest-xdist loadfile parallelism."""
    import os
    import shlex
    import subprocess

    is_unit = bool(getattr(args, "unit", False))
    mode = "unit" if is_unit else "full"
    tier = "affected" if is_unit else "full"
    cmd = [sys.executable, "-m", "pytest", "-n", "auto", "--dist", "loadfile"]
    if is_unit:
        cmd.extend(["-m", "not integration and not cleanroom and not slow"])
    if getattr(args, "verbose", False):
        cmd.append("-v")
    cmd_display = " ".join(shlex.quote(tok) if " " in tok else tok for tok in cmd)
    if getattr(args, "dry_run", False):
        if as_json:
            test_mod._emit_test_json({
                "passed": True,
                "success": True,
                "mode": mode,
                "tier": tier,
                "dry_run": True,
                "command": cmd_display,
                "exit_code": 0,
            })
        else:
            print(test_mod.theme.badge("PASS", f"[DRY-RUN] Would execute: {cmd_display}"))
        return 0
    env = os.environ.copy()
    env.setdefault("AGYIS_NO_UPDATE_CHECK", "1")
    if as_json:
        proc = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True)
        success = proc.returncode == 0
        test_mod._record_verification_all(success=success, tier=tier)
        test_mod._emit_test_json({
            "passed": success,
            "success": success,
            "mode": mode,
            "tier": tier,
            "command": cmd_display,
            "exit_code": proc.returncode,
            "stdout": proc.stdout or "",
            "stderr": proc.stderr or "",
        })
        return proc.returncode
    proc = subprocess.run(cmd, cwd=str(cwd), env=env)
    success = proc.returncode == 0
    test_mod._record_verification_all(success=success, tier=tier)
    return proc.returncode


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
        import os

        is_unit = bool(getattr(args, "unit", False))
        is_dry_run = bool(getattr(args, "dry_run", False))
        force_unittest = bool(getattr(args, "unittest", False))
        inside_pytest = bool(os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("PYTEST_XDIST_WORKER"))
        if is_unit and is_dry_run:
            return _run_pytest_parallel_full(cwd, args, test_mod, as_json=as_json)
        if not force_unittest and (is_unit or not as_json) and not inside_pytest and _can_run_pytest_xdist():
            return _run_pytest_parallel_full(cwd, args, test_mod, as_json=as_json)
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

    resolved_cwd = cwd.resolve()
    resolved_test_dir = test_dir.resolve()
    has_pkg_init = (resolved_test_dir / "__init__.py").is_file()
    top_dir = resolved_cwd if (resolved_test_dir == (resolved_cwd / "tests").resolve() and has_pkg_init) else resolved_test_dir

    orig_sys_path = list(sys.path)
    try:
        if str(resolved_cwd) in sys.path:
            sys.path.remove(str(resolved_cwd))
        sys.path.insert(0, str(resolved_cwd))
        if str(top_dir) != str(resolved_cwd) and str(top_dir) not in sys.path:
            sys.path.insert(1, str(top_dir))

        loader = test_mod.unittest.TestLoader()
        suite = loader.discover(
            start_dir=str(resolved_test_dir),
            pattern="test_*.py",
            top_level_dir=str(top_dir),
        )
        if str(resolved_cwd) in sys.path:
            sys.path.remove(str(resolved_cwd))
        sys.path.insert(0, str(resolved_cwd))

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
