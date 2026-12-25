# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Ring 3 Operational Utilities: Keepawake, 4-Stage Recovery, Capability Routing & Sidecar (D5, D7).
"""

from __future__ import annotations

import json
from pathlib import Path
import shlex
import subprocess
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from harness.automation.templates import (
    default_config_dir,
    detect_local_iana_timezone,
    validate_sidecar_config,
)
from harness.fleet.manifest import FleetManifest, FleetNode, VirtualTarget, load_manifest
from harness.policy.loader import load_policy_safe
from harness.policy.models import AgyisPolicy
from harness.remote.runner import RemoteRunner
from harness.utils.state import atomic_write_json

LocalShellRunner = Callable[[str, float], subprocess.CompletedProcess[str]]

FLEET_SIDECAR_ID = "agyis-fleet-health-sweep"
FLEET_SIDECAR_CRON = "*/30 * * * *"

_TASK_ROUTING_PROFILES: Dict[str, Tuple[Tuple[str, ...], Tuple[str, ...]]] = {
    # task_type -> (preferred tags/capabilities, preferred kinds/roles)
    "gpu": (("cuda", "gpu", "rocm", "vulkan", "tpu"), ("compute", "worker")),
    "cuda": (("cuda", "gpu"), ("compute", "worker")),
    "ml": (("cuda", "gpu", "tpu", "ml", "train", "ram_64gb"), ("compute", "worker")),
    "train": (("cuda", "gpu", "tpu", "train"), ("compute", "worker")),
    "inference": (("cuda", "gpu", "vulkan", "inference"), ("compute", "worker")),
    "build": (("ram_64gb", "ram_32gb", "build", "ci", "cpu"), ("worker", "cloud")),
    "compile": (("ram_64gb", "ram_32gb", "build", "cpu"), ("worker", "cloud")),
    "test": (("ci", "build", "ram_32gb", "programmatic"), ("worker", "cloud")),
    "ci": (("ci", "programmatic", "background", "airgap"), ("cloud", "worker")),
    "cloud": (("cloud", "async", "programmatic", "background", "pr_triage"), ("cloud",)),
    "async": (("async", "cloud", "background", "pr_triage"), ("cloud",)),
    "pr-triage": (("pr_triage", "cloud", "async", "mobile"), ("cloud",)),
    "overnight": (("cloud", "background", "async", "programmatic"), ("cloud",)),
    "bulk-sync": (("bulk_sync", "storage", "archive", "backup"), ("storage",)),
    "storage": (("storage", "bulk_sync", "archive", "backup"), ("storage",)),
    "backup": (("backup", "storage", "archive"), ("storage",)),
    "interactive": (("mobile", "swarm"), ("anchor", "cloud")),
    "review": (("mobile", "pr_triage"), ("anchor", "cloud")),
}


def _run_shell(
    node: FleetNode,
    cmd: str,
    *,
    runner: Optional[RemoteRunner],
    local_runner: Optional[LocalShellRunner],
    timeout: int = 15,
) -> subprocess.CompletedProcess[str]:
    if node.is_local:
        if local_runner is not None:
            return local_runner(cmd, float(timeout))
        return subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, timeout=timeout, check=False)
    eff_runner = runner or RemoteRunner(default_timeout=timeout)
    return eff_runner.run(
        target=node.ssh_host,
        remote_cmd=cmd,
        port=node.ssh_port,
        timeout=timeout,
        capture_output=True,
        text=True,
    )


def keepawake_node(
    node_alias: str,
    *,
    minutes: Optional[int] = None,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    policy: Optional[AgyisPolicy] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalShellRunner] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Acquire a detached `systemd-inhibit` idle/sleep lock on a physical Ring 3 node."""
    eff_policy = policy if policy is not None else load_policy_safe(workspace_root=workspace_root)
    eff_manifest = manifest or load_manifest(manifest_path, policy=eff_policy, workspace_root=workspace_root)
    node = eff_manifest.get_node(node_alias)
    if node is None:
        return {"ok": False, "node": node_alias, "error": f"Unknown fleet node: {node_alias!r}"}
    if not node.enabled:
        return {"ok": False, "node": node_alias, "error": f"Fleet node {node_alias!r} is disabled."}

    eff_minutes = int(minutes) if minutes is not None else int(eff_policy.fleet.keepawake_default_minutes)
    if eff_minutes < 1 or eff_minutes > 10080:
        return {"ok": False, "node": node.alias, "error": f"minutes must be in 1..10080, got {eff_minutes}"}

    seconds = eff_minutes * 60
    cmd = (
        "if ! command -v systemd-inhibit >/dev/null 2>&1; then echo NO_SYSTEMD_INHIBIT >&2; exit 127; fi; "
        f"nohup systemd-inhibit --what=idle:sleep --who=agyis-fleet "
        f"--why='Agyis fleet session ({eff_minutes}m)' sleep {seconds} >/dev/null 2>&1 & echo $!"
    )
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "node": node.alias,
            "minutes": eff_minutes,
            "seconds": seconds,
            "command": cmd,
        }

    proc = _run_shell(node, cmd, runner=runner, local_runner=local_runner, timeout=15)
    if proc.returncode != 0:
        return {
            "ok": False,
            "node": node.alias,
            "minutes": eff_minutes,
            "error": (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:300],
        }

    raw_pid = (proc.stdout or "").strip().splitlines()[-1].strip() if (proc.stdout or "").strip() else ""
    pid = int(raw_pid) if raw_pid.isdigit() else None
    return {
        "ok": True,
        "node": node.alias,
        "minutes": eff_minutes,
        "seconds": seconds,
        "pid": pid,
        "command": cmd,
    }


def recover_node(
    node_alias: str,
    *,
    repo_root: Optional[str] = None,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalShellRunner] = None,
    timeout: int = 15,
) -> Dict[str, Any]:
    """Run 4-stage outage diagnostic (ControlMaster, host health, dirty worktrees, daemons)."""
    eff_manifest = manifest or load_manifest(manifest_path)
    node = eff_manifest.get_node(node_alias)
    if node is None:
        return {"ok": False, "node": node_alias, "healthy": False, "error": f"Unknown fleet node: {node_alias!r}"}

    eff_runner = runner or RemoteRunner(default_timeout=timeout)
    stages: List[Dict[str, Any]] = []
    actions_taken: List[str] = []
    recommendations: List[str] = []
    dirty_repos: List[Dict[str, Any]] = []

    # Stage 1: SSH ControlMaster reachability + stale socket cleanup retry
    s1 = _run_shell(node, "echo PONG", runner=eff_runner, local_runner=local_runner, timeout=timeout)
    if s1.returncode != 0 and not node.is_local:
        removed = eff_runner.cleanup_target_socket(node.ssh_host, port=node.ssh_port)
        actions_taken.append(f"cleaned stale ControlMaster socket ({len(removed)} removed)")
        s1 = _run_shell(node, "echo PONG", runner=eff_runner, local_runner=local_runner, timeout=timeout)

    s1_ok = s1.returncode == 0 and "PONG" in (s1.stdout or "")
    stages.append(
        {
            "stage": 1,
            "name": "ssh_controlmaster",
            "ok": s1_ok,
            "detail": "reachable" if s1_ok else (s1.stderr or s1.stdout or f"exit {s1.returncode}").strip()[:200],
        }
    )
    if not s1_ok:
        recommendations.append(f"Verify host power/network and SSH key auth to '{node.ssh_host}'.")
        return {
            "ok": False,
            "node": node.alias,
            "healthy": False,
            "stages": stages,
            "dirty_repos": dirty_repos,
            "actions_taken": actions_taken,
            "recommendations": recommendations,
        }

    # Stage 2: Host health (uptime, memory, disk)
    s2 = _run_shell(
        node,
        "uptime 2>/dev/null; free -m 2>/dev/null | awk '/^Mem:/ {print \"MEM=\"$3\"/\"$2}'; df -h / 2>/dev/null | awk 'NR==2 {print \"DISK=\"$5}'",
        runner=eff_runner,
        local_runner=local_runner,
        timeout=timeout,
    )
    s2_ok = s2.returncode == 0
    stages.append({"stage": 2, "name": "host_health", "ok": s2_ok, "detail": (s2.stdout or "").strip()[:240]})

    # Stage 3: Git dirty worktree & stale index.lock audit
    repos = [repo_root] if repo_root else list(node.repo_roots[:5])
    if repos:
        checks: List[str] = []
        for rp in repos:
            q_rp = shlex.quote(rp)
            checks.append(
                f"if [ -d {q_rp} ]; then "
                f"LCK=$([ -f {q_rp}/.git/index.lock ] && echo yes || echo no); "
                f"CNT=$(git -C {q_rp} status --porcelain 2>/dev/null | wc -l | tr -d ' '); "
                f"WT=$(git -C {q_rp} worktree list --porcelain 2>/dev/null | grep -c '^worktree ' || echo 0); "
                f"echo REPO={q_rp}\\|\"$CNT\"\\|\"$LCK\"\\|\"$WT\"; fi"
            )
        s3 = _run_shell(node, "; ".join(checks), runner=eff_runner, local_runner=local_runner, timeout=timeout)
        for line in (s3.stdout or "").splitlines():
            if line.strip().startswith("REPO="):
                parts = line.strip()[5:].split("|")
                if len(parts) >= 4:
                    cnt = int(parts[1]) if parts[1].isdigit() else 0
                    has_lock = parts[2].strip() == "yes"
                    wt_count = int(parts[3]) if parts[3].isdigit() else 0
                    if cnt > 0 or has_lock:
                        dirty_repos.append(
                            {
                                "path": parts[0].strip("'\""),
                                "dirty_count": cnt,
                                "stale_index_lock": has_lock,
                                "worktree_count": wt_count,
                            }
                        )
        s3_ok = s3.returncode == 0 and not dirty_repos
        if dirty_repos:
            recommendations.append("Inspect/stash dirty worktrees or remove stale `.git/index.lock` before syncing.")
        stages.append(
            {
                "stage": 3,
                "name": "git_worktrees",
                "ok": s3_ok,
                "detail": f"{len(dirty_repos)} dirty/locked repo(s) out of {len(repos)}",
            }
        )
    else:
        stages.append({"stage": 3, "name": "git_worktrees", "ok": True, "detail": "no repo_roots configured"})

    # Stage 4: Antigravity remote-control daemon & language server check
    s4 = _run_shell(
        node,
        "if systemctl --user is-active agy-remote-control >/dev/null 2>&1 "
        "|| systemctl --user is-active antigravity-cli-daemon >/dev/null 2>&1 "
        "|| pgrep -f '[a]gy remote-control' >/dev/null 2>&1; "
        "then echo DAEMON=active; else echo DAEMON=inactive; fi; "
        "LS_VAL=$(pgrep -fc '[l]anguage_server' 2>/dev/null); echo LS=${LS_VAL:-0}",
        runner=eff_runner,
        local_runner=local_runner,
        timeout=timeout,
    )
    s4_out = s4.stdout or ""
    daemon_active = "DAEMON=active" in s4_out
    if not daemon_active:
        recommendations.append(f"Start remote control daemon on {node.alias}: agy remote-control start --name {node.alias}")
    stages.append(
        {
            "stage": 4,
            "name": "antigravity_daemons",
            "ok": daemon_active,
            "detail": s4_out.strip().replace("\n", " "),
        }
    )

    healthy = all(bool(st["ok"]) for st in stages)
    return {
        "ok": True,
        "node": node.alias,
        "healthy": healthy,
        "stages": stages,
        "dirty_repos": dirty_repos,
        "actions_taken": actions_taken,
        "recommendations": recommendations,
    }


def route_task(
    task_type: str,
    *,
    required_tags: Sequence[str] = (),
    prefer_local: bool = False,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    policy: Optional[AgyisPolicy] = None,
    workspace_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Match a task type & capability tags across physical Ring 3 nodes and virtual Ring 4/compute/storage targets."""
    eff_manifest = manifest or load_manifest(
        manifest_path,
        policy=policy,
        workspace_root=workspace_root,
        missing_ok=True,
    )
    norm_type = (task_type or "").strip().lower()
    req_tags = {t.strip().lower() for t in required_tags if t and t.strip()}
    profile_tags, profile_roles = _TASK_ROUTING_PROFILES.get(norm_type, ((norm_type,), ()))
    desired_tags = set(profile_tags) | req_tags

    candidates: List[Dict[str, Any]] = []

    for node in eff_manifest.enabled_nodes():
        node_tags = {t.lower() for t in node.hardware_tags}
        if req_tags and not req_tags.issubset(node_tags):
            continue
        score = 0
        reasons: List[str] = []
        matched = sorted(desired_tags & node_tags)
        if matched:
            score += 30 * len(matched)
            reasons.append(f"hardware_tags={','.join(matched)}")
        if node.role.lower() in profile_roles:
            score += 20
            reasons.append(f"role={node.role}")
        if prefer_local and node.is_local:
            score += 15
            reasons.append("prefer_local")
        elif not prefer_local and not node.is_local and norm_type in {"gpu", "cuda", "ml", "train", "build", "compile"}:
            score += 5
            reasons.append("offload_worker")
        if score > 0 or not desired_tags:
            candidates.append(
                {
                    "target": node.alias,
                    "surface": "ring3_ssh" if not node.is_local else "ring3_local",
                    "kind": "physical",
                    "role": node.role,
                    "score": score,
                    "reasons": reasons or ["fallback_physical"],
                }
            )

    for vt in eff_manifest.enabled_virtual_targets():
        vt_caps = {c.lower() for c in vt.capabilities} | {vt.kind.lower(), vt.surface.lower()}
        if req_tags and not req_tags.issubset(vt_caps):
            continue
        score = 0
        reasons = []
        matched = sorted(desired_tags & vt_caps)
        if matched:
            score += 25 * len(matched)
            reasons.append(f"capabilities={','.join(matched)}")
        if vt.kind.lower() in profile_roles:
            score += 20
            reasons.append(f"kind={vt.kind}")
        if norm_type and norm_type in vt.target_id.lower():
            score += 15
            reasons.append(f"target_match={vt.target_id}")
        if score > 0:
            candidates.append(
                {
                    "target": vt.target_id,
                    "surface": vt.surface or vt.kind,
                    "kind": f"virtual:{vt.kind}",
                    "role": vt.kind,
                    "score": score,
                    "reasons": reasons,
                }
            )

    candidates.sort(key=lambda c: (-int(c["score"]), c["kind"] != "physical", c["target"]))
    return {
        "ok": bool(candidates),
        "task_type": norm_type,
        "required_tags": sorted(req_tags),
        "recommended": candidates[0] if candidates else None,
        "candidates": candidates,
    }


def build_fleet_sidecar_config(
    *,
    workspace_root: Optional[Union[str, Path]] = None,
    tz: Optional[str] = None,
    cron: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a disabled-by-default Desktop schedule `sidecar.json` for fleet health sweeps."""
    eff_tz = (tz or "").strip() or detect_local_iana_timezone()
    eff_cron = (cron or "").strip() or FLEET_SIDECAR_CRON
    ws = Path(workspace_root).resolve() if workspace_root is not None else Path.cwd().resolve()
    config: Dict[str, Any] = {
        "builtin": "schedule",
        "args": [
            f"CRON_TZ={eff_tz} {eff_cron}",
            "agentapi",
            "new-conversation",
            "--",
            (
                f"Run zero-token Agyis fleet status and quota sweep in {ws}: execute "
                "'agyis fleet status --json' and 'agyis fleet quota --json'. "
                "Report unreachable nodes, dirty repos, or low-quota warnings concisely."
            ),
        ],
        "restart_policy": "always",
        "display_name": "Agyis Fleet Health & Quota Sweep",
        "description": (
            f"Scheduled fleet health snapshot ({eff_tz}) refreshing fleet_nodes.json "
            "and checking shared quota headroom once enabled in Antigravity Desktop."
        ),
        "agent_permissions": {
            "workspace_uris": [ws.as_uri()],
            "access_grants": [
                "command(agyis fleet status --json)",
                "command(agyis fleet quota --json)",
            ],
        },
    }
    ok, errors = validate_sidecar_config(config)
    if not ok:
        raise ValueError(f"Invalid fleet sidecar configuration: {'; '.join(errors)}")
    return config


def sidecar_status(*, config_dir: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Inspect whether the disabled-by-default fleet schedule sidecar is installed and valid."""
    eff_dir = Path(config_dir).expanduser().resolve() if config_dir is not None else default_config_dir()
    path = eff_dir / "sidecars" / FLEET_SIDECAR_ID / "sidecar.json"
    if not path.is_file():
        return {
            "ok": True,
            "installed": False,
            "valid": False,
            "enabled": False,
            "sidecar_id": FLEET_SIDECAR_ID,
            "path": str(path),
            "errors": [],
        }
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return {
            "ok": False,
            "installed": True,
            "valid": False,
            "enabled": False,
            "sidecar_id": FLEET_SIDECAR_ID,
            "path": str(path),
            "errors": [str(exc)],
        }
    valid, errors = validate_sidecar_config(data)
    return {
        "ok": valid,
        "installed": True,
        "valid": valid,
        "enabled": False,
        "sidecar_id": FLEET_SIDECAR_ID,
        "path": str(path),
        "schedule": data.get("args", [""])[0] if isinstance(data.get("args"), list) and data.get("args") else "",
        "errors": errors,
    }


def sidecar_install(
    *,
    config_dir: Optional[Union[str, Path]] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    tz: Optional[str] = None,
    cron: Optional[str] = None,
    overwrite: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Install the disabled-by-default Desktop schedule `sidecar.json` (never auto-enables)."""
    config = build_fleet_sidecar_config(workspace_root=workspace_root, tz=tz, cron=cron)
    eff_dir = Path(config_dir).expanduser().resolve() if config_dir is not None else default_config_dir()
    target_path = eff_dir / "sidecars" / FLEET_SIDECAR_ID / "sidecar.json"
    if target_path.exists() and not overwrite and not dry_run:
        raise FileExistsError(
            f"Fleet sidecar already exists at {target_path}. Pass --overwrite to replace."
        )
    if not dry_run:
        atomic_write_json(target_path, config, indent=2, trailing_newline=True)
    return {
        "ok": True,
        "sidecar_id": FLEET_SIDECAR_ID,
        "path": str(target_path),
        "enabled": False,
        "dry_run": dry_run,
        "written": not dry_run,
        "schedule": config["args"][0],
        "config": config,
    }


__all__ = [
    "FLEET_SIDECAR_CRON",
    "FLEET_SIDECAR_ID",
    "LocalShellRunner",
    "build_fleet_sidecar_config",
    "keepawake_node",
    "recover_node",
    "route_task",
    "sidecar_install",
    "sidecar_status",
]
