# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Portable audit CLI dispatcher (ADR-014).
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Optional

from harness.utils import theme

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB = REPO_ROOT / "data" / "telemetry.db"


def _cmd_audit_certify(args: argparse.Namespace) -> int:
    """Executes out-of-band victory certification (--certify) and records commit binding."""
    from harness.subagents.verdict import _resolve_git_commit_binding, generate_audit_verdict
    import re
    import subprocess
    import time

    cwd = Path(getattr(args, "workspace", None) or Path.cwd()).resolve()
    task_id = getattr(args, "task_id", "DEFAULT") or "DEFAULT"
    verdict_str = getattr(args, "verdict", "VICTORY CONFIRMED") or "VICTORY CONFIRMED"
    skip_tests = getattr(args, "skip_tests", False)
    as_json = getattr(args, "json", False)

    test_suite_result = {
        "command": "./agyis test",
        "exit_code": 0,
        "total_tests": 0,
        "passed_tests": 0,
        "failed_tests": 0,
        "benchmark_latency_s": 0.0,
    }

    if not skip_tests:
        start_t = time.perf_counter()
        test_cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
        if (cwd / "tests" / "__init__.py").is_file():
            test_cmd.extend(["-t", "."])
        proc = subprocess.run(test_cmd, capture_output=True, text=True, cwd=str(cwd))
        elapsed = time.perf_counter() - start_t
        test_suite_result["command"] = "./agyis test"
        test_suite_result["exit_code"] = proc.returncode
        test_suite_result["benchmark_latency_s"] = round(elapsed, 4)

        combined_out = proc.stderr + "\n" + proc.stdout
        m = re.search(r"Ran (\d+) tests", combined_out)
        total = int(m.group(1)) if m else 0
        test_suite_result["total_tests"] = total

        if proc.returncode == 0:
            test_suite_result["passed_tests"] = total
            test_suite_result["failed_tests"] = 0
        else:
            mf = re.search(r"failures=(\d+)", combined_out)
            me = re.search(r"errors=(\d+)", combined_out)
            f_count = int(mf.group(1)) if mf else 0
            e_count = int(me.group(1)) if me else 0
            fail_total = (f_count + e_count) or 1
            test_suite_result["failed_tests"] = fail_total
            test_suite_result["passed_tests"] = max(0, total - fail_total)

    aff_failed = False
    aff_result: dict[str, Any] = {
        "status": "PASS",
        "score": 100.0,
        "scanned_files": 0,
        "scanned_assets": 0,
        "defects_count": 0,
        "benchmark_latency_s": 0.0,
    }
    try:
        from harness.runtime.aff import audit_architectural_fitness
        aff_report = audit_architectural_fitness(workspace_root=cwd)
        all_aff_defects = (
            aff_report.boundary_defects + aff_report.cycle_defects + aff_report.smell_defects
        )
        has_crit_or_major = any(d.severity in ("CRITICAL", "MAJOR") for d in all_aff_defects)
        aff_failed = (aff_report.status == "FAIL" or has_crit_or_major)
        aff_result = {
            "status": aff_report.status,
            "score": round(aff_report.score, 2),
            "scanned_files": aff_report.scanned_files_count,
            "scanned_assets": aff_report.scanned_assets_count,
            "defects_count": len(all_aff_defects),
            "benchmark_latency_s": round(aff_report.benchmark_latency_s, 4),
        }
    except Exception as exc:
        aff_failed = True
        aff_result = {
            "status": "ERROR",
            "score": 0.0,
            "scanned_files": 0,
            "scanned_assets": 0,
            "defects_count": 1,
            "benchmark_latency_s": 0.0,
            "error": str(exc),
        }
        sys.stderr.write(theme.badge("WARN", f"AFF audit error: {exc}", stream=sys.stderr) + "\n")

    doctor_result = {"ok_count": 0, "missing_count": 0, "outdated_count": 0}
    try:
        from harness.runtime.doctor import audit_environment
        doc_res = audit_environment(workspace_root=cwd)
        doc_summary = doc_res.get("summary", {})
        doctor_result = {
            "ok_count": doc_summary.get("ok", 0),
            "missing_count": doc_summary.get("missing", 0),
            "outdated_count": doc_summary.get("outdated", 0),
        }
    except Exception as exc:
        sys.stderr.write(theme.badge("WARN", f"Doctor audit warning: {exc}", stream=sys.stderr) + "\n")

    if (not skip_tests and (test_suite_result["exit_code"] != 0 or test_suite_result["total_tests"] <= 0)) or aff_failed:
        if verdict_str.upper() in ("VICTORY CONFIRMED", "PASS"):
            verdict_str = "REJECTED"
    elif skip_tests and verdict_str.upper() in ("VICTORY CONFIRMED", "PASS", "PROVISIONAL"):
        # Never certify victory when tests were skipped (PSL-INV-001)
        verdict_str = "PROVISIONAL"

    head_sha, tree_hash = _resolve_git_commit_binding(cwd)
    verdict_obj = generate_audit_verdict(
        workspace_dir=cwd,
        task_id=task_id,
        verdict=verdict_str,
        test_suite_result=test_suite_result,
        doctor_result=doctor_result,
        aff_result=aff_result,
        auditor_role="auditor",
        head_sha=head_sha,
        tree_hash=tree_hash,
    )

    if as_json:
        print(json.dumps(verdict_obj.to_dict(), indent=2))
    else:
        print(theme.banner(f"Agyis Victory Auditor Certification ({verdict_obj.protocol_version})"))
        print(f"Task ID:        {verdict_obj.task_id}")
        print(f"Verdict:        {verdict_obj.verdict}")
        print(f"Auditor:        {verdict_obj.auditor_role}")
        print(f"Timestamp:      {verdict_obj.timestamp}")
        if verdict_obj.head_sha:
            print(f"Commit:         {verdict_obj.head_sha[:12]} (tree {str(verdict_obj.tree_hash or '')[:12]})")
        print(f"Artifact:       {verdict_obj.path}")
        print(theme.rule())
        print(
            f"Test Suite:     {test_suite_result['passed_tests']}/{test_suite_result['total_tests']} passed "
            f"(latency: {test_suite_result['benchmark_latency_s']}s, exit code: {test_suite_result['exit_code']})"
        )
        print(
            f"AFF Audit:      {aff_result['status']} ({aff_result['score']:.1f}/100, "
            f"{aff_result['defects_count']} defects, {aff_result['benchmark_latency_s']}s)"
        )
        print(
            f"Doctor Audit:   {doctor_result['ok_count']} ok, "
            f"{doctor_result['missing_count']} missing, {doctor_result['outdated_count']} outdated"
        )
        print(theme.rule("━"))

    certified = (
        not skip_tests
        and verdict_obj.verdict.upper() in ("VICTORY CONFIRMED", "PASS")
        and test_suite_result["exit_code"] == 0
        and test_suite_result["total_tests"] > 0
        and not aff_failed
    )
    return 0 if certified else 1


def _run_audit_fleet_tokens(args: argparse.Namespace) -> int:
    """Executes `agyis audit fleet-tokens` in read-only mode."""
    from harness.trajectory.fleet_tokens import analyze_fleet_tokens, render_fleet_tokens_cli

    cid = getattr(args, "cid", None)
    db_dir = getattr(args, "db_dir", None)
    app_data_dir = getattr(args, "app_data_dir", None)
    as_json = bool(getattr(args, "json", False))

    report = analyze_fleet_tokens(
        cid,
        db_dir=Path(db_dir).expanduser() if db_dir else None,
        app_data_dir=Path(app_data_dir).expanduser() if app_data_dir else None,
    )
    if as_json:
        print(json.dumps(report, indent=2))
        return 0 if report.get("success") else 1
    if not report.get("success"):
        sys.stderr.write(theme.badge("FAIL", str(report.get("error") or "Fleet token audit failed."), stream=sys.stderr) + "\n")
        return 1
    print(render_fleet_tokens_cli(report))
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    """Dispatches portable audit subcommands."""
    sub = getattr(args, "stage", None) or "aff"

    if sub == "extract":
        from harness.telemetry.extract_runner import run_jsonl_extract

        raw_db = getattr(args, "db", None)
        db_path = Path(raw_db) if raw_db else DEFAULT_DB
        limit = getattr(args, "limit", None)
        reset = bool(getattr(args, "reset", False))
        backfill = bool(getattr(args, "backfill", False))
        return run_jsonl_extract(
            db_path,
            limit=limit,
            reset=reset,
            backfill_volumes=backfill,
        )
    elif sub == "prune":
        from harness.telemetry.db import prune_historical_tool_arguments
        raw_db = getattr(args, "db", None)
        db_path = Path(raw_db) if raw_db else DEFAULT_DB
        days = getattr(args, "days", 90)
        dry_run = getattr(args, "dry_run", False)
        as_json = getattr(args, "json", False)

        if not db_path.exists():
            sys.stderr.write(theme.badge("FAIL", f"Database file not found at {db_path}", stream=sys.stderr) + "\n")
            return 1

        result = prune_historical_tool_arguments(db_path, days=days, dry_run=dry_run)
        if as_json:
            print(json.dumps(result, indent=2))
        else:
            print_prune_summary(result, db_path)
        return 0
    elif sub == "db-integrity":
        from harness.telemetry.integrity import audit_database_integrity, repair_database_integrity

        raw_db = getattr(args, "db", None)
        db_path = Path(raw_db) if raw_db else DEFAULT_DB
        if not db_path.exists():
            sys.stderr.write(theme.badge("FAIL", f"Database file not found at {db_path}", stream=sys.stderr) + "\n")
            return 1

        do_repair = getattr(args, "repair", False)
        dry_run = getattr(args, "dry_run", False)
        as_json = getattr(args, "json", False)

        result = repair_database_integrity(db_path, dry_run=dry_run) if do_repair else audit_database_integrity(db_path)
        if as_json:
            print(json.dumps(result, indent=2))
        else:
            print_integrity_summary(result, db_path)
        return 0
    elif sub == "certify":
        return _cmd_audit_certify(args)

    elif sub == "verdict":
        from harness.subagents.verdict import validate_audit_verdict
        cwd = Path(getattr(args, "workspace", None) or Path.cwd()).resolve()
        as_json = getattr(args, "json", False)
        allow_synth = bool(os.environ.get("AGYIS_SYNTHETIC_TEST") == "1")

        valid, reason, verdict_obj = validate_audit_verdict(
            workspace_dir=cwd,
            allow_synthetic=allow_synth,
        )

        if as_json:
            out = {
                "valid": valid,
                "reason": reason,
                "verdict": verdict_obj.to_dict() if verdict_obj else None,
            }
            print(json.dumps(out, indent=2))
        else:
            print(theme.banner("Agyis Out-of-Band Audit Verdict Status"))
            if valid and verdict_obj:
                print("Status:         CLEARANCE GRANTED (Valid Gate 2 Clearance)")
                print(f"Task ID:        {verdict_obj.task_id}")
                print(f"Verdict:        {verdict_obj.verdict}")
                print(f"Auditor:        {verdict_obj.auditor_role}")
                print(f"Timestamp:      {verdict_obj.timestamp}")
                print(f"Artifact:       {verdict_obj.path}")
            else:
                print("Status:         CLEARANCE BLOCKED")
                print(f"Reason:         {reason}")
                if verdict_obj:
                    print(f"Verdict:        {verdict_obj.verdict}")
                    print(f"Artifact:       {verdict_obj.path}")
            print(theme.rule("━"))

        return 0 if valid else 1
    elif sub in ("aff", "macro", "fitness"):
        from harness.runtime.aff import (
            DEFAULT_AFF_BASELINE_REL_PATH,
            _collect_pkg_facts,
            _discover_workspace_files,
            audit_architectural_fitness,
            audit_test_fitness,
        )
        from harness.runtime.aff_baseline import update_aff_baseline

        cwd = Path(getattr(args, "workspace", None) or Path.cwd()).resolve()
        as_json = getattr(args, "json", False)
        include_tests = bool(getattr(args, "tests", False))
        strict_no_baseline = bool(getattr(args, "strict_no_baseline", False))
        do_update_baseline = bool(getattr(args, "update_baseline", False))

        if do_update_baseline:
            pkg_dir = cwd / "harness" if (cwd / "harness").is_dir() else cwd
            py_files, _ = _discover_workspace_files(pkg_dir)
            facts_by_file = _collect_pkg_facts(py_files, workspace_root=cwd)
            res = update_aff_baseline(cwd, py_files, facts_by_file, cwd / DEFAULT_AFF_BASELINE_REL_PATH)
            if as_json:
                print(json.dumps(res, indent=2))
            elif res.get("ok"):
                print(
                    theme.badge(
                        "PASS",
                        f"AFF baseline {res['mode']}: {res['after']} entries (removed={res['removed']}, tightened={res['tightened']}) -> {res['path']}",
                    )
                )
            else:
                print(
                    theme.badge(
                        "FAIL",
                        f"AFF baseline update rejected: {len(res.get('regressions', []))} regression(s)/new violation(s).",
                    )
                )
                for reg in res.get("regressions", [])[:15]:
                    print(f"  - {reg['key']} ({reg['reason']}): LOC={reg['loc']}, CC={reg['cc']}")
            return 0 if res.get("ok") else 1

        report = audit_architectural_fitness(workspace_root=cwd, strict_no_baseline=strict_no_baseline)
        test_fitness = audit_test_fitness(workspace_root=cwd) if include_tests else None

        if as_json:
            payload = report.to_dict()
            if test_fitness is not None:
                payload["test_fitness"] = test_fitness
            print(json.dumps(payload, indent=2))
        else:
            print_aff_report(report, cwd, test_fitness=test_fitness)

        has_critical_or_major = any(
            d.severity in ("CRITICAL", "MAJOR")
            for d in (report.boundary_defects + report.cycle_defects + report.smell_defects)
        )
        tests_failed = bool(test_fitness and test_fitness.get("hard_rejections_count", 0) > 0)
        return 1 if (report.status == "FAIL" or has_critical_or_major or tests_failed) else 0
    elif sub == "sync-check":
        from harness.release.sync_check import format_sync_check_report, run_sync_check

        cwd = Path(getattr(args, "workspace", None) or Path.cwd()).resolve()
        as_json = getattr(args, "json", False)
        include_site = bool(getattr(args, "include_site", False))

        report = run_sync_check(workspace_root=cwd, include_site=include_site)
        if as_json:
            print(json.dumps(report, indent=2))
        else:
            print(format_sync_check_report(report))
        return 0 if report.get("status") == "PASS" else 1
    elif sub == "fleet-tokens":
        return _run_audit_fleet_tokens(args)
    else:
        sys.stderr.write(theme.badge("FAIL", f"Unknown audit stage '{sub}'.", stream=sys.stderr) + "\n")
        return 1

    return 0


def print_aff_report(report: Any, cwd: Path, test_fitness: Optional[dict[str, Any]] = None) -> None:
    """Renders beautifully styled terminal report for Architectural Fitness Functions."""
    badge_kind = "PASS" if report.status == "PASS" else ("WARN" if report.status == "WARNING" else "FAIL")
    badge_label = "PASS" if report.status == "PASS" else ("WARN" if report.status == "WARNING" else "FAIL")
    print(
        theme.banner(
            "Agyis Architectural Fitness Function (AFF) Report",
            subtitle="Macro Governance & Structural Invariant Verification",
            badge_label=badge_label,
            status=badge_kind,
        )
    )
    print(f" Status:          {report.status}")
    print(f" Fitness Score:   {report.score:.1f}/100")
    print(f" Scanned Files:   {report.scanned_files_count} Python files, {report.scanned_assets_count} JS assets")
    grandfathered = getattr(report, "grandfathered_count", 0)
    stale_baseline = getattr(report, "stale_baseline_count", 0)
    if grandfathered or stale_baseline:
        print(f" Baseline:        {grandfathered} Grandfathered, {stale_baseline} Shrinkable")
    print(f" Latency:         {report.benchmark_latency_s:.4f}s (<0.25s benchmark)")
    print(f" Workspace Root:  {cwd}")
    print(theme.rule())

    total_defects = len(report.boundary_defects) + len(report.cycle_defects) + len(report.smell_defects)
    arrow = theme.style(theme.GLYPHS["ARROW"], "optical")
    if total_defects == 0:
        print(" " + theme.badge("PASS", "Zero architectural defects detected. Invariants strictly satisfied."))
    else:
        if report.boundary_defects:
            print(f"\n{arrow} BOUNDARY DEFECTS ({len(report.boundary_defects)}):")
            for d in report.boundary_defects:
                sev_badge = theme.badge("FAIL" if d.severity == "CRITICAL" else "WARN", "CRIT" if d.severity == "CRITICAL" else "WARN", bracketed=True)
                print(f"  {sev_badge} {d.source_file}:{d.line_number} -> Forbidden import '{d.imported_module}' [{d.rule_name}]")
                if d.remediation:
                    print(f"         Remediation: {d.remediation}")

        if report.cycle_defects:
            print(f"\n{arrow} DEPENDENCY CYCLE DEFECTS ({len(report.cycle_defects)}):")
            for c in report.cycle_defects:
                cycle_str = " -> ".join(c.cycle_path)
                print(f"  {theme.badge('FAIL', 'CRIT', bracketed=True)} Circular Loop: {cycle_str}")
                if c.remediation:
                    print(f"         Remediation: {c.remediation}")

        if report.smell_defects:
            print(f"\n{arrow} STRUCTURAL SMELLS ({len(report.smell_defects)}):")
            for s in report.smell_defects:
                if s.severity == "CRITICAL":
                    sev_badge = theme.badge("FAIL", "CRIT", bracketed=True)
                elif s.severity == "MAJOR":
                    sev_badge = theme.badge("WARN", "MAJR", bracketed=True)
                else:
                    sev_badge = theme.badge("INFO", "WARN", bracketed=True)
                print(f"  {sev_badge} {s.file}:{s.line_number} -> {s.smell_type}: {s.description}")
                if s.remediation:
                    print(f"         Remediation: {s.remediation}")

    if test_fitness is not None:
        print(f"\n{arrow} ANTI-SYNTHETIC TEST FITNESS & MDI (Mock Density Index):")
        print(
            f"  Test Files: {test_fitness['scanned_files']} | Tests: {test_fitness['scanned_tests']} | "
            f"Mocks: {test_fitness['total_mocks']} | Assertions: {test_fitness['total_assertions']} | "
            f"MDI: {test_fitness['mdi']:.3f} | Scan: {test_fitness['benchmark_latency_ms']:.1f}ms"
        )
        print(
            f"  Hard Rejections: {test_fitness['hard_rejections_count']} | "
            f"Warnings: {test_fitness['warnings_count']} | "
            f"Exemptions: {test_fitness['exemptions_count']}"
        )
        top_files = test_fitness.get("top_files") or []
        if top_files:
            print("  File                                               Tests  Mocks  Asserts    MDI  Hard  Warn")
            print("  " + "-" * 90)
            for row in top_files:
                fname = str(row["file"])
                if len(fname) > 48:
                    fname = "..." + fname[-45:]
                print(
                    f"  {fname:<48} {row['tests']:>5} {row['mocks']:>6} {row['assertions']:>8} "
                    f"{row['mdi']:>6.2f} {row['hard_rejections']:>5} {row['warnings']:>5}"
                )

    print(theme.rule("━"))



def print_prune_summary(result: dict, db_path: Path) -> None:
    """Renders human-readable summary of database pruning and compaction."""
    mode_str = "DRY RUN (no database modifications)" if result["dry_run"] else "ACTIVE PRUNING"
    vacuum_str = (
        "Completed successfully"
        if result["vacuum_executed"]
        else ("Skipped (dry-run)" if result["dry_run"] else "Not required (0 rows pruned)")
    )

    def format_bytes(n: int) -> str:
        if n >= 1024 * 1024 * 1024:
            return f"{n / (1024**3):.2f} GB"
        if n >= 1024 * 1024:
            return f"{n / (1024**2):.2f} MB"
        if n >= 1024:
            return f"{n / 1024:.2f} KB"
        return f"{n} bytes"

    print(theme.banner("Agyis Telemetry Compaction & Argument Pruning Policy (Issue #56)"))
    print(f"Database:        {db_path}")
    print(f"Cutoff:          {result['days']} days (sessions completed before {result['cutoff_iso']})")
    print(f"Mode:            {mode_str}")
    print(theme.rule())
    print(f"Sessions:        {result['sessions_affected']:,} eligible sessions")
    print(f"Rows Affected:   {result['rows_affected']:,} tool_calls rows")
    print(f"Bytes Pruned:    {format_bytes(result['bytes_pruned'])} ({result['bytes_pruned']:,} raw string bytes)")
    if result.get("size_before_bytes", 0) > 0:
        before_str = format_bytes(result["size_before_bytes"])
        after_str = format_bytes(result["size_after_bytes"])
        reclaimed_str = format_bytes(result["disk_bytes_reclaimed"])
        print(f"Database Size:   {before_str} -> {after_str} (reclaimed: {reclaimed_str})")
    print(f"Vacuum:          {vacuum_str}")
    print(theme.rule("━"))


def print_integrity_summary(result: dict, db_path: Path) -> None:
    """Renders human-readable summary for database integrity audit and repair."""
    audit = result.get("audit_after") or result.get("audit_before") or result
    counts = audit.get("counts", {})
    dups = audit.get("duplicate_tool_calls", {})
    mm = audit.get("counter_mismatches", {})
    non_utc = audit.get("non_utc_timestamps", {})
    print(theme.banner("Agyis Telemetry Database Integrity Audit"))
    print(f"Database:        {db_path}")
    print(f"Status:          {'HEALTHY' if audit.get('healthy') else 'NEEDS_REPAIR'}")
    if result.get("repaired"):
        act = result.get("actions", {})
        print(f"Repaired:        Dropped {act.get('tool_calls_dropped_total', 0):,} duplicate tool_calls, "
              f"updated {act.get('sessions_counters_updated', 0):,} session counters")
    elif result.get("dry_run"):
        print("Mode:            DRY RUN (no database modifications)")
    print(theme.rule())
    print(f"Rows:            {counts.get('sessions', 0):,} sessions | {counts.get('steps', 0):,} steps | "
          f"{counts.get('tool_calls', 0):,} tool_calls | {counts.get('user_interventions', 0):,} interventions")
    print(f"Duplicates:      {dups.get('total', 0):,} (pass1={dups.get('pass1_same_step', 0):,}, pass2={dups.get('pass2_cross_source', 0):,})")
    print(f"Mismatches:      calls={mm.get('tool_call_count', 0)}, errors={mm.get('tool_error_count', 0)}, "
          f"interventions={mm.get('intervention_count', 0)}, steps={mm.get('total_steps', 0)}, orphans={mm.get('zero_step_orphans', 0)}")
    print(f"Non-UTC TS:      {non_utc.get('total', 0):,}")
    print(theme.rule("━"))

