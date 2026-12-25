# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Ring 4 Dual-Surface Cloud Remote Agents & Hard Cloud Cleanroom Quarantine Gate (D10-D11).

- Surface 4A: Native App/Mobile/Web Remote Agents (`agy agentview --remote-agent` visibility)
- Surface 4B: Programmatic Managed Agent (`gemini-api agent run --agent <agent> --background`)
  with hard `max_total_tokens` fence, 7-day warm `environment_id` reuse, egress allowlist/airgap,
  and persistent WAL `jobs.db` tracking.
- Hard Cleanroom Gate (`check_cloud_cleanroom`): hard-blocks Ring 4 if tracked `.dirtyroom/`,
  `data/telemetry.db`, `.env*`, private keys, or active `PSL-RE-001` workspace tags are present.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Callable, Dict, List, Optional, Sequence, Union

from harness.fleet.jobs_db import FleetJobsDB
from harness.policy.loader import load_policy_safe
from harness.policy.models import AgyisPolicy
from harness.utils.git import run_git

CliRunner = Callable[[Sequence[str], Optional[Path], float], subprocess.CompletedProcess[str]]

_SAFE_ENV_TEMPLATES = frozenset({
    ".env.example",
    ".env.sample",
    ".env.template",
    ".env.dist",
    ".env.defaults",
})
_PRIVATE_KEY_NAMES = frozenset({"id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"})
_PRIVATE_KEY_EXTS = frozenset({".pem", ".key", ".p12", ".pfx"})
_TELEMETRY_DB_NAMES = frozenset({"telemetry.db", "telemetry.db-wal", "telemetry.db-shm"})
_RE_ROLES = frozenset({"re", "cleanroom", "reverse_engineering"})
_HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
_ACTIVE_RE_TAG_RE = re.compile(
    r"(?:\[PSL-RE-001\]|workspace_tag\s*:\s*PSL-RE-001|tags\s*:\s*\[[^\]]*PSL-RE-001[^\]]*\]|quarantine\s*:\s*PSL-RE-001)",
    re.IGNORECASE,
)
_STANDALONE_RE_COMMENT_RE = re.compile(r"<!--\s*PSL-RE-001\s*-->", re.IGNORECASE)
_WALK_SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__", ".next", ".turbo"})


@dataclass(frozen=True)
class CleanroomViolation:
    """Actionable violation returned by `check_cloud_cleanroom`."""

    code: str
    path: str
    severity: str
    message: str
    remediation: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CleanroomCheckResult:
    """Structured result of the Ring 4 Hard Cloud Cleanroom Quarantine Gate."""

    allowed: bool
    blocked: bool
    repo_root: str
    checked_files_count: int
    hard_block_enabled: bool
    violations: List[CleanroomViolation] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "allowed": self.allowed,
            "blocked": self.blocked,
            "repo_root": self.repo_root,
            "checked_files_count": self.checked_files_count,
            "hard_block_enabled": self.hard_block_enabled,
            "violations": [v.to_dict() for v in self.violations],
        }


def _default_cli_runner(
    cmd: Sequence[str],
    cwd: Optional[Path],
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


def _list_repo_files(
    repo_root: Path,
    git_runner: Optional[CliRunner] = None,
) -> List[str]:
    """Return tracked file paths via `git ls-files`, falling back to bounded directory scan."""
    if (repo_root / ".git").exists():
        if git_runner is not None:
            proc = git_runner(["git", "ls-files"], repo_root, 10.0)
        else:
            proc = run_git(["ls-files"], cwd=repo_root, timeout=10.0)
        if proc is not None and proc.returncode == 0:
            return [line.strip().replace("\\", "/") for line in (proc.stdout or "").splitlines() if line.strip()]

    files: List[str] = []
    for root, dirs, filenames in os.walk(repo_root):
        dirs[:] = [d for d in dirs if d not in _WALK_SKIP_DIRS]
        root_p = Path(root)
        for fname in filenames:
            try:
                rel = (root_p / fname).relative_to(repo_root).as_posix()
            except ValueError:
                continue
            files.append(rel)
            if len(files) >= 20000:
                return files
    return files


def _classify_tracked_path(rel_path: str) -> Optional[CleanroomViolation]:
    norm = rel_path.strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.lstrip("/")
    low = norm.lower()
    parts = low.split("/")
    base = parts[-1] if parts else ""

    if ".dirtyroom" in parts:
        return CleanroomViolation(
            code="TRACKED_DIRTYROOM",
            path=norm,
            severity="CRITICAL",
            message=f"Tracked `.dirtyroom/` artifact detected: {norm}",
            remediation="Remove `.dirtyroom/` from git tracking (`git rm --cached -r .dirtyroom`) and keep it strictly gitignored.",
        )

    if low.startswith("data/telemetry.db") or base in _TELEMETRY_DB_NAMES:
        return CleanroomViolation(
            code="TRACKED_TELEMETRY_DB",
            path=norm,
            severity="CRITICAL",
            message=f"Tracked telemetry database detected: {norm}",
            remediation="Untrack `data/telemetry.db*` (`git rm --cached data/telemetry.db`) before using cloud sandboxes.",
        )

    if (base == ".env" or base.startswith(".env.")) and base not in _SAFE_ENV_TEMPLATES:
        return CleanroomViolation(
            code="TRACKED_ENV_SECRET",
            path=norm,
            severity="CRITICAL",
            message=f"Tracked environment secrets file detected: {norm}",
            remediation="Untrack `.env*` secrets and configure Antigravity Cloud Network Secrets instead.",
        )

    suffix = Path(base).suffix
    if base in _PRIVATE_KEY_NAMES or suffix in _PRIVATE_KEY_EXTS:
        return CleanroomViolation(
            code="TRACKED_PRIVATE_KEY",
            path=norm,
            severity="CRITICAL",
            message=f"Tracked private key material detected: {norm}",
            remediation="Remove private keys from repository history/tracking; cloud sandboxes must never hold keys.",
        )

    return None


def _check_re_metadata(repo_root: Path) -> List[CleanroomViolation]:
    violations: List[CleanroomViolation] = []

    for rel_cfg in (".agyis/config.json", ".psl/config.json"):
        cfg_path = repo_root / rel_cfg
        if not cfg_path.is_file():
            continue
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        role = str(data.get("role") or "").strip().lower()
        tags_raw = data.get("tags") or data.get("workspace_tags") or data.get("invariants") or []
        tags = {str(t).strip().upper() for t in tags_raw} if isinstance(tags_raw, list) else set()
        if (
            role in _RE_ROLES
            or bool(data.get("rea"))
            or bool(data.get("cleanroom_quarantine"))
            or "PSL-RE-001" in tags
        ):
            violations.append(
                CleanroomViolation(
                    code="PSL_RE_001_WORKSPACE",
                    path=rel_cfg,
                    severity="CRITICAL",
                    message=f"Active PSL-RE-001 / RE workspace configuration detected in {rel_cfg}.",
                    remediation="Reverse-engineering / cleanroom quarantined workspaces are hard-blocked from Ring 4 cloud sandboxes.",
                )
            )

    rule_candidates: List[Path] = []
    agents_md = repo_root / "AGENTS.md"
    if agents_md.is_file():
        rule_candidates.append(agents_md)
    rules_dir = repo_root / ".agents" / "rules"
    if rules_dir.is_dir():
        rule_candidates.extend(sorted(rules_dir.glob("*.md"))[:50])

    for md_path in rule_candidates:
        rel_md = md_path.relative_to(repo_root).as_posix()
        if md_path.name.lower() in {"psl-re-001.md", "re-quarantine.md"}:
            violations.append(
                CleanroomViolation(
                    code="PSL_RE_001_RULE_FILE",
                    path=rel_md,
                    severity="CRITICAL",
                    message=f"Active PSL-RE-001 quarantine rule file present: {rel_md}",
                    remediation="Do not dispatch PSL-RE-001 repositories to Ring 4 cloud agents.",
                )
            )
            continue
        try:
            text = md_path.read_text(encoding="utf-8", errors="replace")[:32768]
        except OSError:
            continue
        stripped = _HTML_COMMENT_RE.sub("", text)
        if _ACTIVE_RE_TAG_RE.search(stripped) or _STANDALONE_RE_COMMENT_RE.search(text):
            violations.append(
                CleanroomViolation(
                    code="PSL_RE_001_TAG",
                    path=rel_md,
                    severity="CRITICAL",
                    message=f"Active PSL-RE-001 workspace tag detected in {rel_md}.",
                    remediation="Keep PSL-RE-001 cleanroom workspaces strictly local (Ring 1-3 only).",
                )
            )

    return violations


def check_cloud_cleanroom(
    repo_root: Union[str, Path],
    policy: Optional[AgyisPolicy] = None,
    *,
    git_runner: Optional[CliRunner] = None,
) -> CleanroomCheckResult:
    """Enforce the Hard Cloud Cleanroom Quarantine Gate (D11) before any Ring 4 action."""
    root = Path(repo_root).resolve()
    eff_policy = policy if policy is not None else load_policy_safe(workspace_root=root)
    hard_block = bool(eff_policy.cloud.hard_block_dirtyroom)

    tracked = _list_repo_files(root, git_runner=git_runner)
    violations: List[CleanroomViolation] = []
    for rel_path in tracked:
        v = _classify_tracked_path(rel_path)
        if v is not None:
            violations.append(v)

    violations.extend(_check_re_metadata(root))

    # Secrets and private keys are always blocked; dirtyroom/RE tags honor hard_block_dirtyroom (default True)
    has_secret_violation = any(
        v.code in {"TRACKED_ENV_SECRET", "TRACKED_PRIVATE_KEY"} for v in violations
    )
    blocked = bool(violations) and (hard_block or has_secret_violation)
    return CleanroomCheckResult(
        allowed=not blocked,
        blocked=blocked,
        repo_root=str(root),
        checked_files_count=len(tracked),
        hard_block_enabled=hard_block,
        violations=violations,
    )


def dispatch_cloud_4b(
    prompt: str,
    *,
    repo_root: Union[str, Path],
    policy: Optional[AgyisPolicy] = None,
    db: Optional[FleetJobsDB] = None,
    agent: Optional[str] = None,
    model: Optional[str] = None,
    max_total_tokens: Optional[int] = None,
    environment_id: Optional[str] = None,
    network_allowlist: Optional[Sequence[str]] = None,
    airgap: bool = False,
    parent_group_id: Optional[str] = None,
    dry_run: bool = False,
    cli_runner: Optional[CliRunner] = None,
    git_runner: Optional[CliRunner] = None,
    gemini_bin: Optional[str] = None,
    timeout: float = 30.0,
) -> Dict[str, Any]:
    """Dispatch a programmatic Surface 4B cloud run via `gemini-api agent run --background`."""
    root = Path(repo_root).resolve()
    eff_policy = policy if policy is not None else load_policy_safe(workspace_root=root)

    cleanroom = check_cloud_cleanroom(root, policy=eff_policy, git_runner=git_runner)
    if not cleanroom.allowed:
        return {
            "ok": False,
            "status": "blocked",
            "ring": "ring4b",
            "blocked": True,
            "reason": "Hard Cloud Cleanroom Quarantine Gate blocked Ring 4 dispatch.",
            "cleanroom": cleanroom.to_dict(),
        }

    eff_agent = (agent or "").strip() or eff_policy.cloud.programmatic_agent
    eff_budget = int(max_total_tokens) if max_total_tokens is not None else int(eff_policy.cloud.default_max_total_tokens)
    if eff_budget < 1000:
        return {
            "ok": False,
            "status": "invalid",
            "ring": "ring4b",
            "error": f"max_total_tokens must be >= 1000, got {eff_budget}",
        }

    eff_bin = gemini_bin or shutil.which("gemini-api") or "gemini-api"
    cmd: List[str] = [
        eff_bin,
        "agent",
        "run",
        "--agent",
        eff_agent,
        "--background",
        "--output-format",
        "json",
        "--max-total-tokens",
        str(eff_budget),
    ]
    if environment_id and environment_id.strip():
        cmd.extend(["--environment-id", environment_id.strip()])
    if airgap:
        cmd.extend(["--network", "disabled"])
    elif network_allowlist:
        cleaned_hosts = [h.strip() for h in network_allowlist if h and h.strip()]
        if cleaned_hosts:
            cmd.extend(["--network-allowlist", ",".join(cleaned_hosts)])
    if model and model.strip():
        cmd.extend(["--model", model.strip()])
    cmd.extend(["--prompt", prompt])

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "ring": "ring4b",
            "agent": eff_agent,
            "token_budget": eff_budget,
            "environment_id": environment_id,
            "airgap": airgap,
            "command": cmd,
            "cleanroom": cleanroom.to_dict(),
        }

    exec_fn = cli_runner or _default_cli_runner
    try:
        proc = exec_fn(cmd, root, timeout)
    except (FileNotFoundError, OSError, subprocess.SubprocessError) as exc:
        return {
            "ok": False,
            "status": "failed",
            "ring": "ring4b",
            "error": f"Failed to invoke gemini-api ({exc}). Ensure gemini-api CLI is installed and authenticated.",
            "command": cmd,
        }

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:400]
        return {
            "ok": False,
            "status": "failed",
            "ring": "ring4b",
            "returncode": proc.returncode,
            "error": f"gemini-api agent run failed: {detail}",
        }

    raw_out = (proc.stdout or "").strip()
    parsed: Dict[str, Any] = {}
    if raw_out:
        try:
            loaded = json.loads(raw_out)
            if isinstance(loaded, dict):
                parsed = loaded
        except json.JSONDecodeError:
            parsed = {"raw_output": raw_out[:500]}

    remote_id = str(parsed.get("interaction_id") or parsed.get("job_id") or parsed.get("id") or "").strip()
    resolved_env_id = str(parsed.get("environment_id") or environment_id or "").strip() or None
    branch_or_pr = str(parsed.get("branch_or_pr") or parsed.get("pr_url") or parsed.get("branch") or "").strip() or None
    tokens_used = int(parsed.get("tokens_used") or 0)
    raw_status = str(parsed.get("status") or "running").strip().lower()
    job_status = raw_status if raw_status in {"queued", "running", "completed", "failed", "cancelled"} else "running"

    eff_db = db if db is not None else FleetJobsDB()
    job = eff_db.create_job(
        ring="ring4b",
        target=f"cloud:gemini-api:{eff_agent}",
        mode="cloud_4b",
        status=job_status,
        prompt_summary=prompt[:400],
        parent_group_id=parent_group_id,
        branch_or_pr=branch_or_pr,
        environment_id=resolved_env_id,
        token_budget=eff_budget,
        tokens_used=tokens_used,
        result={"remote_job_id": remote_id or None, "response": parsed},
    )
    return {
        "ok": True,
        "ring": "ring4b",
        "job": job,
        "remote_job_id": remote_id or None,
        "environment_id": resolved_env_id,
        "token_budget": eff_budget,
        "cleanroom": cleanroom.to_dict(),
    }


def poll_cloud_4b_job(
    job_id: str,
    *,
    db: Optional[FleetJobsDB] = None,
    cli_runner: Optional[CliRunner] = None,
    gemini_bin: Optional[str] = None,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """Poll `gemini-api agent status` for a Surface 4B job and update `jobs.db`."""
    eff_db = db if db is not None else FleetJobsDB()
    job = eff_db.get_job(job_id)
    if job is None:
        return {"ok": False, "error": f"Unknown job_id: {job_id!r}"}

    res_obj = job.get("result") if isinstance(job.get("result"), dict) else {}
    remote_id = str(res_obj.get("remote_job_id") or job_id).strip()
    eff_bin = gemini_bin or shutil.which("gemini-api") or "gemini-api"
    cmd = [eff_bin, "agent", "status", remote_id, "--output-format", "json"]
    exec_fn = cli_runner or _default_cli_runner
    try:
        proc = exec_fn(cmd, None, timeout)
    except (FileNotFoundError, OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "job": job, "error": f"gemini-api status unavailable: {exc}"}

    if proc.returncode != 0:
        return {
            "ok": False,
            "job": job,
            "error": (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:300],
        }

    try:
        parsed = json.loads((proc.stdout or "").strip() or "{}")
    except json.JSONDecodeError as exc:
        return {"ok": False, "job": job, "error": f"Invalid JSON from gemini-api status: {exc}"}

    raw_status = str(parsed.get("status") or job.get("status") or "running").strip().lower()
    norm_status = raw_status if raw_status in {"queued", "running", "completed", "failed", "cancelled"} else "running"
    merged_result = dict(res_obj)
    merged_result["latest_status"] = parsed
    updated = eff_db.update_job(
        job_id,
        status=norm_status,
        branch_or_pr=str(parsed.get("branch_or_pr") or parsed.get("pr_url") or parsed.get("branch") or "") or None,
        environment_id=str(parsed.get("environment_id") or "") or None,
        tokens_used=int(parsed.get("tokens_used")) if isinstance(parsed.get("tokens_used"), int) else None,
        result=merged_result,
    )
    return {"ok": True, "job": updated or job, "remote_status": parsed}


def get_cloud_status(
    *,
    db: Optional[FleetJobsDB] = None,
    agy_runner: Optional[CliRunner] = None,
    agy_bin: Optional[str] = None,
    repo_root: Optional[Union[str, Path]] = None,
    policy: Optional[AgyisPolicy] = None,
    timeout: float = 8.0,
) -> Dict[str, Any]:
    """Combine Surface 4B `jobs.db` records with Surface 4A `agy agentview --remote-agent` (fail-open)."""
    eff_db = db if db is not None else FleetJobsDB()
    jobs_4b = eff_db.list_jobs(ring="ring4b", limit=50)
    active_4b = sum(1 for j in jobs_4b if j.get("status") in {"queued", "running"})
    tokens_4b = sum(int(j.get("tokens_used") or 0) for j in jobs_4b)

    surface_4a: Dict[str, Any] = {
        "available": False,
        "sessions": [],
        "warning": None,
    }
    eff_agy = agy_bin or shutil.which("agy") or "agy"
    exec_fn = agy_runner or _default_cli_runner
    try:
        proc = exec_fn([eff_agy, "agentview", "--remote-agent", "--json"], None, timeout)
        if proc.returncode != 0:
            surface_4a["warning"] = (
                f"agy agentview --remote-agent exited {proc.returncode}; failing open."
            )
        else:
            raw = (proc.stdout or "").strip()
            if raw:
                try:
                    loaded = json.loads(raw)
                    if isinstance(loaded, list):
                        surface_4a["sessions"] = loaded
                    elif isinstance(loaded, dict):
                        surface_4a["sessions"] = loaded.get("sessions") or loaded.get("conversations") or [loaded]
                    surface_4a["available"] = True
                except json.JSONDecodeError:
                    surface_4a["available"] = True
                    surface_4a["sessions"] = [
                        {"raw": ln.strip()} for ln in raw.splitlines() if ln.strip()
                    ]
            else:
                surface_4a["available"] = True
    except (FileNotFoundError, OSError, subprocess.SubprocessError) as exc:
        surface_4a["warning"] = f"agy agentview --remote-agent unavailable ({exc}); failing open."

    out: Dict[str, Any] = {
        "ok": True,
        "surface_4a": surface_4a,
        "surface_4b": {
            "total_jobs": len(jobs_4b),
            "active_count": active_4b,
            "total_tokens_used": tokens_4b,
            "jobs": jobs_4b,
        },
    }
    if repo_root is not None:
        out["cleanroom"] = check_cloud_cleanroom(repo_root, policy=policy).to_dict()
    return out


__all__ = [
    "CleanroomCheckResult",
    "CleanroomViolation",
    "CliRunner",
    "check_cloud_cleanroom",
    "dispatch_cloud_4b",
    "get_cloud_status",
    "poll_cloud_4b_job",
]
