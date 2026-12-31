# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Ring 4 Dual-Surface Cloud Remote Agents & Hard Cloud Cleanroom Quarantine Gate (D10-D11).

- Surface 4A: Native App/Mobile/Web Remote Agents — headless read-only discovery via local
  `conversation_summaries.db` (`?mode=ro`) with `agy conversations list` fallback (never
  invoking the interactive `agy agentview` TUI headlessly).
- Surface 4B: Programmatic Managed Agent (`gemini-api agent run [input] --agent <agent> --background`
  with validated JSON `--body` for `AntigravityAgentConfig` `max_total_tokens`/`model` and
  `EnvironmentConfig` `environment_id`/`network` allowlist or airgap) + persistent WAL `jobs.db`.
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
import sqlite3
import subprocess
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from harness.fleet.jobs_db import FleetJobsDB
from harness.policy.loader import load_policy_safe
from harness.policy.models import AgyisPolicy
from harness.utils.git import run_git
from harness.utils.sqlite import open_readonly_sqlite

CliRunner = Callable[[Sequence[str], Optional[Path], float], subprocess.CompletedProcess[str]]

_SAFE_ENV_TEMPLATES = frozenset({".env.example", ".env.sample", ".env.template", ".env.dist", ".env.defaults"})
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
DEFAULT_SURFACE_4A_DIRS: Tuple[str, ...] = ("antigravity", "antigravity-cli", "antigravity-ide")
_LOCAL_APP_DATA_DIRS = frozenset(DEFAULT_SURFACE_4A_DIRS)
_REMOTE_AGENT_SOURCE_TOKENS: Tuple[str, ...] = ("remote_agent", "remote-agent", "cloud_agent", "cloud-agent", "remote_cloud")
_REMOTE_WORKSPACE_SCHEMES: Tuple[str, ...] = ("remote://", "cloud://", "github://", "agy-remote://", "https://github.com/", "http://github.com/")
_REMOTE_AGENT_NAME_PREFIXES: Tuple[str, ...] = ("remote_agent", "remote-agent", "cloud_agent", "cloud-agent", "antigravity-preview-")
_CLOUD_STATUS_MAP: Dict[str, str] = {
    "queued": "queued", "pending": "queued",
    "running": "running", "in_progress": "running", "requires_action": "running", "requires_continuation": "running",
    "completed": "completed", "succeeded": "completed", "done": "completed",
    "failed": "failed", "error": "failed", "cancelled": "cancelled", "canceled": "cancelled",
}
_AGY_CONV_LINE_RE = re.compile(
    r"^(?P<id>[0-9a-fA-F-]{8,64})\s+\S+\s+\S+\s+(?P<modified>\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})\s+(?P<status>\S+)\s+(?P<title>.*)$"
)
_ALLOWLIST_DOMAIN_RE = re.compile(
    r"(?:\*\.)?(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+(?:[A-Za-z]{2,63}|xn--[A-Za-z0-9-]{2,59})"
)
_SAFE_IDENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@-]{0,127}")
_MAX_INT64 = (1 << 63) - 1
_MAX_SURFACE_4A_SESSIONS = 50
_MAX_SUMMARY_SCAN_ROWS = 5000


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


def _default_cli_runner(cmd: Sequence[str], cwd: Optional[Path], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(cmd), cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False)


def _list_repo_files(repo_root: Path, git_runner: Optional[CliRunner] = None) -> List[str]:
    """Return tracked file paths via `git -c core.quotePath=false ls-files -z`, falling back to bounded scan."""
    if (repo_root / ".git").exists():
        git_args = ["-c", "core.quotePath=false", "ls-files", "-z"]
        proc = git_runner(["git", *git_args], repo_root, 10.0) if git_runner is not None else run_git(git_args, cwd=repo_root, timeout=10.0)
        if proc is not None and proc.returncode == 0:
            raw_out = proc.stdout or ""
            if "\0" in raw_out:
                return [entry.replace("\\", "/") for entry in raw_out.split("\0") if entry]
            return [line.strip().replace("\\", "/") for line in raw_out.splitlines() if line.strip()]
    files: List[str] = []
    for root, dirs, filenames in os.walk(repo_root):
        dirs[:] = [d for d in dirs if d not in _WALK_SKIP_DIRS]
        root_p = Path(root)
        for fname in filenames:
            try:
                files.append((root_p / fname).relative_to(repo_root).as_posix())
            except ValueError:
                continue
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
        return CleanroomViolation("TRACKED_DIRTYROOM", norm, "CRITICAL", f"Tracked `.dirtyroom/` artifact detected: {norm}", "Remove `.dirtyroom/` from git tracking (`git rm --cached -r .dirtyroom`) and keep it strictly gitignored.")
    if low.startswith("data/telemetry.db") or base in _TELEMETRY_DB_NAMES:
        return CleanroomViolation("TRACKED_TELEMETRY_DB", norm, "CRITICAL", f"Tracked telemetry database detected: {norm}", "Untrack `data/telemetry.db*` (`git rm --cached data/telemetry.db`) before using cloud sandboxes.")
    if (base == ".env" or base.startswith(".env.")) and base not in _SAFE_ENV_TEMPLATES:
        return CleanroomViolation("TRACKED_ENV_SECRET", norm, "CRITICAL", f"Tracked environment secrets file detected: {norm}", "Untrack `.env*` secrets and configure Antigravity Cloud Network Secrets instead.")
    if base in _PRIVATE_KEY_NAMES or Path(base).suffix in _PRIVATE_KEY_EXTS:
        return CleanroomViolation("TRACKED_PRIVATE_KEY", norm, "CRITICAL", f"Tracked private key material detected: {norm}", "Remove private keys from repository history/tracking; cloud sandboxes must never hold keys.")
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
        if role in _RE_ROLES or bool(data.get("rea")) or bool(data.get("cleanroom_quarantine")) or "PSL-RE-001" in tags:
            violations.append(CleanroomViolation("PSL_RE_001_WORKSPACE", rel_cfg, "CRITICAL", f"Active PSL-RE-001 / RE workspace configuration detected in {rel_cfg}.", "Reverse-engineering / cleanroom quarantined workspaces are hard-blocked from Ring 4 cloud sandboxes."))

    rule_candidates: List[Path] = [repo_root / "AGENTS.md"] if (repo_root / "AGENTS.md").is_file() else []
    rules_dir = repo_root / ".agents" / "rules"
    if rules_dir.is_dir():
        rule_candidates.extend(sorted(rules_dir.glob("*.md"))[:50])
    for md_path in rule_candidates:
        rel_md = md_path.relative_to(repo_root).as_posix()
        if md_path.name.lower() in {"psl-re-001.md", "re-quarantine.md"}:
            violations.append(CleanroomViolation("PSL_RE_001_RULE_FILE", rel_md, "CRITICAL", f"Active PSL-RE-001 quarantine rule file present: {rel_md}", "Do not dispatch PSL-RE-001 repositories to Ring 4 cloud agents."))
            continue
        try:
            text = md_path.read_text(encoding="utf-8", errors="replace")[:32768]
        except OSError:
            continue
        if _ACTIVE_RE_TAG_RE.search(_HTML_COMMENT_RE.sub("", text)) or _STANDALONE_RE_COMMENT_RE.search(text):
            violations.append(CleanroomViolation("PSL_RE_001_TAG", rel_md, "CRITICAL", f"Active PSL-RE-001 workspace tag detected in {rel_md}.", "Keep PSL-RE-001 cleanroom workspaces strictly local (Ring 1-3 only)."))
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
    violations = [v for rel in tracked if (v := _classify_tracked_path(rel)) is not None]
    violations.extend(_check_re_metadata(root))
    has_secret = any(v.code in {"TRACKED_ENV_SECRET", "TRACKED_PRIVATE_KEY"} for v in violations)
    blocked = bool(violations) and (hard_block or has_secret)
    return CleanroomCheckResult(not blocked, blocked, str(root), len(tracked), hard_block, violations)


def _normalize_cloud_status(raw: Any, default: str = "running") -> str:
    low = str(raw or "").strip().lower()
    return _CLOUD_STATUS_MAP.get(low, default)


def _parse_nonneg_int(val: Any) -> Optional[int]:
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return max(0, val)
    if isinstance(val, str):
        s = val.strip()
        if s.isdigit():
            return int(s)
    return None


def _extract_tokens_used(parsed: Mapping[str, Any]) -> Optional[int]:
    direct = _parse_nonneg_int(parsed.get("tokens_used"))
    if direct is not None:
        return direct
    usage = parsed.get("usage")
    if isinstance(usage, Mapping):
        total = _parse_nonneg_int(usage.get("total_tokens"))
        if total is not None:
            return total
        in_t, out_t = _parse_nonneg_int(usage.get("total_input_tokens")), _parse_nonneg_int(usage.get("total_output_tokens"))
        if in_t is not None and out_t is not None:
            return in_t + out_t
    return None


def _validate_safe_ident(label: str, val: str) -> Optional[str]:
    if "\n" in val or "\r" in val or "\0" in val or ".." in val or not _SAFE_IDENT_RE.fullmatch(val):
        return f"Invalid {label}: {val!r} (must match [A-Za-z0-9][A-Za-z0-9._:@-]{{0,127}} with no '..', spaces, slashes, or leading '-')."
    return None


def _validate_allowlist_hosts(raw_hosts: Optional[Sequence[str]]) -> Tuple[List[str], Optional[str]]:
    if raw_hosts is None:
        return [], None
    cleaned: List[str] = []
    for item in raw_hosts:
        if not isinstance(item, str):
            return [], f"Invalid network_allowlist entry: {item!r}"
        host = item.strip()
        if not host:
            continue
        if len(host) > 253 or "\n" in host or "\r" in host or "\0" in host or not _ALLOWLIST_DOMAIN_RE.fullmatch(host):
            return [], f"Invalid network_allowlist domain {host!r} (expected strict hostname or *.domain; bare '*', schemes, paths, and control chars are rejected)."
        cleaned.append(host)
    return cleaned, None


def _extract_environment_id(parsed: Mapping[str, Any], fallback: Optional[str] = None) -> Optional[str]:
    for cand in (
        parsed.get("environment_id"),
        parsed.get("environment") if isinstance(parsed.get("environment"), str) else None,
        parsed.get("environment", {}).get("environment_id") if isinstance(parsed.get("environment"), Mapping) else None,
        fallback,
    ):
        if isinstance(cand, str) and cand.strip():
            return cand.strip()
    return None


def _build_environment_body(env_id: str, cleaned_hosts: List[str], airgap: bool) -> Any:
    if airgap:
        env_obj: Dict[str, Any] = {"type": "remote", "network": "disabled"}
        if env_id:
            env_obj["environment_id"] = env_id
        return env_obj
    if cleaned_hosts:
        env_obj = {"type": "remote", "network": {"allowlist": [{"domain": host} for host in cleaned_hosts]}}
        if env_id:
            env_obj["environment_id"] = env_id
        return env_obj
    return env_id or None


def build_cloud_4b_run_command(
    prompt: str,
    *,
    gemini_bin: str,
    agent: Optional[str] = None,
    default_agent: str = "antigravity-preview-09-2026",
    model: Optional[str] = None,
    model_mode: bool = False,
    max_total_tokens: int = 150000,
    environment_id: Optional[str] = None,
    network_allowlist: Optional[Sequence[str]] = None,
    airgap: bool = False,
) -> Tuple[Optional[List[str]], Dict[str, Any], Dict[str, Any], Optional[str]]:
    """Build schema-validated `gemini-api agent run` command + JSON `--body` (strict `--agent` vs `--model` exclusion)."""
    if not isinstance(prompt, str) or not prompt.strip():
        return None, {}, {}, "prompt must be a non-empty string."
    if isinstance(max_total_tokens, bool) or not isinstance(max_total_tokens, int) or max_total_tokens < 1000 or max_total_tokens > _MAX_INT64:
        return None, {}, {}, f"max_total_tokens must be an int between 1000 and {_MAX_INT64}, got {max_total_tokens!r}"

    clean_agent = agent.strip() if isinstance(agent, str) else None
    clean_model = (model or "").strip()
    clean_env_id = (environment_id or "").strip()
    cleaned_hosts, host_err = _validate_allowlist_hosts(network_allowlist)
    if host_err is not None:
        return None, {}, {}, host_err
    if airgap and cleaned_hosts:
        return None, {}, {}, "airgap=True and network_allowlist are mutually exclusive; pass either airgap or allowlist, not both."
    for lbl, val in (("agent", clean_agent or ""), ("model", clean_model), ("environment_id", clean_env_id)):
        if val and (ident_err := _validate_safe_ident(lbl, val)) is not None:
            return None, {}, {}, ident_err

    explicit_model_mode = bool(model_mode) or (agent is not None and clean_agent == "" and bool(clean_model))
    if explicit_model_mode:
        if clean_agent:
            return None, {}, {}, "--agent and --model select mutually exclusive gemini-api request variants; pass only one."
        if not clean_model:
            return None, {}, {}, "model is required when model_mode=True."
        if clean_env_id or airgap or cleaned_hosts:
            return None, {}, {}, "environment_id, airgap, and network_allowlist require managed agent mode (--agent), not --model mode."
        body_payload: Dict[str, Any] = {"input": prompt} if prompt.startswith("-") else {}
        cmd = [gemini_bin, "agent", "run", *([] if prompt.startswith("-") else [prompt]), "--model", clean_model, "--background", "--output-format", "json"]
        if body_payload:
            cmd.extend(["--body", json.dumps(body_payload, separators=(",", ":"), sort_keys=True)])
        return cmd, body_payload, {"variant": "model", "agent": None, "model": clean_model, "target": f"cloud:gemini-api:{clean_model}"}, None

    eff_agent = clean_agent or default_agent
    if ident_err := _validate_safe_ident("agent", eff_agent):
        return None, {}, {}, ident_err

    body_payload = {}
    if eff_agent.lower().startswith("antigravity"):
        agent_cfg: Dict[str, Any] = {"type": "antigravity", "max_total_tokens": str(max_total_tokens)}
        if clean_model:
            agent_cfg["model"] = clean_model
        body_payload["agent_config"] = agent_cfg
    elif clean_model:
        return (
            None, {}, {},
            f"--agent ({eff_agent!r}) and --model ({clean_model!r}) are mutually exclusive in gemini-api; "
            "omit model or use an antigravity-* agent (which passes reasoning model via agent_config.model).",
        )

    env_val = _build_environment_body(clean_env_id, cleaned_hosts, airgap)
    if env_val is not None:
        body_payload["environment"] = env_val
    if prompt.startswith("-"):
        body_payload["input"] = prompt

    cmd = [gemini_bin, "agent", "run", *([] if prompt.startswith("-") else [prompt]), "--agent", eff_agent, "--background", "--output-format", "json"]
    if body_payload:
        cmd.extend(["--body", json.dumps(body_payload, separators=(",", ":"), sort_keys=True)])
    return cmd, body_payload, {"variant": "agent", "agent": eff_agent, "model": clean_model or None, "target": f"cloud:gemini-api:{eff_agent}"}, None


def dispatch_cloud_4b(
    prompt: str,
    *,
    repo_root: Union[str, Path],
    policy: Optional[AgyisPolicy] = None,
    db: Optional[FleetJobsDB] = None,
    agent: Optional[str] = None,
    model: Optional[str] = None,
    model_mode: bool = False,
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

    eff_budget: Any = eff_policy.cloud.default_max_total_tokens if max_total_tokens is None else max_total_tokens
    eff_bin = gemini_bin or shutil.which("gemini-api") or "gemini-api"
    cmd, body_payload, meta, build_err = build_cloud_4b_run_command(
        prompt, gemini_bin=eff_bin, agent=agent, default_agent=eff_policy.cloud.programmatic_agent,
        model=model, model_mode=model_mode, max_total_tokens=eff_budget,
        environment_id=environment_id, network_allowlist=network_allowlist, airgap=airgap,
    )
    if build_err is not None or cmd is None:
        return {"ok": False, "status": "invalid", "ring": "ring4b", "error": build_err or "Invalid gemini-api cloud dispatch parameters."}

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "ring": "ring4b",
            "variant": meta["variant"],
            "agent": meta["agent"],
            "model": meta["model"],
            "token_budget": eff_budget if meta["variant"] == "agent" else None,
            "environment_id": environment_id,
            "airgap": airgap,
            "request_body": body_payload,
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

    remote_id = str(parsed.get("id") or parsed.get("interaction_id") or parsed.get("job_id") or "").strip()
    resolved_env_id = _extract_environment_id(parsed, fallback=environment_id)
    branch_or_pr = str(parsed.get("branch_or_pr") or parsed.get("pr_url") or parsed.get("branch") or "").strip() or None
    tokens_used = _extract_tokens_used(parsed) or 0
    job_status = _normalize_cloud_status(parsed.get("status"), default="running")

    eff_db = db if db is not None else FleetJobsDB()
    job = eff_db.create_job(
        ring="ring4b",
        target=str(meta["target"]),
        mode="cloud_4b",
        status=job_status,
        prompt_summary=prompt[:400],
        parent_group_id=parent_group_id,
        branch_or_pr=branch_or_pr,
        environment_id=resolved_env_id,
        token_budget=eff_budget if meta["variant"] == "agent" else None,
        tokens_used=tokens_used,
        result={"remote_job_id": remote_id or None, "variant": meta["variant"], "response": parsed},
    )
    return {
        "ok": True,
        "ring": "ring4b",
        "variant": meta["variant"],
        "job": job,
        "remote_job_id": remote_id or None,
        "environment_id": resolved_env_id,
        "token_budget": eff_budget if meta["variant"] == "agent" else None,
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
    id_args = ["--id", remote_id] if remote_id.startswith("-") else [remote_id]
    cmd = [eff_bin, "agent", "status", *id_args, "--output-format", "json"]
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

    if not isinstance(parsed, dict):
        return {"ok": False, "job": job, "error": "Unexpected non-object JSON from gemini-api status."}

    norm_status = _normalize_cloud_status(parsed.get("status") or job.get("status"), default="running")
    tokens_val = _extract_tokens_used(parsed)
    env_id_val = _extract_environment_id(parsed)
    merged_result = dict(res_obj)
    merged_result["latest_status"] = parsed
    updated = eff_db.update_job(
        job_id,
        status=norm_status,
        branch_or_pr=str(parsed.get("branch_or_pr") or parsed.get("pr_url") or parsed.get("branch") or "") or None,
        environment_id=env_id_val,
        tokens_used=tokens_val,
        result=merged_result,
    )
    return {"ok": True, "job": updated or job, "remote_status": parsed}


def _default_summary_db_paths(home_dir: Optional[Union[str, Path]] = None) -> List[Path]:
    """Return candidate local Antigravity `conversation_summaries.db` paths."""
    if home_dir is None:
        env_dir = (os.environ.get("AGYIS_ANTIGRAVITY_DIR") or "").strip()
        if env_dir:
            return [Path(env_dir).expanduser() / "conversation_summaries.db"]
    base = Path(home_dir).expanduser() if home_dir is not None else Path.home()
    return [base / ".gemini" / name / "conversation_summaries.db" for name in DEFAULT_SURFACE_4A_DIRS]


def _parse_workspace_uris(raw: Any) -> List[str]:
    if isinstance(raw, list):
        return [str(u).strip() for u in raw if str(u).strip()]
    if not isinstance(raw, str):
        return []
    text = raw.strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            loaded = json.loads(text)
            if isinstance(loaded, list):
                return [str(u).strip() for u in loaded if str(u).strip()]
        except json.JSONDecodeError:
            pass
    return [text]


def _classify_remote_agent_summary(row: Mapping[str, Any]) -> Optional[str]:
    """Return match reason if a `conversation_summaries` row represents a Surface 4A remote agent."""
    src = str(row.get("source") or "").strip().lower()
    if src and any(tok in src for tok in _REMOTE_AGENT_SOURCE_TOKENS):
        return f"source:{src}"

    app_dir = str(row.get("app_data_dir") or "").strip().lower()
    app_leaf = app_dir.rstrip("/\\").rsplit("/", 1)[-1].rsplit("\\", 1)[-1] if app_dir else ""
    if app_leaf and app_leaf not in _LOCAL_APP_DATA_DIRS and ("remote" in app_leaf or "cloud" in app_leaf):
        return f"app_data_dir:{app_leaf}"

    uris = _parse_workspace_uris(row.get("workspace_uris"))
    for uri in uris:
        low_uri = uri.lower()
        if any(low_uri.startswith(scheme) for scheme in _REMOTE_WORKSPACE_SCHEMES):
            return f"workspace_uri:{uri[:64]}"

    agent_name = str(row.get("agent_name") or "").strip().lower()
    if agent_name and any(agent_name.startswith(pref) for pref in _REMOTE_AGENT_NAME_PREFIXES):
        return f"agent_name:{agent_name}"

    return None


def _scan_summary_dbs_for_4a(db_paths: Sequence[Path], timeout: float) -> Tuple[List[str], int, List[Dict[str, Any]]]:
    """Read `conversation_summaries.db` files strictly read-only (`?mode=ro`) for Surface 4A rows."""
    readable_dbs: List[str] = []
    seen_cids: set[str] = set()
    scanned_cids: set[str] = set()
    sessions: List[Dict[str, Any]] = []
    wanted_cols = ("conversation_id", "title", "preview", "status", "source", "app_data_dir", "agent_name", "workspace_uris", "last_modified_time")

    for db_path in db_paths:
        if not db_path.is_file():
            continue
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = open_readonly_sqlite(db_path, timeout=min(max(0.2, timeout), 1.0), row_factory=True)
            tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "conversation_summaries" not in tables:
                continue
            avail_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(conversation_summaries)").fetchall()}
            if "conversation_id" not in avail_cols:
                continue
            readable_dbs.append(str(db_path))
            select_cols = [c for c in wanted_cols if c in avail_cols]
            order_sql = "ORDER BY last_modified_time DESC" if "last_modified_time" in avail_cols else ""
            rows = conn.execute(f"SELECT {', '.join(select_cols)} FROM conversation_summaries {order_sql} LIMIT ?", (_MAX_SUMMARY_SCAN_ROWS,)).fetchall()
            for row_obj in rows:
                row = dict(row_obj)
                cid = str(row.get("conversation_id") or "").strip()
                if not cid:
                    continue
                scanned_cids.add(cid)
                if cid in seen_cids or len(sessions) >= _MAX_SURFACE_4A_SESSIONS:
                    continue
                reason = _classify_remote_agent_summary(row)
                if reason is None:
                    continue
                seen_cids.add(cid)
                raw_st = str(row.get("status") or "").strip().upper()
                norm_st = "running" if "RUNNING" in raw_st else ("idle" if "IDLE" in raw_st else (raw_st.lower() or "unknown"))
                sessions.append({
                    "id": cid, "title": str(row.get("title") or row.get("preview") or "Remote Agent").strip()[:120],
                    "status": norm_st, "source": str(row.get("source") or row.get("app_data_dir") or "remote_agent"),
                    "workspace_uris": _parse_workspace_uris(row.get("workspace_uris")),
                    "last_modified_time": str(row.get("last_modified_time") or "").strip()[:40], "match_reason": reason,
                })
        except (sqlite3.Error, OSError):
            continue
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
    return readable_dbs, len(scanned_cids), sessions


def _probe_agy_conversations_list(*, agy_runner: Optional[CliRunner], agy_bin: Optional[str], timeout: float) -> Dict[str, Any]:
    """Non-interactive headless fallback using `agy conversations list --limit 50` (never `agy agentview`)."""
    eff_agy = agy_bin or shutil.which("agy") or "agy"
    exec_fn = agy_runner or _default_cli_runner
    try:
        proc = exec_fn([eff_agy, "conversations", "list", "--limit", "50"], None, timeout)
    except (FileNotFoundError, OSError, subprocess.SubprocessError) as exc:
        return {
            "available": False, "source": "unavailable", "sessions": [],
            "note": "No readable local Antigravity summary DBs and headless `agy conversations list` unavailable.",
            "warning": f"Headless Surface 4A discovery unavailable ({exc}); failing open.",
        }
    if proc.returncode != 0:
        return {
            "available": False, "source": "unavailable", "sessions": [],
            "note": "Headless `agy conversations list` failed; failing open.",
            "warning": f"agy conversations list exited {proc.returncode}; failing open.",
        }

    raw = (proc.stdout or "").strip()
    sessions: List[Dict[str, Any]] = []
    local_count = 0
    if raw:
        try:
            loaded = json.loads(raw)
            items = loaded if isinstance(loaded, list) else (loaded.get("sessions") or loaded.get("conversations") or [])
            if isinstance(items, list):
                local_count = len(items)
                for item in items[:_MAX_SURFACE_4A_SESSIONS]:
                    if isinstance(item, Mapping) and (_classify_remote_agent_summary(item) is not None or bool(item.get("remote_agent"))):
                        sessions.append(dict(item))
        except json.JSONDecodeError:
            for line in raw.splitlines():
                m = _AGY_CONV_LINE_RE.match(line.strip())
                if not m:
                    continue
                local_count += 1
                title = m.group("title").strip()
                if "[remote-agent]" in title.lower() or "[cloud]" in title.lower():
                    sessions.append({"id": m.group("id"), "title": title[:120], "status": m.group("status").lower(), "last_modified_time": m.group("modified"), "source": "agy_conversations_list"})

    note = (
        f"Discovered {len(sessions)} Surface 4A remote-agent session(s) via headless `agy conversations list`."
        if sessions
        else f"No Surface 4A remote-agent sessions found across {local_count} local CLI conversation(s) (`agy agentview --remote-agent` is an interactive TUI and is not launched headlessly)."
    )
    return {"available": True, "source": "agy_conversations_list", "sessions": sessions, "local_conversations_scanned": local_count, "note": note, "warning": None}


def discover_surface_4a_sessions(
    *,
    agy_runner: Optional[CliRunner] = None,
    agy_bin: Optional[str] = None,
    summary_db_paths: Optional[Sequence[Union[str, Path]]] = None,
    home_dir: Optional[Union[str, Path]] = None,
    timeout: float = 8.0,
) -> Dict[str, Any]:
    """Headlessly discover Surface 4A Remote Agent sessions without launching interactive `agy agentview`."""
    should_scan_dbs = summary_db_paths is not None or home_dir is not None or agy_runner is None
    if should_scan_dbs:
        candidates = (
            [Path(p).expanduser() for p in summary_db_paths]
            if summary_db_paths is not None
            else _default_summary_db_paths(home_dir=home_dir)
        )
        readable_dbs, scanned_count, sessions = _scan_summary_dbs_for_4a(candidates, timeout=timeout)
        if readable_dbs:
            note = (
                f"Discovered {len(sessions)} Surface 4A remote-agent session(s) from local read-only summary DB(s)."
                if sessions
                else (
                    f"No Surface 4A remote-agent sessions found across {scanned_count} local conversation summary row(s) "
                    "(interactive `agy agentview --remote-agent` TUI is not invoked headlessly; "
                    "open Antigravity Desktop/Web/Mobile or run `agy agentview --remote-agent` in a TTY for live cloud sync)."
                )
            )
            return {
                "available": True,
                "source": "sqlite_summaries_ro",
                "sessions": sessions,
                "local_conversations_scanned": scanned_count,
                "db_paths": readable_dbs,
                "note": note,
                "warning": None,
            }

    return _probe_agy_conversations_list(agy_runner=agy_runner, agy_bin=agy_bin, timeout=timeout)


def get_cloud_status(
    *,
    db: Optional[FleetJobsDB] = None,
    agy_runner: Optional[CliRunner] = None,
    agy_bin: Optional[str] = None,
    summary_db_paths: Optional[Sequence[Union[str, Path]]] = None,
    home_dir: Optional[Union[str, Path]] = None,
    repo_root: Optional[Union[str, Path]] = None,
    policy: Optional[AgyisPolicy] = None,
    timeout: float = 8.0,
) -> Dict[str, Any]:
    """Combine Surface 4B `jobs.db` records with headless Surface 4A local discovery (fail-open)."""
    eff_db = db if db is not None else FleetJobsDB()
    jobs_4b = eff_db.list_jobs(ring="ring4b", limit=50)
    active_4b = sum(1 for j in jobs_4b if j.get("status") in {"queued", "running"})
    tokens_4b = sum(int(j.get("tokens_used") or 0) for j in jobs_4b)

    surface_4a = discover_surface_4a_sessions(
        agy_runner=agy_runner,
        agy_bin=agy_bin,
        summary_db_paths=summary_db_paths,
        home_dir=home_dir,
        timeout=timeout,
    )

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
    "DEFAULT_SURFACE_4A_DIRS",
    "build_cloud_4b_run_command",
    "check_cloud_cleanroom",
    "discover_surface_4a_sessions",
    "dispatch_cloud_4b",
    "get_cloud_status",
    "poll_cloud_4b_job",
]
