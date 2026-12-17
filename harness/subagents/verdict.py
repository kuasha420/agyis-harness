# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Out-of-band auditor verdict schema, generation, and validation (ADR-014, ADR-022, Issue #66).
Provides dual-gate verification fence integration for independent auditor sign-off.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
from typing import Optional, Tuple

from harness.utils.git import find_git_root, run_git_stdout

_logger = logging.getLogger(__name__)


def _resolve_git_commit_binding(workspace_dir: Path) -> Tuple[Optional[str], Optional[str]]:
    """Returns (head_sha, tree_hash) for workspace_dir when inside a git repo with HEAD."""
    if find_git_root(workspace_dir) is None:
        return None, None
    head_sha = run_git_stdout(["rev-parse", "--verify", "HEAD"], cwd=workspace_dir)
    tree_hash = run_git_stdout(["rev-parse", "--verify", "HEAD^{tree}"], cwd=workspace_dir)
    return (head_sha or None), (tree_hash or None)


def _is_clean_matching_certified_commit(workspace_dir: Path, verdict_obj: AuditVerdict) -> bool:
    """Returns True when git working tree is clean and HEAD/tree_hash match the certified verdict."""
    if not verdict_obj.head_sha or not verdict_obj.tree_hash:
        return False
    git_root = find_git_root(workspace_dir)
    if git_root is None:
        return False
    cur_head, cur_tree = _resolve_git_commit_binding(workspace_dir)
    if cur_head != verdict_obj.head_sha or cur_tree != verdict_obj.tree_hash:
        return False
    status_out = run_git_stdout(["status", "--porcelain", "-uall"], cwd=git_root, strip=False)
    if status_out is None:
        return False
    rel_verdict: Optional[str] = None
    if verdict_obj.path is not None:
        try:
            rel_verdict = verdict_obj.path.resolve().relative_to(git_root.resolve()).as_posix()
        except (ValueError, OSError):
            rel_verdict = None
    for raw_line in status_out.splitlines():
        if not raw_line.strip():
            continue
        code = raw_line[:2]
        path_part = raw_line[3:].strip().strip('"')
        if "->" in path_part:
            path_part = path_part.split("->")[-1].strip().strip('"')
        if code == "??" and rel_verdict and Path(path_part).as_posix() == rel_verdict:
            continue
        return False
    return True


@dataclass
class AuditVerdict:
    """Dataclass encapsulating out-of-band auditor verification verdict."""

    task_id: str
    verdict: str = "VICTORY CONFIRMED"
    protocol_version: str = "2026.1"
    auditor_role: str = "auditor"
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    test_suite: dict = field(
        default_factory=lambda: {
            "command": "./agyis test",
            "exit_code": 0,
            "total_tests": 0,
            "passed_tests": 0,
            "failed_tests": 0,
            "benchmark_latency_s": 0.0,
        }
    )
    doctor_audit: dict = field(
        default_factory=lambda: {
            "ok_count": 0,
            "missing_count": 0,
            "outdated_count": 0,
        }
    )
    aff_audit: Optional[dict] = None
    head_sha: Optional[str] = None
    tree_hash: Optional[str] = None
    path: Optional[Path] = None

    def to_dict(self) -> dict:
        d = {
            "protocol_version": self.protocol_version,
            "verdict": self.verdict,
            "task_id": self.task_id,
            "auditor_role": self.auditor_role,
            "timestamp": self.timestamp,
            "test_suite": dict(self.test_suite),
            "doctor_audit": dict(self.doctor_audit),
        }
        if self.aff_audit is not None:
            d["aff_audit"] = dict(self.aff_audit)
        if self.head_sha is not None:
            d["head_sha"] = self.head_sha
        if self.tree_hash is not None:
            d["tree_hash"] = self.tree_hash
        return d

    @classmethod
    def from_dict(cls, d: dict, path: Optional[Path] = None) -> AuditVerdict:
        raw_aff = d.get("aff_audit")
        raw_head = d.get("head_sha")
        raw_tree = d.get("tree_hash")
        return cls(
            protocol_version=str(d.get("protocol_version", "2026.1")),
            verdict=str(d.get("verdict", "VICTORY CONFIRMED")),
            task_id=str(d.get("task_id", "DEFAULT")),
            auditor_role=str(d.get("auditor_role", "auditor")),
            timestamp=str(d.get("timestamp", "")),
            test_suite=dict(d.get("test_suite") or {}),
            doctor_audit=dict(d.get("doctor_audit") or {}),
            aff_audit=dict(raw_aff) if isinstance(raw_aff, dict) else None,
            head_sha=str(raw_head).strip() if isinstance(raw_head, str) and raw_head.strip() else None,
            tree_hash=str(raw_tree).strip() if isinstance(raw_tree, str) and raw_tree.strip() else None,
            path=path,
        )


def _find_candidate_verdict_file(
    workspace_dir: Path,
    brain_dir: Optional[Path] = None,
) -> Optional[Path]:
    """Resolves the candidate audit verdict file according to the discovery order."""
    # 1. Environment variable override
    env_path = os.environ.get("AGYIS_AUDIT_VERDICT_PATH")
    if env_path:
        p = Path(env_path)
        if p.is_file():
            return p

    # 2. workspace_dir / .agents / artifacts / audit_verdict.json
    p2 = workspace_dir / ".agents" / "artifacts" / "audit_verdict.json"
    if p2.is_file():
        return p2

    # 3. workspace_dir / .agents / teamwork / audit_verdict.json
    p3 = workspace_dir / ".agents" / "teamwork" / "audit_verdict.json"
    if p3.is_file():
        return p3

    # 4. brain_dir / audit_verdict.json
    if brain_dir:
        p4 = Path(brain_dir) / "audit_verdict.json"
        if p4.is_file():
            return p4

    # 5. Newest *audit_verdict*.json or *verdict*.json in artifacts or brain_dir
    candidates: list[Path] = []
    search_dirs = [workspace_dir / ".agents" / "artifacts"]
    if brain_dir and Path(brain_dir).is_dir():
        search_dirs.append(Path(brain_dir))

    for s_dir in search_dirs:
        if s_dir.is_dir():
            try:
                for item in s_dir.iterdir():
                    if item.is_file() and item.suffix.lower() == ".json":
                        name_lower = item.name.lower()
                        if "verdict" in name_lower:
                            candidates.append(item)
            except OSError as exc:
                _logger.debug("Skipping unreadable verdict directory %s: %s", s_dir, exc)

    if candidates:
        # Sort by mtime descending
        candidates.sort(key=lambda x: x.stat().st_mtime, reverse=True)
        return candidates[0]

    return None


def validate_audit_verdict(
    workspace_dir: Path,
    brain_dir: Optional[Path] = None,
    max_age_seconds: int = 3600,
    allow_synthetic: bool = False,
) -> Tuple[bool, Optional[str], Optional[AuditVerdict]]:
    """
    Validates the presence, structure, verdict, test suite status, and freshness
    of an out-of-band audit verdict (Gate 2).
    """
    candidate_path = _find_candidate_verdict_file(workspace_dir, brain_dir)
    if candidate_path is None or not candidate_path.is_file():
        return (
            False,
            "Out-of-band auditor clearance missing (audit_verdict.json not found)",
            None,
        )

    try:
        data = json.loads(candidate_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        return (False, f"Corrupted audit verdict file: {err}", None)

    if not isinstance(data, dict):
        return (False, "Corrupted audit verdict file: root must be JSON object", None)

    verdict_obj = AuditVerdict.from_dict(data, path=candidate_path)

    # Verdict status validation
    v_norm = verdict_obj.verdict.strip().upper()
    if v_norm == "PROVISIONAL":
        return (
            False,
            "Provisional audit verdict cannot grant Gate 2 clearance (--skip-tests is non-certifying)",
            verdict_obj,
        )
    if v_norm not in ("VICTORY CONFIRMED", "PASS"):
        return (
            False,
            f"Auditor rejected victory ({verdict_obj.verdict})",
            verdict_obj,
        )

    # Test suite failure check
    test_suite = verdict_obj.test_suite
    exit_code = test_suite.get("exit_code", -1)
    failed_tests = test_suite.get("failed_tests", 0)
    total_tests = test_suite.get("total_tests", 0)

    if not allow_synthetic:
        if exit_code != 0 or failed_tests != 0:
            return (
                False,
                f"Test suite reported failure (exit code {exit_code}, {failed_tests} failed)",
                verdict_obj,
            )

    # Freshness / staleness validation
    if not allow_synthetic and max_age_seconds > 0:
        ts_str = verdict_obj.timestamp
        if not ts_str:
            return (False, "Audit verdict timestamp missing", verdict_obj)
        try:
            # Handle ISO-8601 timestamps
            if ts_str.endswith("Z"):
                ts_str_clean = ts_str[:-1] + "+00:00"
            else:
                ts_str_clean = ts_str
            dt = datetime.fromisoformat(ts_str_clean)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            now_utc = datetime.now(timezone.utc)
            age_s = (now_utc - dt).total_seconds()
            if age_s > max_age_seconds and not _is_clean_matching_certified_commit(workspace_dir, verdict_obj):
                return (
                    False,
                    f"Audit verdict is stale ({int(age_s)}s > {max_age_seconds}s limit)",
                    verdict_obj,
                )
        except ValueError as err:
            return (False, f"Unparseable audit verdict timestamp: {err}", verdict_obj)

    if not allow_synthetic:
        if isinstance(total_tests, bool) or not isinstance(total_tests, int) or total_tests <= 0:
            return (
                False,
                f"Test suite reported zero executed tests (total_tests={total_tests}); unverified clearance rejected",
                verdict_obj,
            )
        if isinstance(verdict_obj.aff_audit, dict):
            aff_status = str(verdict_obj.aff_audit.get("status", "")).strip().upper()
            if aff_status in ("FAIL", "ERROR"):
                return (
                    False,
                    f"Architectural fitness audit reported {aff_status}",
                    verdict_obj,
                )

    return (True, None, verdict_obj)


def generate_audit_verdict(
    workspace_dir: Path,
    task_id: str = "DEFAULT",
    verdict: str = "VICTORY CONFIRMED",
    test_suite_result: Optional[dict] = None,
    doctor_result: Optional[dict] = None,
    output_path: Optional[Path] = None,
    auditor_role: str = "auditor",
    aff_result: Optional[dict] = None,
    head_sha: Optional[str] = None,
    tree_hash: Optional[str] = None,
) -> AuditVerdict:
    """
    Generates and persists an AuditVerdict JSON artifact.
    Default destination is <workspace_dir>/.agents/artifacts/audit_verdict.json.
    """
    dest = output_path or (workspace_dir / ".agents" / "artifacts" / "audit_verdict.json")
    dest.parent.mkdir(parents=True, exist_ok=True)

    default_suite = {
        "command": "./agyis test",
        "exit_code": 0,
        "total_tests": 0,
        "passed_tests": 0,
        "failed_tests": 0,
        "benchmark_latency_s": 0.0,
    }
    if test_suite_result:
        default_suite.update(test_suite_result)

    default_doctor = {
        "ok_count": 0,
        "missing_count": 0,
        "outdated_count": 0,
    }
    if doctor_result:
        default_doctor.update(doctor_result)

    resolved_head, resolved_tree = (
        (head_sha, tree_hash)
        if (head_sha is not None and tree_hash is not None)
        else _resolve_git_commit_binding(workspace_dir)
    )
    eff_head = head_sha if head_sha is not None else resolved_head
    eff_tree = tree_hash if tree_hash is not None else resolved_tree

    verdict_obj = AuditVerdict(
        task_id=task_id,
        verdict=verdict,
        protocol_version="2026.1",
        auditor_role=auditor_role,
        timestamp=datetime.now(timezone.utc).isoformat(),
        test_suite=default_suite,
        doctor_audit=default_doctor,
        aff_audit=dict(aff_result) if aff_result is not None else None,
        head_sha=eff_head,
        tree_hash=eff_tree,
        path=dest,
    )

    dest.write_text(json.dumps(verdict_obj.to_dict(), indent=2), encoding="utf-8")
    return verdict_obj
