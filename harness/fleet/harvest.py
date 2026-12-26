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
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union
import uuid
import zlib

from harness.delivery.git_hygiene import configure_git_exclude
from harness.fleet.board_db import FleetBoardDB
from harness.fleet.cloud import check_cloud_cleanroom
from harness.fleet.jobs_db import FleetJobsDB
from harness.fleet.manifest import FleetManifest, FleetNode, load_manifest
from harness.fleet.sync_git import LocalShellRunner, _safe_fleet_slug, fetch_remote_worker_branch
from harness.policy.loader import load_policy_safe
from harness.policy.models import AgyisPolicy
from harness.utils.git import find_git_root, run_git, run_git_stdout
from harness.utils.state import atomic_write_text, get_state_dir, sanitize_conv_id, utc_now_iso

GateRunner = Callable[[Sequence[str], Path, float], subprocess.CompletedProcess[str]]
_PR_NUM_RE = re.compile(r"^#?(\d+)$")
_PR_URL_RE = re.compile(r"/pull/(\d+)(?:[/#?].*)?$")
_FORBIDDEN_PATCH_MODE_RE = re.compile(
    r"^(?:(?:new file mode|new mode)\s+|index\s+[0-9a-fA-F]+\.\.[0-9a-fA-F]+\s+)(120000|160000)\b",
    re.MULTILINE,
)
_PATCH_PATH_HEADER_RE = re.compile(r"^(?:diff --git\s+a/(.+?)\s+b/(.+)|(?:\+\+\+|---)\s+[ab]/(.+))$", re.MULTILINE)
MAX_TARBALL_MEMBERS = 5000
MAX_TARBALL_BYTES = 100 * 1024 * 1024
MAX_PATCH_BYTES = 20 * 1024 * 1024
_CLOUD_HARVEST_KINDS = frozenset({"pr", "branch", "tarball", "patch"})


def _default_gate_runner(cmd: Sequence[str], cwd: Path, timeout: float) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    harness_root = str(Path(__file__).resolve().parents[2])
    existing_pp = [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
    if harness_root not in existing_pp:
        existing_pp.append(harness_root)
        env["PYTHONPATH"] = os.pathsep.join(existing_pp)
    return subprocess.run(list(cmd), cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False, env=env)


def _cleanup_harvest_worktree(ws: Path, wt_dir: Path) -> None:
    """Force-remove an isolated harvest worktree and prune stale git worktree metadata."""
    run_git(["worktree", "remove", "--force", str(wt_dir)], cwd=ws, timeout=15.0)
    if wt_dir.exists():
        shutil.rmtree(wt_dir, ignore_errors=True)
    run_git(["worktree", "prune"], cwd=ws, timeout=15.0)


def _validate_tarball_member(member: tarfile.TarInfo, dest_resolved: Path) -> Tuple[Path, str]:
    """Validate a single tar member against traversal, links, devices, setuid/setgid, and .git tampering."""
    name = member.name
    if not name or "\x00" in name or "\\" in name or name.startswith("/") or (len(name) >= 2 and name[1] == ":"):
        raise ValueError(f"Unsafe tarball member path rejected: {name!r}")
    if Path(name).is_absolute() or ".." in Path(name).parts or ".." in name.split("/"):
        raise ValueError(f"Unsafe tarball member path rejected: {name!r}")
    norm_parts = [p for p in Path(name).parts if p not in ("", ".")]
    if any(p.lower() == ".git" for p in norm_parts):
        raise ValueError(f"Refusing to extract .git metadata from cloud tarball: {name!r}")
    if member.issym() or member.islnk():
        raise ValueError(f"Symlink/hardlink member rejected in cloud tarball: {name!r}")
    if member.isdev() or member.ischr() or member.isblk() or member.isfifo():
        raise ValueError(f"Device/FIFO special member rejected in cloud tarball: {name!r}")
    is_sparse = member.type == tarfile.GNUTYPE_SPARSE or any(
        k.startswith("GNU.sparse") for k in (member.pax_headers or {})
    )
    if is_sparse or not (member.isreg() or member.isdir()):
        raise ValueError(f"Unsupported special member type rejected in cloud tarball: {name!r}")
    if int(member.mode) & (stat.S_ISUID | stat.S_ISGID):
        raise ValueError(f"Setuid/setgid mode ({oct(member.mode)}) rejected in cloud tarball: {name!r}")
    if member.size < 0:
        raise ValueError(f"Negative member size rejected in cloud tarball: {name!r}")

    cur = dest_resolved
    for part in norm_parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"Refusing to traverse or overwrite symlink inside worktree: {name!r}")

    target = cur.resolve()
    if not target.is_relative_to(dest_resolved):
        raise ValueError(f"Tarball member escapes isolated worktree: {name!r}")
    rel_resolved = target.relative_to(dest_resolved)
    if any(p.lower() == ".git" for p in rel_resolved.parts):
        raise ValueError(f"Resolved tarball target references .git metadata: {name!r}")
    return target, (Path(*norm_parts).as_posix() if norm_parts else "")


def _extract_safe_tarball(
    tarball_path: Path,
    dest_dir: Path,
    *,
    max_members: int = MAX_TARBALL_MEMBERS,
    max_total_bytes: int = MAX_TARBALL_BYTES,
    extracted_dirs: Optional[List[str]] = None,
) -> List[str]:
    """Safely extract a Surface 4B tarball rejecting traversal, links, devices, setuid/setgid, and archive bombs."""
    if not tarball_path.is_file():
        raise FileNotFoundError(f"Cloud tarball not found: {tarball_path}")
    extracted: List[str] = []
    dest_resolved = dest_dir.resolve()
    validated: List[Tuple[tarfile.TarInfo, Path, str]] = []
    member_count = 0
    total_bytes = 0
    try:
        with tarfile.open(tarball_path, "r:*") as tf:
            while (member := tf.next()) is not None:
                member_count += 1
                if member_count > max_members:
                    raise ValueError(f"Cloud tarball exceeds member limit ({max_members} entries rejected as archive bomb)")
                target, norm_rel = _validate_tarball_member(member, dest_resolved)
                total_bytes += int(member.size)
                if total_bytes > max_total_bytes:
                    raise ValueError(
                        f"Cloud tarball exceeds uncompressed byte cap ({total_bytes} > {max_total_bytes} bytes; archive bomb rejected)"
                    )
                validated.append((member, target, norm_rel))

            actual_bytes = 0
            for member, target, norm_rel in validated:
                if member.isdir():
                    if target != dest_resolved:
                        target.mkdir(parents=True, exist_ok=True)
                        if extracted_dirs is not None and norm_rel:
                            extracted_dirs.append(norm_rel)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is None:
                    raise ValueError(f"Unable to read regular tarball member: {member.name!r}")
                open_flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
                fd = os.open(target, open_flags, 0o600)
                with src, os.fdopen(fd, "wb") as dst:
                    while (chunk := src.read(65536)):
                        actual_bytes += len(chunk)
                        if actual_bytes > max_total_bytes:
                            raise ValueError(f"Cloud tarball stream exceeded uncompressed byte cap ({max_total_bytes} bytes)")
                        dst.write(chunk)
                os.chmod(target, (((int(member.mode) & 0o777) or 0o644) & ~0o022) | 0o600)
                extracted.append(norm_rel or member.name)
    except (tarfile.TarError, EOFError, zlib.error, OSError) as exc:
        if isinstance(exc, FileNotFoundError):
            raise
        raise ValueError(f"Invalid or corrupt cloud tarball: {exc}") from exc
    return extracted


def _verify_staged_patch_entries(wt_dir: Path) -> Tuple[bool, str]:
    """Verify staged patch entries contain no symlink (120000), gitlink (160000), or .git paths."""
    raw_proc = run_git(["-c", "core.quotePath=false", "diff", "--cached", "--raw", "-z"], cwd=wt_dir, timeout=15.0)
    if raw_proc is None or raw_proc.returncode != 0:
        return False, "Failed to verify staged cloud patch file modes."
    tokens = (raw_proc.stdout or "").split("\x00")
    i = 0
    while i < len(tokens):
        meta = tokens[i]
        if not meta:
            i += 1
            continue
        fields = meta.lstrip(":").split()
        new_mode = fields[1] if len(fields) >= 2 else ""
        status = fields[4] if len(fields) >= 5 else ""
        path_count = 2 if status.startswith(("R", "C")) else 1
        paths = tokens[i + 1 : i + 1 + path_count]
        if new_mode in {"120000", "160000"}:
            return False, f"Cloud patch rejected: forbidden git mode {new_mode} (symlink/gitlink) on {paths[-1] if paths else ''!r}."
        for rel_p in paths:
            if any(part.lower() == ".git" for part in Path(rel_p).parts):
                return False, f"Cloud patch rejected: refuses to touch .git path {rel_p!r}."
        i += 1 + path_count
    return True, ""


def _apply_safe_patch(patch_path: Path, wt_dir: Path, *, max_bytes: int = MAX_PATCH_BYTES) -> Tuple[bool, str]:
    """Validate and apply a Surface 4B patch via `git apply --check --index` then `git apply --index`."""
    if not patch_path.is_file():
        return False, f"Cloud patch file not found: {patch_path}"
    try:
        size = patch_path.stat().st_size
        if size <= 0:
            return False, "Cloud patch file is empty."
        if size > max_bytes:
            return False, f"Cloud patch exceeds size cap ({size} > {max_bytes} bytes)."
        raw = patch_path.read_bytes()
    except OSError as exc:
        return False, f"Failed to read cloud patch: {exc}"
    if not raw.strip():
        return False, "Cloud patch file is empty or whitespace-only."
    if b"\x00" in raw:
        return False, "Cloud patch contains raw NUL bytes (corrupt or raw binary input rejected)."
    text = raw.decode("utf-8", errors="replace")
    mode_hit = _FORBIDDEN_PATCH_MODE_RE.search(text)
    if mode_hit is not None:
        return False, f"Cloud patch rejected: forbidden git mode {mode_hit.group(1)} (symlink/gitlink)."
    for m_path in _PATCH_PATH_HEADER_RE.finditer(text):
        for cand in m_path.groups():
            if cand and any(part.lower() == ".git" for part in Path(cand.strip().strip('"')).parts):
                return False, f"Cloud patch rejected: refuses to touch .git path {cand.strip()!r}."

    chk = run_git(["apply", "--check", "--index", "--", str(patch_path)], cwd=wt_dir, timeout=20.0)
    if chk is None or chk.returncode != 0:
        err_msg = (chk.stderr or chk.stdout) if chk is not None else "git apply --check failed"
        return False, f"Cloud patch check failed: {(err_msg or '').strip()}"
    ap = run_git(["apply", "--index", "--", str(patch_path)], cwd=wt_dir, timeout=20.0)
    if ap is None or ap.returncode != 0:
        err_msg = (ap.stderr or ap.stdout) if ap is not None else "git apply failed"
        return False, f"Failed to apply cloud patch: {(err_msg or '').strip()}"
    return _verify_staged_patch_entries(wt_dir)


def _run_cleanroom_gate(
    wt_dir: Path,
    policy: AgyisPolicy,
    extra_paths: Sequence[str] = (),
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Run check_cloud_cleanroom inside an isolated harvest worktree covering tracked + untracked/extracted files."""
    extra_norm: List[str] = []
    for p in extra_paths:
        if not p or not p.strip():
            continue
        norm = p.strip().replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        norm = norm.strip("/")
        if norm:
            extra_norm.append(norm)
    if (wt_dir / ".dirtyroom").exists() and ".dirtyroom" not in extra_norm:
        extra_norm.append(".dirtyroom")

    def _worktree_ls_files(cmd: Sequence[str], cwd: Optional[Path], timeout: float) -> subprocess.CompletedProcess[str]:
        proc = run_git(["-c", "core.quotePath=false", "ls-files", "--cached", "--others", "-z"], cwd=cwd or wt_dir, timeout=timeout)
        if proc is None or proc.returncode != 0:
            return subprocess.CompletedProcess(
                args=list(cmd), returncode=proc.returncode if proc is not None else 1,
                stdout="", stderr=(proc.stderr or "") if proc is not None else "git ls-files failed",
            )
        lines: List[str] = []
        seen: set[str] = set()
        for raw_ln in [*(proc.stdout or "").split("\x00"), *extra_norm]:
            ln = raw_ln.strip().replace("\\", "/")
            if ln and ln not in seen:
                seen.add(ln)
                lines.append(ln)
        sep = "\x00" if "-z" in cmd else "\n"
        return subprocess.CompletedProcess(args=list(cmd), returncode=0, stdout=sep.join(lines) + (sep if lines else ""), stderr="")

    cr = check_cloud_cleanroom(wt_dir, policy=policy, git_runner=_worktree_ls_files)
    cr_dict = cr.to_dict()
    if cr.allowed:
        gate_row: Dict[str, Any] = {
            "gate": "cleanroom", "passed": True, "returncode": 0,
            "note": f"ok ({cr.checked_files_count} files checked, 0 violations)", "summary": cr_dict,
        }
    else:
        preview = ", ".join(f"{v.code}:{v.path}" for v in cr.violations[:4])
        if len(cr.violations) > 4:
            preview += f" (+{len(cr.violations) - 4} more)"
        gate_row = {
            "gate": "cleanroom", "passed": False, "returncode": 1,
            "error": f"Cleanroom blocked ({len(cr.violations)} violation(s)): {preview}", "summary": cr_dict,
        }
    return gate_row, cr_dict


def _resolve_harvest_source(
    target: str,
    *,
    db: Optional[FleetJobsDB],
    remote: str,
    tarball: Optional[Union[str, Path]],
) -> Dict[str, Any]:
    """Resolve `<pr-or-job-id>` into PR number, remote branch, or local diff/tarball source."""
    raw = (target or "").strip()
    job_row: Optional[Dict[str, Any]] = db.get_job(raw) if db is not None else None
    effective_ref = str(job_row["branch_or_pr"]).strip() if (job_row is not None and job_row.get("branch_or_pr")) else raw

    if tarball is not None and str(tarball).strip():
        tb_path = Path(str(tarball).strip()).expanduser().resolve()
        kind = "patch" if tb_path.suffix.lower() in {".patch", ".diff"} else "tarball"
        return {"kind": kind, "artifact_path": tb_path, "display_ref": tb_path.name, "job": job_row, "remote": remote}

    cand_path = Path(effective_ref).expanduser()
    if cand_path.is_file():
        kind = "patch" if cand_path.suffix.lower() in {".patch", ".diff"} else "tarball"
        return {"kind": kind, "artifact_path": cand_path.resolve(), "display_ref": cand_path.name, "job": job_row, "remote": remote}

    m_num = _PR_NUM_RE.match(effective_ref) or _PR_URL_RE.search(effective_ref)
    if m_num:
        pr_num = m_num.group(1)
        return {
            "kind": "pr", "pr_number": pr_num, "fetch_refspec": f"pull/{pr_num}/head:refs/heads/harvest/pr-{pr_num}",
            "checkout_ref": f"refs/heads/harvest/pr-{pr_num}", "display_ref": f"PR #{pr_num}", "job": job_row, "remote": remote,
        }

    if effective_ref.startswith("refs/"):
        return {"kind": "local_ref", "local_ref": effective_ref, "checkout_ref": effective_ref, "display_ref": effective_ref, "job": job_row, "remote": remote}

    clean_branch = effective_ref.removeprefix(f"{remote}/")
    return {
        "kind": "branch", "branch": clean_branch, "fetch_refspec": f"refs/heads/{clean_branch}:refs/remotes/{remote}/{clean_branch}",
        "checkout_ref": f"refs/remotes/{remote}/{clean_branch}", "display_ref": f"{remote}/{clean_branch}", "job": job_row, "remote": remote,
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
    q_remote = shlex.quote(remote)
    q_base = shlex.quote(base_branch)
    kind = source.get("kind")
    if kind == "pr":
        pr_num = str(source["pr_number"])
        q_spec = shlex.quote(f"pull/{pr_num}/head:refs/heads/harvest/pr-{pr_num}")
        q_ref = shlex.quote(f"refs/heads/harvest/pr-{pr_num}")
        q_msg = shlex.quote(f"merge: harvest PR #{pr_num} (Gate 2 certified)")
        return [
            f"git fetch {q_remote} {q_spec}",
            f"git checkout {q_base}",
            f"git merge --no-ff -S {q_ref} -m {q_msg}",
        ]
    if kind == "local_ref":
        q_ref = shlex.quote(str(source["local_ref"]))
        q_msg = shlex.quote(f"merge: land {target_label} (Gate 2 certified)")
        return [
            f"git checkout {q_base}",
            f"git merge --no-ff -S {q_ref} -m {q_msg}",
        ]
    if kind == "branch":
        br = str(source["branch"])
        q_msg = shlex.quote(f"merge: harvest {br} (Gate 2 certified)")
        return [
            f"git fetch {q_remote} {shlex.quote(br)}",
            f"git checkout {q_base}",
            f"git merge --no-ff -S {shlex.quote(f'{remote}/{br}')} -m {q_msg}",
        ]
    art = str(source.get("artifact_path") or target_label)
    q_hbr = shlex.quote(f"harvest/{sanitize_conv_id(target_label)}")
    q_art = shlex.quote(art)
    q_msg = shlex.quote(f"feat: harvest {target_label} (Gate 2 certified)")
    if kind == "patch":
        return [
            f"git checkout -b {q_hbr} {q_base}",
            f"git apply --index -- {q_art}",
            f"git commit -S -m {q_msg}",
            f"git checkout {q_base} && git merge --no-ff -S {q_hbr}",
        ]
    return [
        f"git checkout -b {q_hbr} {q_base}",
        f"# Apply verified artifact from {shlex.quote(art.replace(chr(13), ' ').replace(chr(10), ' '))}, review diff, and sign commit locally:",
        f"git commit -S -m {q_msg}",
        f"git checkout {q_base} && git merge --no-ff -S {q_hbr}",
    ]


def _format_gate_detail(g: Dict[str, Any]) -> str:
    raw = g.get("error") or g.get("note") or g.get("stderr")
    if not raw and isinstance(g.get("summary"), dict):
        s = g["summary"]
        parts: List[str] = []
        if s.get("verdict"):
            parts.append(f"verdict={s['verdict']}")
        if s.get("status"):
            parts.append(f"status={s['status']}")
        if "score" in s:
            parts.append(f"score={s['score']}")
        if parts:
            raw = " ".join(parts)
    if not raw:
        raw = "ok" if g.get("passed") else "failed"
    return str(raw).replace("\r", " ").replace("\n", " ").replace("|", "/")[:100]


def render_harvest_operator_ledger(report: Dict[str, Any]) -> str:
    """Render standardized Anchor Operator Ledger markdown artifact for Desktop/Mobile review."""
    verdict = "PASS" if report.get("gate2_passed") else "FAIL"
    harvest_label = "LAN Fleet Harvest" if report.get("source_kind") == "local_ref" else "Cloud Harvest"
    lines = [
        f"# Anchor Operator Ledger — {harvest_label} `{report['target']}`",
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
        lines.append(f"| `{g['gate']}` | `{st}` | `{rc}` | {_format_gate_detail(g)} |")

    diff_stat = (report.get("diff_stat") or "").strip()
    if diff_stat:
        lines.extend(["", "## Diff Summary", "", "```text", diff_stat[:1500], "```"])

    lines.extend(["", "## Local GPG-Signed Merge Instructions (Operator Approval)", ""])
    if not report.get("gate2_passed"):
        lines.extend(["> **HOLD**: Gate 2 verdict is `FAIL`. Resolve all failing gates before executing any local GPG-signed merge.", ""])
    lines.append("```bash")
    lines.extend(report.get("gpg_merge_instructions", []))
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def _resolve_checkout_ref(
    source: Dict[str, Any],
    ws: Path,
    remote: str,
    target: str,
) -> Tuple[Optional[str], Optional[str]]:
    """Fetch/verify git checkout ref for local_ref, PR, or branch harvest sources."""
    if source["kind"] == "local_ref":
        verify_local = run_git(["rev-parse", "--verify", "--quiet", f"{source['checkout_ref']}^{{commit}}"], cwd=ws)
        if verify_local is None or verify_local.returncode != 0:
            return None, f"Local fetched ref not found: {source['checkout_ref']}"
        return str(source["checkout_ref"]), None
    if source["kind"] not in {"pr", "branch"}:
        return "HEAD", None

    fetch_proc = run_git(["fetch", remote, source["fetch_refspec"]], cwd=ws, timeout=30.0)
    verify_ref = run_git(["rev-parse", "--verify", "--quiet", f"{source['checkout_ref']}^{{commit}}"], cwd=ws)
    if verify_ref is not None and verify_ref.returncode == 0:
        return str(source["checkout_ref"]), None
    local_candidate = str(source.get("branch") or target).strip()
    local_verify = run_git(["rev-parse", "--verify", "--quiet", f"{local_candidate}^{{commit}}"], cwd=ws)
    if local_verify is not None and local_verify.returncode == 0:
        return local_candidate, None
    err_msg = (fetch_proc.stderr or fetch_proc.stdout) if fetch_proc is not None else "git fetch failed"
    return None, f"Failed to fetch {source['display_ref']} from '{remote}': {(err_msg or '').strip()}"


def _run_gate2_checks(
    wt_dir: Path,
    source_kind: str,
    eff_policy: AgyisPolicy,
    eff_gate_runner: GateRunner,
    *,
    run_certify: bool,
    extra_cleanroom_paths: Sequence[str] = (),
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Execute Gate 2 checks (cleanroom for cloud harvests, AFF, anti-synthetic, optional certify)."""
    gates: List[Dict[str, Any]] = []
    cleanroom_report: Optional[Dict[str, Any]] = None
    if source_kind in _CLOUD_HARVEST_KINDS:
        cleanroom_gate, cleanroom_report = _run_cleanroom_gate(wt_dir, eff_policy, extra_paths=extra_cleanroom_paths)
        gates.append(cleanroom_gate)
        if not cleanroom_gate["passed"]:
            return gates, cleanroom_report

    gates.append(_run_gate_command(
        "audit_aff", [sys.executable, "-m", "harness.cli", "audit", "aff", "--strict-no-baseline", "--tests", "--json"],
        wt_dir, eff_gate_runner,
    ))
    gates.append(_run_gate_command(
        "verify_anti_synthetic", [sys.executable, "-m", "harness.cli", "verify", "--anti-synthetic", "--json"],
        wt_dir, eff_gate_runner,
    ))
    cert_cmd = [sys.executable, "-m", "harness.cli", "audit", "certify", "--json"]
    if run_certify:
        gates.append(_run_gate_command("audit_certify", cert_cmd, wt_dir, eff_gate_runner))
    else:
        gates.append({
            "gate": "audit_certify", "passed": True, "status": "hook_ready", "returncode": 0,
            "command": cert_cmd,
            "note": "Pass --run-certify to execute out-of-band victory certification inside the harvest worktree.",
        })
    return gates, cleanroom_report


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
    job_id = str(source["job"]["job_id"]) if source.get("job") is not None else None

    eff_base = (base_branch or "").strip() or run_git_stdout(["rev-parse", "--abbrev-ref", "HEAD"], cwd=ws) or "main"
    safe_slug = sanitize_conv_id(target, default="harvest")
    wt_parent = Path(worktree_base).resolve() if worktree_base is not None else (get_state_dir() / "harvest_worktrees")
    wt_parent.mkdir(parents=True, exist_ok=True)
    ts_slug = utc_now_iso(strip_microseconds=True).replace(":", "").replace("-", "")
    wt_dir = wt_parent / f"harvest_{safe_slug}_{ts_slug}_{uuid.uuid4().hex[:6]}"

    checkout_ref, ref_err = _resolve_checkout_ref(source, ws, remote, target)
    if checkout_ref is None:
        if job_id is not None:
            eff_db.record_harvest_verdict(job_id, gate2_verdict="FAIL", error=ref_err)
        return {"ok": False, "target": target, "error": ref_err or "Failed to resolve harvest ref"}

    wt_add = run_git(["worktree", "add", "--detach", str(wt_dir), checkout_ref], cwd=ws, timeout=30.0)
    if wt_add is None or wt_add.returncode != 0:
        _cleanup_harvest_worktree(ws, wt_dir)
        err_msg = (wt_add.stderr or wt_add.stdout) if wt_add is not None else "git worktree add failed"
        err_out = f"Failed to create isolated worktree: {(err_msg or '').strip()}"
        if job_id is not None:
            eff_db.record_harvest_verdict(job_id, gate2_verdict="FAIL", error=err_out)
        return {"ok": False, "target": target, "error": err_out}

    extracted_files: List[str] = []
    tarball_dirs: List[str] = []
    gates: List[Dict[str, Any]] = []
    cleanroom_report: Optional[Dict[str, Any]] = None
    diff_stat = ""
    try:
        if source["kind"] == "tarball":
            try:
                extracted_files = _extract_safe_tarball(source["artifact_path"], wt_dir, extracted_dirs=tarball_dirs)
            except (ValueError, FileNotFoundError) as exc:
                if job_id is not None:
                    eff_db.record_harvest_verdict(job_id, gate2_verdict="FAIL", error=str(exc))
                raise
            diff_stat = run_git_stdout(["status", "--short"], cwd=wt_dir) or ""
        elif source["kind"] == "patch":
            applied, patch_err = _apply_safe_patch(source["artifact_path"], wt_dir)
            if not applied:
                if job_id is not None:
                    eff_db.record_harvest_verdict(job_id, gate2_verdict="FAIL", error=patch_err)
                return {"ok": False, "target": target, "error": patch_err}
            diff_stat = run_git_stdout(["diff", "--cached", "--stat"], cwd=wt_dir) or ""
        else:
            diff_stat = run_git_stdout(["diff", "--stat", f"{eff_base}...HEAD"], cwd=wt_dir) or ""

        gates, cleanroom_report = _run_gate2_checks(
            wt_dir, str(source["kind"]), eff_policy, eff_gate_runner,
            run_certify=run_certify, extra_cleanroom_paths=[*extracted_files, *tarball_dirs],
        )
    finally:
        if not keep_worktree:
            _cleanup_harvest_worktree(ws, wt_dir)

    gate2_passed = all(bool(g.get("passed")) for g in gates)
    gate2_verdict = "PASS" if gate2_passed else "FAIL"
    report: Dict[str, Any] = {
        "ok": gate2_passed, "target": target, "generated_at": utc_now_iso(strip_microseconds=True),
        "source_kind": source["kind"], "source_display": source["display_ref"], "base_branch": eff_base,
        "worktree_path": str(wt_dir), "worktree_kept": keep_worktree, "main_worktree_untouched": True,
        "auto_merged": False, "require_local_gate2_merge": bool(eff_policy.cloud.require_local_gate2_merge),
        "extracted_files": extracted_files, "diff_stat": diff_stat, "gates": gates,
        "gate2_passed": gate2_passed, "gate2_verdict": gate2_verdict,
        "gpg_merge_instructions": build_gpg_merge_instructions(source, eff_base, target),
    }
    if cleanroom_report is not None:
        report["cleanroom"] = cleanroom_report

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
    if not gate2_passed:
        failed_names = ", ".join(str(g.get("gate") or "unknown") for g in gates if not g.get("passed"))
        report["error"] = f"Gate 2 verification failed ({failed_names}); see ledger: {ledger_path}"

    if job_id is not None:
        eff_db.record_harvest_verdict(
            job_id, gate2_verdict=gate2_verdict, ledger_path=ledger_path,
            harvested_at=report["generated_at"], error=report.get("error"),
        )
    return report


def _resolve_worker_node(
    member: Dict[str, Any], ws: Path, *,
    node: Optional[FleetNode], manifest: Optional[FleetManifest], manifest_path: Optional[Union[str, Path]],
) -> FleetNode:
    if node is not None:
        return node
    alias = str(member.get("node_alias") or "").strip()
    if manifest is not None and alias:
        found = manifest.get_node(alias)
        if found is not None:
            return found
    if manifest is None:
        try:
            loaded = load_manifest(manifest_path, missing_ok=True)
            if alias and (found := loaded.get_node(alias)) is not None:
                return found
        except (FileNotFoundError, ValueError):
            pass
    is_local = bool(member.get("local", False)) or alias in {"", "local", "localhost"}
    return FleetNode(alias=alias or "local", ssh_host="localhost" if is_local else alias, role="anchor" if is_local else "worker", repo_roots=(str(ws),), is_local=is_local)


def land_fleet_worker(
    board_db: FleetBoardDB, fleet_id: str, worker_name: str, repo_root: Optional[Union[str, Path]] = None, *,
    run_certify: bool = False, node: Optional[FleetNode] = None, manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None, remote_repo: Optional[str] = None,
    tarball: Optional[Union[str, Path]] = None, pr_or_artifact: Optional[str] = None, remote: str = "origin",
    base_branch: Optional[str] = None, keep_worktree: bool = False, skip_fetch: bool = False,
    ledger_out: Optional[Union[str, Path]] = None, worktree_base: Optional[Union[str, Path]] = None,
    policy: Optional[AgyisPolicy] = None, jobs_db: Optional[FleetJobsDB] = None,
    gate_runner: Optional[GateRunner] = None, local_runner: Optional[LocalShellRunner] = None,
) -> Dict[str, Any]:
    """Fetch a LAN fleet worker branch (or Ring 4 artifact), verify via Gate 2, and update FLEET_LEDGER.md."""
    fleet = board_db.get_fleet(fleet_id)
    if fleet is None:
        return {"ok": False, "fleet_id": fleet_id, "worker_name": worker_name, "error": f"Unknown fleet_id: {fleet_id!r}"}
    member = board_db.get_member(fleet_id, worker_name)
    if member is None:
        return {"ok": False, "fleet_id": fleet_id, "worker_name": worker_name, "error": f"Unknown fleet worker {worker_name!r} in fleet {fleet_id!r}"}
    ws = find_git_root(repo_root or fleet.get("repo_root") or Path.cwd())
    if ws is None:
        return {"ok": False, "fleet_id": fleet_id, "worker_name": worker_name, "error": "Landing requires a local git repository workspace."}

    transport = str(member.get("transport") or "").strip().lower()
    is_cloud_source = bool(tarball) or bool(pr_or_artifact) or transport.startswith(("cloud", "ring4"))
    fetched_ref = ""
    if is_cloud_source:
        harvest_target = str(pr_or_artifact or member.get("branch_name") or worker_name).strip()
        branch_name = str(member.get("branch_name") or harvest_target)
    else:
        eff_node = _resolve_worker_node(member, ws, node=node, manifest=manifest, manifest_path=manifest_path)
        eff_remote_repo = remote_repo
        if not eff_remote_repo and member.get("workspace_path"):
            wp = Path(str(member["workspace_path"]))
            if wp.parent.name == ".worktrees":
                eff_remote_repo = str(wp.parent.parent)
        if skip_fetch:
            f_slug, w_slug = _safe_fleet_slug(fleet_id, "fleet"), _safe_fleet_slug(worker_name, "worker")
            fetched_ref = f"refs/remotes/fleet/{f_slug}/{w_slug}"
            branch_name = str(member.get("branch_name") or f"fleet/{f_slug}/{w_slug}")
        else:
            fetch_res = fetch_remote_worker_branch(
                eff_node, ws, fleet_id, worker_name, local_runner=local_runner,
                remote_repo=eff_remote_repo, manifest=manifest, manifest_path=manifest_path,
            )
            if not fetch_res.get("ok"):
                h_rec = board_db.record_harvest(
                    fleet_id, worker_name, branch_name=str(member.get("branch_name") or fetch_res.get("remote_branch") or ""),
                    status="failed", gate2_verdict="FAIL",
                )
                fleet_ledger = board_db.write_fleet_ledger(fleet_id, ws)
                return {
                    "ok": False, "fleet_id": fleet_id, "worker_name": worker_name, "stage": "fetch",
                    "error": str(fetch_res.get("error") or "Failed to fetch worker branch"),
                    "harvest_record": h_rec, "fleet_ledger_path": str(fleet_ledger),
                }
            fetched_ref = str(fetch_res["local_ref"])
            branch_name = str(member.get("branch_name") or fetch_res["remote_branch"])
        harvest_target = fetched_ref

    report = harvest_cloud_artifact(
        harvest_target, workspace_root=ws, remote=remote, tarball=tarball, base_branch=base_branch,
        keep_worktree=keep_worktree, run_certify=run_certify, ledger_out=ledger_out,
        worktree_base=worktree_base, policy=policy, db=jobs_db, gate_runner=gate_runner,
    )
    gate2_passed = bool(report.get("gate2_passed", False)) and bool(report.get("ok", False))
    harvest_rec = board_db.record_harvest(
        fleet_id, worker_name, branch_name=branch_name, status="landed" if gate2_passed else "failed",
        gate2_verdict="PASS" if gate2_passed else "FAIL", ledger_path=str(report.get("ledger_path") or ""),
    )
    fleet_ledger_path = board_db.write_fleet_ledger(fleet_id, ws)
    report.update({
        "fleet_id": fleet_id, "worker_name": worker_name, "branch_name": branch_name,
        "fetched_ref": fetched_ref, "harvest_record": harvest_rec, "fleet_ledger_path": str(fleet_ledger_path),
    })
    return report


__all__ = [
    "GateRunner",
    "MAX_PATCH_BYTES",
    "MAX_TARBALL_BYTES",
    "MAX_TARBALL_MEMBERS",
    "build_gpg_merge_instructions",
    "harvest_cloud_artifact",
    "land_fleet_worker",
    "render_harvest_operator_ledger",
]
