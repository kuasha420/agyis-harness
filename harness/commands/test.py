# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Test suite runner CLI command (ADR-014, ADR-015, RFC-051 Phase 2).
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, List, Optional
import unittest

from harness.commands.test_runners import (
    resolve_full_test_dir,
    run_diff_affected_step,
    run_harmonize_step,
    run_mutation_step,
    run_unittest_discovery,
)
from harness.discovery import (
    detect_project_test_runner,
    inject_non_interactive_guards,
    resolve_affected_tests,
)
from harness.discovery_manifest import (
    has_non_python_test_surface,
    has_python_unittest_files,
    resolve_manifest_full_command,
)
from harness.hooks import completion_fence_hook
from harness.utils import theme

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_logger = logging.getLogger(__name__)


def _resolve_receipt_tier(args: argparse.Namespace, cwd: Path) -> Optional[str]:
    """Return 'full' or 'pkg' when args represent a real full/package test run, else None."""
    if getattr(args, "dry_run", False) or getattr(args, "harmonize", False) or getattr(args, "mutation", False):
        return None
    if getattr(args, "files", None):
        return None
    start_dir = getattr(args, "start_dir", None)
    if start_dir is not None:
        try:
            if Path(start_dir).resolve() != (cwd / "tests").resolve():
                return None
        except OSError:
            return None
    if getattr(args, "full", False):
        return "full"
    if getattr(args, "unit", False):
        return "affected"
    is_diff = bool(getattr(args, "diff", False))
    is_affected = bool(getattr(args, "affected", False))
    branch = getattr(args, "branch", None)
    pkg = getattr(args, "pkg", None)
    if pkg and not is_diff and not is_affected and not branch:
        return "pkg"
    if is_affected:
        return "affected"
    if is_diff or branch:
        return "diff"
    return "full"


def _record_test_receipt_safe(cwd: Path, *, tier: Optional[str], exit_code: int, is_real_run: bool) -> None:
    """Persist tree-hash-bound exit-0 test receipt for full/pkg runs or clear stale receipt on failure."""
    if not is_real_run:
        return
    if exit_code == 0 and tier is None:
        return
    try:
        from harness.hooks.fence_state import save_test_verification_receipt

        saved = save_test_verification_receipt(cwd, tier=tier or "full", exit_code=exit_code)
        if exit_code == 0 and saved is None:
            _logger.debug("Skipped test verification receipt for %s (not a git repo or HEAD unavailable).", cwd)
    except (OSError, ValueError, RuntimeError) as exc:
        _logger.debug("Failed to persist test verification receipt for %s: %s", cwd, exc)


def _record_verification_all(
    success: bool,
    tier: str = "full",
    mutation_receipt: Optional[Dict[str, Any]] = None,
) -> None:
    from harness.hooks.fence_state import (
        _has_explicit_state_override,
        _iter_bridge_state_dirs,
        save_repo_mutation_receipt,
    )

    if tier == "mutation":
        save_repo_mutation_receipt(Path.cwd(), mutation_receipt if success else None)

    kwargs: Dict[str, Any] = {"success": success, "tier": tier}
    if mutation_receipt is not None:
        kwargs["mutation_receipt"] = mutation_receipt

    def _call_record(extra: Dict[str, Any]) -> None:
        try:
            completion_fence_hook.record_verification(**kwargs, **extra)
        except TypeError:
            try:
                completion_fence_hook.record_verification(success=success, tier=tier, **extra)
            except TypeError:
                try:
                    completion_fence_hook.record_verification(success=success, **extra)
                except TypeError:
                    completion_fence_hook.record_verification(success=success)

    primary_dir = completion_fence_hook.get_state_dir()
    explicit_override = _has_explicit_state_override(None)
    for idx, sd in enumerate(_iter_bridge_state_dirs(primary_dir, explicit_override)):
        dir_extra: Dict[str, Any] = {} if idx == 0 else {"state_dir": sd}
        _call_record(dir_extra)
        if sd.exists():
            for sf in sd.glob("verification_state_*.json"):
                cid = sf.stem.replace("verification_state_", "")
                _call_record({"conv_id": cid, **dir_extra})


def _is_agyis_source_repo(cwd: Path) -> bool:
    """Returns True strictly when cwd is the agyis-harness source repository checkout."""
    resolved_cwd = cwd.resolve()
    resolved_repo = REPO_ROOT.resolve()
    has_source_layout = (resolved_cwd / "tests").is_dir() and (resolved_cwd / "pyproject.toml").is_file()
    if not has_source_layout:
        return False
    if resolved_cwd == resolved_repo:
        return True
    if (resolved_cwd / "harness" / "cli.py").is_file():
        try:
            pyproj = (resolved_cwd / "pyproject.toml").read_text(encoding="utf-8", errors="replace")
            return '"agyis-harness"' in pyproj or "'agyis-harness'" in pyproj or "psl-agy-harness" in pyproj
        except OSError:
            return False
    return False


def _same_resolved_dir(raw_path: str, target: Path) -> bool:
    try:
        return Path(raw_path).resolve() == target
    except OSError:
        return os.path.abspath(raw_path) == str(target)


def _build_delegated_test_cmd(runner_py: str, args: argparse.Namespace) -> List[str]:
    """Forward test CLI arguments to the delegated checkout runner."""
    cmd = [runner_py, "-m", "harness.cli", "test"]
    if getattr(args, "verbose", False):
        cmd.append("--verbose")
    start_dir = getattr(args, "start_dir", None)
    if start_dir is not None:
        cmd.extend(["--start-dir", str(start_dir)])
    if getattr(args, "diff", False):
        cmd.append("--diff")
    if getattr(args, "use_index", False):
        cmd.append("--use-index")
    branch = getattr(args, "branch", None)
    if branch:
        cmd.extend(["--branch", str(branch)])
    if getattr(args, "affected", False):
        cmd.append("--affected")
    pkg = getattr(args, "pkg", None)
    if pkg:
        cmd.extend(["--pkg", str(pkg)])
    if getattr(args, "full", False):
        cmd.append("--full")
    if getattr(args, "unit", False):
        cmd.append("--unit")
    if getattr(args, "harmonize", False):
        cmd.append("--harmonize")
    if getattr(args, "dry_run", False):
        cmd.append("--dry-run")
    if getattr(args, "mutation", False):
        cmd.append("--mutation")
    if getattr(args, "staged", False):
        cmd.append("--staged")
    if getattr(args, "working_tree", False):
        cmd.append("--working-tree")
    for fpath in getattr(args, "files", None) or []:
        cmd.extend(["--files", str(fpath)])
    max_mutants = getattr(args, "max_mutants", None)
    if max_mutants is not None and max_mutants != 10:
        cmd.extend(["--max-mutants", str(max_mutants)])
    if getattr(args, "all_mutants", False):
        cmd.append("--all-mutants")
    if getattr(args, "risk_only", False):
        cmd.append("--risk-only")
    if getattr(args, "force", False):
        cmd.append("--force")
    if getattr(args, "unittest", False):
        cmd.append("--unittest")
    sample = getattr(args, "sample", None)
    if sample and sample != "stratified":
        cmd.extend(["--sample", str(sample)])
    if getattr(args, "strict_cap", False):
        cmd.append("--strict-cap")
    timeout_val = getattr(args, "timeout", None)
    if timeout_val is not None:
        cmd.extend(["--timeout", str(timeout_val)])
    if getattr(args, "json", False):
        cmd.append("--json")
    if getattr(args, "no_buffer", False):
        cmd.append("--no-buffer")
    if getattr(args, "allow_no_tests", False):
        cmd.append("--allow-no-tests")
    return cmd


def _build_windows_shebang_prefix(exe_path: str) -> List[str]:
    """Return interpreter prefix for POSIX `#!` scripts on Windows to avoid WinError 193."""
    if sys.platform != "win32":
        return [exe_path]
    suffix = Path(exe_path).suffix.lower()
    if suffix in (".exe", ".com", ".bat", ".cmd"):
        return [exe_path]
    try:
        with open(exe_path, "rb") as fh:
            first_line = fh.readline(256).decode("utf-8", errors="ignore").strip()
    except OSError:
        return [sys.executable]
    if first_line.startswith("#!"):
        interp = first_line[2:].strip().lower()
        if "python" in interp:
            return [sys.executable, exe_path]
        if "sh" in interp:
            import shutil

            sh_bin = shutil.which("sh")
            if sh_bin:
                return [sh_bin, exe_path]
    return [exe_path]


def _delegate_to_cwd_checkout(cwd: Path, args: argparse.Namespace) -> int:
    """Delegate `agyis test` to the active source checkout in cwd when loaded from another root."""
    if sys.platform == "win32":
        candidates = (cwd / ".venv" / "Scripts" / "python.exe", cwd / ".venv" / "bin" / "python")
    else:
        candidates = (cwd / ".venv" / "bin" / "python",)
    runner_py = sys.executable
    for cand in candidates:
        if cand.is_file() and (sys.platform == "win32" or os.access(str(cand), os.X_OK)):
            runner_py = os.path.abspath(str(cand))
            break
    cmd = _build_delegated_test_cmd(runner_py, args)
    if sys.platform == "win32":
        cmd = [*_build_windows_shebang_prefix(runner_py), *cmd[1:]]

    env = os.environ.copy()
    existing_pypath = env.get("PYTHONPATH", "")
    pypath_parts = [p for p in existing_pypath.split(os.pathsep) if p and not _same_resolved_dir(p, cwd)]
    env["PYTHONPATH"] = os.pathsep.join([str(cwd), *pypath_parts]) if pypath_parts else str(cwd)
    env["_AGYIS_TEST_REEXEC"] = "1"
    env.setdefault("AGYIS_NO_UPDATE_CHECK", "1")

    has_real_fds = True
    try:
        sys.stdout.fileno()
        sys.stderr.fileno()
    except (AttributeError, io.UnsupportedOperation, ValueError):
        has_real_fds = False

    if has_real_fds:
        proc = subprocess.run(cmd, cwd=str(cwd), env=env)
        return proc.returncode

    proc = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True)
    if isinstance(proc.stdout, str) and proc.stdout:
        sys.stdout.write(proc.stdout)
    if isinstance(proc.stderr, str) and proc.stderr:
        sys.stderr.write(proc.stderr)
    return proc.returncode


def _emit_test_json(payload: Dict[str, Any]) -> None:
    """Emit structured JSON output for test runs."""
    print(json.dumps(payload, indent=2))


def _emit_allow_no_tests_pass(
    *,
    as_json: bool,
    mode: str,
    tier: str,
    message: str,
) -> int:
    """Record verification clearance and return exit 0 when --allow-no-tests is set."""
    _record_verification_all(success=True, tier=tier)
    if as_json:
        _emit_test_json({
            "passed": True,
            "success": True,
            "status": "skipped_no_tests",
            "skipped_no_tests": True,
            "runner": "none",
            "mode": mode,
            "tier": tier,
            "tests_run": 0,
            "message": message,
            "exit_code": 0,
        })
    else:
        print(theme.badge("PASS", message))
    return 0


def _run_guarded_shell_runner(
    runner_cmd: str,
    cwd: Path,
    as_json: bool,
    mode: str,
    tier: str,
    dry_run: bool = False,
    dry_run_label: Optional[str] = None,
) -> int:
    """Execute a shell test runner command with non-interactive CI guards and optional JSON reporting."""
    if dry_run:
        if as_json:
            _emit_test_json({
                "passed": True,
                "success": True,
                "mode": mode,
                "tier": tier,
                "dry_run": True,
                "command": runner_cmd,
                "exit_code": 0,
            })
        else:
            print(dry_run_label or theme.badge("PASS", f"[DRY-RUN] Would execute: {runner_cmd}"))
        return 0

    clean_cmd, guarded_env = inject_non_interactive_guards(runner_cmd, cwd=cwd)
    if as_json:
        run_res = subprocess.run(
            clean_cmd,
            shell=True,
            env=guarded_env,
            cwd=str(cwd),
            capture_output=True,
            text=True,
        )
        success = run_res.returncode == 0
        _record_verification_all(success=success, tier=tier)
        _emit_test_json({
            "passed": success,
            "success": success,
            "mode": mode,
            "tier": tier,
            "command": runner_cmd,
            "exit_code": run_res.returncode,
            "stdout": run_res.stdout or "",
            "stderr": run_res.stderr or "",
        })
        return run_res.returncode

    run_res = subprocess.run(clean_cmd, shell=True, env=guarded_env, cwd=str(cwd))
    success = run_res.returncode == 0
    _record_verification_all(success=success, tier=tier)
    return run_res.returncode


def cmd_test(args: argparse.Namespace) -> int:
    """Runs the test suite with diff-awareness and tier-gated verification."""
    os.environ.setdefault("AGYIS_NO_UPDATE_CHECK", "1")
    cwd = Path.cwd().resolve()
    as_json = bool(getattr(args, "json", False))
    allow_no_tests = bool(getattr(args, "allow_no_tests", False))

    if os.environ.get("_AGYIS_TEST_REEXEC"):
        os.environ.pop("_AGYIS_TEST_REEXEC", None)
    elif _is_agyis_source_repo(cwd) and REPO_ROOT.resolve() != cwd:
        return _delegate_to_cwd_checkout(cwd, args)

    test_mod = sys.modules[__name__]

    # 1. Harmonization pre-step if requested
    harm_rc = run_harmonize_step(cwd, args, as_json, test_mod)
    if harm_rc is not None:
        return harm_rc

    # 1.5. Micro-mutation testing if requested
    if getattr(args, "mutation", False):
        return run_mutation_step(cwd, args, as_json, test_mod)

    is_diff = getattr(args, "diff", False)
    is_affected = getattr(args, "affected", False)
    branch = getattr(args, "branch", None)
    pkg = getattr(args, "pkg", None)
    is_full = getattr(args, "full", False)

    is_real_run = not (getattr(args, "dry_run", False) or getattr(args, "harmonize", False))
    receipt_tier = _resolve_receipt_tier(args, cwd)

    # 2. Diff-aware affected test resolution (if any diff flag provided and not --full)
    if (is_diff or is_affected or branch or pkg) and not is_full:
        rc = run_diff_affected_step(cwd, args, as_json, allow_no_tests, test_mod)
    else:
        # 3. Macro / Full Test Execution
        resolved_full = resolve_full_test_dir(cwd, args, as_json, allow_no_tests, test_mod)
        if isinstance(resolved_full, int):
            rc = resolved_full
        else:
            test_dir, external_fallback_mode = resolved_full

            # 4. Standard python unittest discovery
            rc = run_unittest_discovery(
                cwd,
                test_dir,
                external_fallback_mode,
                args,
                as_json,
                allow_no_tests,
                test_mod,
            )

    _record_test_receipt_safe(cwd, tier=receipt_tier, exit_code=rc, is_real_run=is_real_run)
    return rc
