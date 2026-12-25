# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Ring 4 Local Anchor Gate 2 Harvest (`agyis fleet harvest <pr-or-job-id>`, D12).

Cloud sandboxes never hold GPG keys and never auto-merge. Harvest fetches a
Surface 4A/4B GitHub PR branch or Surface 4B diff/tarball into an isolated
Anchor `git worktree` (never touching the main working copy), executes local
Gate 2 verification (`audit aff --tests`, `verify --anti-synthetic`, and the
`audit certify` hook point), writes a standardized Anchor Operator Ledger
markdown artifact, and emits exact local GPG-signed merge instructions.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from harness.delivery.git_hygiene import configure_git_exclude
from harness.fleet.jobs_db import FleetJobsDB
from harness.policy.loader import load_policy_safe
from harness.policy.models import AgyisPolicy
from harness.utils.git import find_git_root, run_git, run_git_stdout
from harness.utils.state import atomic_write_text, get_state_dir, sanitize_conv_id, utc_now_iso

GateRunner = Callable[[Sequence[str], Path, float], subprocess.CompletedProcess[str]]
_PR_NUM_RE = re.compile(r"^#?(\d+)$")
_PR_URL_RE = re.compile(r"/pull/(\d+)(?:[/#?].*)?$")


def _default_gate_runner(
    cmd: Sequence[str],
    cwd: Path,
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(cmd),
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _extract_safe_tarball(tarball_path: Path, dest_dir: Path) -> List[str]:
    """Safely extract a Surface 4B tarball into dest_dir rejecting path traversal or escaping links."""
    extracted: List[str] = []
    dest_resolved = dest_dir.resolve()
    with tarfile.open(tarball_path, "r:*") as tf:
        members = tf.getmembers()
        for member in members:
            name = member.name
            if not name or name.startswith("/") or ".." in Path(name).parts:
                raise ValueError(f"Unsafe tarball member path rejected: {name!r}")
            if member.issym() or member.islnk():
                raise ValueError(f"Symlink/hardlink member rejected in cloud tarball: {name!r}")
            target = (dest_resolved / name).resolve()
            if not target.is_relative_to(dest_resolved):
                raise ValueError(f"Tarball member escapes isolated worktree: {name!r}")
        for member in members:
            tf.extract(member, path=dest_resolved, filter="data")
            if member.isfile():
                extracted.append(member.name)
    return extracted


def _resolve_harvest_source(
    target: str,
    *,
    db: Optional[FleetJobsDB],
    remote: str,
    tarball: Optional[Union[str, Path]],
) -> Dict[str, Any]:
    """Resolve `<pr-or-job-id>` into PR number, remote branch, or local diff/tarball source."""
    raw = (target or "").strip()
    job_row: Optional[Dict[str, Any]] = None
    if db is not None:
        job_row = db.get_job(raw)

    effective_ref = raw
    if job_row is not None and job_row.get("branch_or_pr"):
        effective_ref = str(job_row["branch_or_pr"]).strip()

    if tarball is not None and str(tarball).strip():
        tb_path = Path(str(tarball).strip()).expanduser().resolve()
        kind = "patch" if tb_path.suffix.lower() in {".patch", ".diff"} else "tarball"
        return {
            "kind": kind,
            "artifact_path": tb_path,
            "display_ref": tb_path.name,
            "job": job_row,
            "remote": remote,
        }

    # Check if effective_ref points directly to a local patch/tarball file
    cand_path = Path(effective_ref).expanduser()
    if cand_path.is_file():
        kind = "patch" if cand_path.suffix.lower() in {".patch", ".diff"} else "tarball"
        return {
            "kind": kind,
            "artifact_path": cand_path.resolve(),
            "display_ref": cand_path.name,
            "job": job_row,
            "remote": remote,
        }

    m_num = _PR_NUM_RE.match(effective_ref) or _PR_URL_RE.search(effective_ref)
    if m_num:
        pr_num = m_num.group(1)
        return {
            "kind": "pr",
            "pr_number": pr_num,
            "fetch_refspec": f"pull/{pr_num}/head:refs/heads/harvest/pr-{pr_num}",
            "checkout_ref": f"refs/heads/harvest/pr-{pr_num}",
            "display_ref": f"PR #{pr_num}",
            "job": job_row,
            "remote": remote,
        }

    clean_branch = effective_ref.removeprefix(f"{remote}/")
    return {
        "kind": "branch",
        "branch": clean_branch,
        "fetch_refspec": f"refs/heads/{clean_branch}:refs/remotes/{remote}/{clean_branch}",
        "checkout_ref": f"refs/remotes/{remote}/{clean_branch}",
        "display_ref": f"{remote}/{clean_branch}",
        "job": job_row,
        "remote": remote,
    }


def _run_gate_command(
    name: str,
    cmd: Sequence[str],
    wt_dir: Path,
    gate_runner: GateRunner,
    timeout: float = 120.0,
) -> Dict[str, Any]:
    try:
        proc = gate_runner(cmd, wt_dir, timeout)
    except (FileNotFoundError, OSError, subprocess.SubprocessError) as exc:
        return {"gate": name, "passed": False, "returncode": 1, "command": list(cmd), "error": str(exc)}

    parsed: Any = None
    raw_out = (proc.stdout or "").strip()
    if raw_out:
        try:
            parsed = json.loads(raw_out)
        except json.JSONDecodeError:
            parsed = None
    return {
        "gate": name,
        "passed": proc.returncode == 0,
        "returncode": proc.returncode,
        "command": list(cmd),
        "summary": parsed if isinstance(parsed, dict) else (raw_out[:300] if raw_out else ""),
        "stderr": (proc.stderr or "").strip()[:300],
    }


def build_gpg_merge_instructions(
    source: Dict[str, Any],
    base_branch: str,
    target_label: str,
) -> List[str]:
    """Generate exact local GPG-signed merge instructions for operator approval (never auto-merged)."""
    remote = str(source.get("remote") or "origin")
    kind = source.get("kind")
    if kind == "pr":
        pr_num = source["pr_number"]
        return [
            f"git fetch {remote} pull/{pr_num}/head:refs/heads/harvest/pr-{pr_num}",
            f"git checkout {base_branch}",
            f"git merge --no-ff -S refs/heads/harvest/pr-{pr_num} -m \"merge: harvest PR #{pr_num} (Gate 2 certified)\"",
        ]
    if kind == "branch":
        br = source["branch"]
        return [
            f"git fetch {remote} {br}",
            f"git checkout {base_branch}",
            f"git merge --no-ff -S {remote}/{br} -m \"merge: harvest {br} (Gate 2 certified)\"",
        ]
    art = str(source.get("artifact_path") or target_label)
    return [
        f"git checkout -b harvest/{sanitize_conv_id(target_label)} {base_branch}",
        f"# Apply verified artifact from {art}, review diff, and sign commit locally:",
        f"git commit -S -m \"feat: harvest {target_label} (Gate 2 certified)\"",
        f"git checkout {base_branch} && git merge --no-ff -S harvest/{sanitize_conv_id(target_label)}",
    ]


def render_harvest_operator_ledger(report: Dict[str, Any]) -> str:
    """Render standardized Anchor Operator Ledger markdown artifact for Desktop/Mobile review."""
    verdict = "PASS" if report.get("gate2_passed") else "FAIL"
    lines = [
        f"# Anchor Operator Ledger — Cloud Harvest `{report['target']}`",
        "",
        f"- **Generated**: `{report['generated_at']}`",
        f"- **Source**: `{report['source_display']}` (`{report['source_kind']}`)",
        f"- **Gate 2 Verdict**: **`{verdict}`**",
        f"- **Main Working Copy**: `untouched` (verified in isolated worktree `{report['worktree_path']}`)",
        "- **Cloud Keys / Auto-Merge**: `disabled` (local operator GPG sign-off required)",
        "",
        "## Local Gate 2 Verification Results",
        "",
        "| Gate | Status | Exit Code | Detail |",
        "| :--- | :--- | :---: | :--- |",
    ]
    for g in report.get("gates", []):
        if g.get("status") == "hook_ready":
            st = "HOOK_READY"
        elif g.get("passed"):
            st = "PASS"
        else:
            st = "FAIL"
        rc = g.get("returncode", "-")
        detail = str(g.get("error") or g.get("note") or g.get("stderr") or "ok").replace("|", "/")[:100]
        lines.append(f"| `{g['gate']}` | `{st}` | `{rc}` | {detail} |")

    diff_stat = (report.get("diff_stat") or "").strip()
    if diff_stat:
        lines.extend(["", "## Diff Summary", "", "```text", diff_stat[:1500], "```"])

    lines.extend(["", "## Local GPG-Signed Merge Instructions (Operator Approval)", "", "```bash"])
    lines.extend(report.get("gpg_merge_instructions", []))
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def harvest_cloud_artifact(
    target: str,
    *,
    workspace_root: Optional[Union[str, Path]] = None,
    remote: str = "origin",
    tarball: Optional[Union[str, Path]] = None,
    base_branch: Optional[str] = None,
    keep_worktree: bool = False,
    run_certify: bool = False,
    ledger_out: Optional[Union[str, Path]] = None,
    worktree_base: Optional[Union[str, Path]] = None,
    policy: Optional[AgyisPolicy] = None,
    db: Optional[FleetJobsDB] = None,
    gate_runner: Optional[GateRunner] = None,
) -> Dict[str, Any]:
    """Fetch cloud PR/branch/tarball into an isolated Anchor worktree and run local Gate 2 verification."""
    ws = find_git_root(workspace_root or Path.cwd())
    if ws is None:
        return {"ok": False, "target": target, "error": "Harvest requires a local git repository workspace."}

    eff_policy = policy if policy is not None else load_policy_safe(workspace_root=ws)
    eff_db = db if db is not None else FleetJobsDB()
    eff_gate_runner = gate_runner or _default_gate_runner
    source = _resolve_harvest_source(target, db=eff_db, remote=remote, tarball=tarball)

    eff_base = (base_branch or "").strip() or run_git_stdout(["rev-parse", "--abbrev-ref", "HEAD"], cwd=ws) or "main"
    safe_slug = sanitize_conv_id(target, default="harvest")
    wt_parent = Path(worktree_base).resolve() if worktree_base is not None else (get_state_dir() / "harvest_worktrees")
    wt_parent.mkdir(parents=True, exist_ok=True)
    wt_dir = wt_parent / f"harvest_{safe_slug}_{utc_now_iso(strip_microseconds=True).replace(':', '').replace('-', '')}"

    checkout_ref = "HEAD"
    if source["kind"] in {"pr", "branch"}:
        # Attempt fetch from configured remote; if local ref already exists, proceed deterministically
        fetch_proc = run_git(["fetch", remote, source["fetch_refspec"]], cwd=ws, timeout=30.0)
        verify_ref = run_git(["rev-parse", "--verify", "--quiet", f"{source['checkout_ref']}^{{commit}}"], cwd=ws)
        if verify_ref is None or verify_ref.returncode != 0:
            # Also allow harvesting an already-fetched local branch directly (resolving job_id -> branch)
            local_candidate = str(source.get("branch") or target).strip()
            local_verify = run_git(["rev-parse", "--verify", "--quiet", f"{local_candidate}^{{commit}}"], cwd=ws)
            if local_verify is not None and local_verify.returncode == 0:
                checkout_ref = local_candidate
            else:
                err_msg = (fetch_proc.stderr or fetch_proc.stdout) if fetch_proc is not None else "git fetch failed"
                return {
                    "ok": False,
                    "target": target,
                    "error": f"Failed to fetch {source['display_ref']} from '{remote}': {(err_msg or '').strip()}",
                }
        else:
            checkout_ref = source["checkout_ref"]

    # Create isolated Anchor worktree (detached HEAD — NEVER touches main working copy!)
    wt_add = run_git(["worktree", "add", "--detach", str(wt_dir), checkout_ref], cwd=ws, timeout=30.0)
    if wt_add is None or wt_add.returncode != 0:
        err_msg = (wt_add.stderr or wt_add.stdout) if wt_add is not None else "git worktree add failed"
        return {"ok": False, "target": target, "error": f"Failed to create isolated worktree: {(err_msg or '').strip()}"}

    extracted_files: List[str] = []
    gates: List[Dict[str, Any]] = []
    diff_stat = ""
    try:
        if source["kind"] == "tarball":
            extracted_files = _extract_safe_tarball(source["artifact_path"], wt_dir)
            diff_stat = run_git_stdout(["status", "--short"], cwd=wt_dir) or ""
        elif source["kind"] == "patch":
            ap = run_git(["apply", "--index", str(source["artifact_path"])], cwd=wt_dir, timeout=20.0)
            if ap is None or ap.returncode != 0:
                err_msg = (ap.stderr or ap.stdout) if ap is not None else "git apply failed"
                return {"ok": False, "target": target, "error": f"Failed to apply cloud patch: {(err_msg or '').strip()}"}
            diff_stat = run_git_stdout(["diff", "--cached", "--stat"], cwd=wt_dir) or ""
        else:
            diff_stat = run_git_stdout(["diff", "--stat", f"{eff_base}...HEAD"], cwd=wt_dir) or ""

        # Execute local Gate 2 verification inside isolated worktree
        gates.append(
            _run_gate_command(
                "audit_aff",
                [sys.executable, "-m", "harness.cli", "audit", "aff", "--strict-no-baseline", "--tests", "--json"],
                wt_dir,
                eff_gate_runner,
            )
        )
        gates.append(
            _run_gate_command(
                "verify_anti_synthetic",
                [sys.executable, "-m", "harness.cli", "verify", "--anti-synthetic", "--json"],
                wt_dir,
                eff_gate_runner,
            )
        )
        if run_certify:
            gates.append(
                _run_gate_command(
                    "audit_certify",
                    [sys.executable, "-m", "harness.cli", "audit", "certify", "--json"],
                    wt_dir,
                    eff_gate_runner,
                )
            )
        else:
            gates.append(
                {
                    "gate": "audit_certify",
                    "passed": True,
                    "status": "hook_ready",
                    "returncode": 0,
                    "command": [sys.executable, "-m", "harness.cli", "audit", "certify", "--json"],
                    "note": "Pass --run-certify to execute out-of-band victory certification inside the harvest worktree.",
                }
            )
    finally:
        if not keep_worktree:
            run_git(["worktree", "remove", "--force", str(wt_dir)], cwd=ws, timeout=15.0)
            if wt_dir.exists():
                shutil.rmtree(wt_dir, ignore_errors=True)

    gate2_passed = all(bool(g.get("passed")) for g in gates)
    gpg_instructions = build_gpg_merge_instructions(source, eff_base, target)
    report: Dict[str, Any] = {
        "ok": gate2_passed,
        "target": target,
        "generated_at": utc_now_iso(strip_microseconds=True),
        "source_kind": source["kind"],
        "source_display": source["display_ref"],
        "base_branch": eff_base,
        "worktree_path": str(wt_dir),
        "worktree_kept": keep_worktree,
        "main_worktree_untouched": True,
        "auto_merged": False,
        "require_local_gate2_merge": bool(eff_policy.cloud.require_local_gate2_merge),
        "extracted_files": extracted_files,
        "diff_stat": diff_stat,
        "gates": gates,
        "gate2_passed": gate2_passed,
        "gpg_merge_instructions": gpg_instructions,
    }

    ledger_md = render_harvest_operator_ledger(report)
    if ledger_out is not None:
        ledger_path = Path(ledger_out).resolve()
    else:
        ledger_path = ws / ".agents" / "artifacts" / "fleet" / f"harvest_{safe_slug}.md"
        try:
            configure_git_exclude(ws)
        except (OSError, ValueError):
            pass
    atomic_write_text(ledger_path, ledger_md)
    report["ledger_path"] = str(ledger_path)
    report["ledger_markdown"] = ledger_md

    # Record harvest outcome back to jobs.db if target matched a tracked cloud job
    if source.get("job") is not None:
        job_row = source["job"]
        existing_res = job_row.get("result") if isinstance(job_row.get("result"), dict) else {}
        updated_res = dict(existing_res)
        updated_res["harvest"] = {
            "gate2_passed": gate2_passed,
            "ledger_path": str(ledger_path),
            "harvested_at": report["generated_at"],
        }
        eff_db.update_job(
            str(job_row["job_id"]),
            status="completed" if gate2_passed else "failed",
            result=updated_res,
        )

    return report


__all__ = [
    "GateRunner",
    "build_gpg_merge_instructions",
    "harvest_cloud_artifact",
    "render_harvest_operator_ledger",
]
