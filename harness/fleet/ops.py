# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Ring 3 Operational Utilities: Keepawake, 4-Stage Recovery, Capability Routing & Sidecar (D5, D7).
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import shlex
import subprocess
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from harness.automation.templates import (
    default_config_dir,
    detect_local_iana_timezone,
    validate_sidecar_config,
)
from harness.fleet.board_client import resolve_nodes_snapshot_path
from harness.fleet.capabilities import node_supports_transport
from harness.fleet.manifest import FleetManifest, FleetNode, VirtualTarget, load_manifest
from harness.fleet.win_git_probes import build_win_git_worktree_audit_command
from harness.fleet.win_probes import build_win_daemon_check_command, build_win_echo_pong_command, build_win_host_health_command, build_win_keepawake_command, is_windows_node, run_local_shell
from harness.policy.loader import load_policy_safe
from harness.policy.models import AgyisPolicy
from harness.remote.runner import RemoteRunner
from harness.utils.macos_probes import (
    MACOS_DAEMON_ACTIVE_SH,
    MACOS_LS_COUNT_SH,
    build_macos_ram_probe_sh,
)
from harness.utils.paths import safe_cwd
from harness.utils.state import atomic_write_json

LocalShellRunner = Callable[[str, float], subprocess.CompletedProcess[str]]

FLEET_SIDECAR_ID = "agyis-fleet-health-sweep"
FLEET_SIDECAR_CRON = "*/30 * * * *"

_TASK_ROUTING_PROFILES: Dict[str, Tuple[Tuple[str, ...], Tuple[str, ...]]] = {
    # task_type -> (preferred tags/capabilities, preferred kinds/roles)
    # GPU / Accelerator / ML
    "gpu": (("cuda", "gpu", "rocm", "vulkan", "tpu"), ("compute", "worker")),
    "cuda": (("cuda", "gpu"), ("compute", "worker")),
    "vulkan": (("vulkan", "gpu", "rocm", "igpu"), ("compute", "worker", "handheld")),
    "rocm": (("rocm", "amd", "gpu", "vulkan"), ("compute", "worker")),
    "ml": (("cuda", "gpu", "tpu", "ml", "train", "ram_64gb"), ("compute", "worker")),
    "train": (("cuda", "gpu", "tpu", "train", "ram_64gb"), ("compute", "worker")),
    "inference": (("cuda", "gpu", "vulkan", "rocm", "inference"), ("compute", "worker")),
    "colab": (("colab", "tpu", "cuda", "gpu", "ml", "train"), ("compute",)),
    # Heavy CPU / RAM / Build / CI / Fuzz
    "build": (("ram_64gb", "ram_32gb", "build", "ci", "cpu"), ("worker", "compute", "cloud")),
    "compile": (("ram_64gb", "ram_32gb", "build", "cpu"), ("worker", "compute", "cloud")),
    "test": (("ci", "build", "ram_32gb", "programmatic", "cpu"), ("worker", "compute", "cloud")),
    "ci": (("ci", "programmatic", "background", "airgap"), ("cloud", "worker", "compute")),
    "fuzz": (("cpu", "ram_32gb", "ram_64gb", "ci", "build"), ("worker", "compute", "cloud")),
    "ram": (("ram_64gb", "ram_32gb", "high_ram", "memory"), ("compute", "worker")),
    "high-ram": (("ram_64gb", "high_ram", "ram_32gb", "memory"), ("compute", "worker")),
    # Handheld / ARM / Lightweight
    "handheld": (("handheld", "vulkan", "apu", "portable", "low_power"), ("handheld", "worker")),
    "arm": (("arm", "arm64", "aarch64", "mobile", "low_power"), ("handheld", "mobile_companion", "worker")),
    # SWE Workflow & Offload Roles
    "research": (("research", "cpu", "ram_32gb", "docs", "swarm"), ("worker", "compute", "anchor", "cloud")),
    "review": (("review", "audit", "verify", "mobile", "pr_triage"), ("anchor", "worker", "compute", "cloud")),
    "audit": (("audit", "verify", "ci", "ram_32gb", "build"), ("worker", "compute", "anchor")),
    "verify": (("verify", "audit", "ci", "build"), ("worker", "compute", "anchor")),
    "docs": (("docs", "research", "cpu", "lightweight"), ("worker", "handheld", "anchor", "cloud")),
    "offload": (("cpu", "ram_32gb", "ram_64gb", "build", "worker"), ("worker", "compute")),
    # Anchor-Pinned Custody / GPG / Merge
    "merge": (("anchor", "gpg", "custodian", "merge"), ("anchor",)),
    "custodian": (("anchor", "gpg", "custodian"), ("anchor",)),
    "gpg": (("anchor", "gpg"), ("anchor",)),
    # Ring 4 Cloud & Storage
    "cloud": (("cloud", "async", "programmatic", "background", "pr_triage"), ("cloud",)),
    "async": (("async", "cloud", "background", "pr_triage"), ("cloud",)),
    "pr-triage": (("pr_triage", "cloud", "async", "mobile"), ("cloud",)),
    "overnight": (("cloud", "background", "async", "programmatic"), ("cloud",)),
    "bulk-sync": (("bulk_sync", "storage", "archive", "backup"), ("storage",)),
    "storage": (("storage", "bulk_sync", "archive", "backup"), ("storage",)),
    "backup": (("backup", "storage", "archive"), ("storage",)),
    "interactive": (("mobile", "swarm"), ("anchor", "cloud")),
}

_ANCHOR_PINNED_TASKS = frozenset({"merge", "custodian", "gpg"})
_HIGH_RAM_TASKS = frozenset({"build", "compile", "ci", "ram", "high-ram", "ml", "train", "audit"})
_GPU_TASKS = frozenset({"gpu", "cuda", "vulkan", "rocm", "ml", "train", "inference"})
_REMOTE_HEAVY_TASKS = frozenset({"build", "compile", "ci", "test", "fuzz", "research", "docs", "offload"})
_VIRTUAL_ONLY_TASKS = frozenset({"cloud", "async", "pr-triage", "overnight", "bulk-sync", "storage", "backup", "colab"})
_CUDA_GPU_MARKERS = ("nvidia", "cuda", "geforce", "rtx", "gtx", "quadro", "tesla")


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
        return run_local_shell(cmd, is_windows=is_windows_node(node), timeout=float(timeout))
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
    if is_windows_node(node):
        cmd = build_win_keepawake_command(eff_minutes)
    else:
        cmd = (
            "if command -v systemd-inhibit >/dev/null 2>&1; then "
            f"nohup systemd-inhibit --what=idle:sleep --who=agyis-fleet "
            f"--why='Agyis fleet session ({eff_minutes}m)' sleep {seconds} >/dev/null 2>&1 & echo $!; "
            "elif command -v caffeinate >/dev/null 2>&1; then "
            f"nohup caffeinate -di -t {seconds} >/dev/null 2>&1 & echo $!; "
            "else echo NO_SYSTEMD_INHIBIT >&2; exit 127; fi"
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

    win_node = is_windows_node(node)

    # Stage 1: SSH ControlMaster reachability + stale socket cleanup retry
    ping_cmd = build_win_echo_pong_command() if win_node else "echo PONG"
    s1 = _run_shell(node, ping_cmd, runner=eff_runner, local_runner=local_runner, timeout=timeout)
    if s1.returncode != 0 and not node.is_local:
        removed = eff_runner.cleanup_target_socket(node.ssh_host, port=node.ssh_port)
        actions_taken.append(f"cleaned stale ControlMaster socket ({len(removed)} removed)")
        s1 = _run_shell(node, ping_cmd, runner=eff_runner, local_runner=local_runner, timeout=timeout)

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
    health_cmd = build_win_host_health_command() if win_node else (
        "uptime 2>/dev/null; "
        "if command -v free >/dev/null 2>&1; then free -m 2>/dev/null | awk '/^Mem:/ {print \"MEM=\"$3\"/\"$2}'; "
        "elif command -v vm_stat >/dev/null 2>&1 && command -v sysctl >/dev/null 2>&1; then "
        f"{build_macos_ram_probe_sh()}; fi; df -h / 2>/dev/null | awk 'NR==2 {{print \"DISK=\"$5}}'"
    )
    s2 = _run_shell(node, health_cmd, runner=eff_runner, local_runner=local_runner, timeout=timeout)
    s2_ok = s2.returncode == 0
    stages.append({"stage": 2, "name": "host_health", "ok": s2_ok, "detail": (s2.stdout or "").strip()[:240]})

    # Stage 3: Git dirty worktree & stale index.lock audit
    repos = [repo_root] if repo_root else list(node.repo_roots[:5])
    if repos:
        if win_node:
            audit_cmd = build_win_git_worktree_audit_command(repos)
        else:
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
            audit_cmd = "; ".join(checks)
        s3 = _run_shell(node, audit_cmd, runner=eff_runner, local_runner=local_runner, timeout=timeout)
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
    daemon_cmd = build_win_daemon_check_command() if win_node else (
        "if systemctl --user is-active agy-remote-control >/dev/null 2>&1 "
        "|| systemctl --user is-active antigravity-cli-daemon >/dev/null 2>&1 "
        f"|| {MACOS_DAEMON_ACTIVE_SH} || pgrep -f '[a]gy remote-control' >/dev/null 2>&1; "
        f"then echo DAEMON=active; else echo DAEMON=inactive; fi; {MACOS_LS_COUNT_SH}; echo LS=${{LS_VAL:-0}}"
    )
    s4 = _run_shell(node, daemon_cmd, runner=eff_runner, local_runner=local_runner, timeout=timeout)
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


def _safe_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        out = float(str(val).strip())
    except (ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _safe_int(val: Any) -> Optional[int]:
    num = _safe_float(val)
    if num is None:
        return None
    try:
        return int(num)
    except (ValueError, OverflowError):
        return None


def _load_nodes_snapshot(
    nodes_snapshot: Optional[Dict[str, Any]],
    snapshot_path: Optional[Union[str, Path]],
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Load explicit or cached `fleet_nodes.json`; returns `(snapshot_dict, was_explicit)`."""
    if isinstance(nodes_snapshot, dict):
        return nodes_snapshot, True
    explicit_path = snapshot_path is not None and bool(str(snapshot_path).strip())
    path = resolve_nodes_snapshot_path(snapshot_path, for_write=False)
    if not path.is_file():
        return None, explicit_path
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return (parsed if isinstance(parsed, dict) else None), explicit_path
    except (OSError, json.JSONDecodeError, ValueError):
        return None, explicit_path


def _compute_snapshot_age_s(snapshot: Optional[Mapping[str, Any]]) -> Optional[float]:
    if not isinstance(snapshot, Mapping):
        return None
    raw_ts = str(snapshot.get("generated_at") or "").strip()
    if not raw_ts:
        return None
    try:
        dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return round(max(0.0, (datetime.now(timezone.utc) - dt).total_seconds()), 1)
    except ValueError:
        return None


def _score_live_node_telemetry(
    live: Mapping[str, Any],
    norm_type: str,
) -> Tuple[float, List[str], Dict[str, Any]]:
    """Compute live CPU/RAM/latency/GPU headroom score delta, reasons, and telemetry summary."""
    reachable = live.get("reachable") is not False
    cores = _safe_int(live.get("cpu_cores"))
    load = _safe_float(live.get("cpu_load"))
    ram_used = _safe_float(live.get("ram_used_mb"))
    ram_total = _safe_float(live.get("ram_total_mb"))
    latency_ms = _safe_float(live.get("latency_ms"))
    gpu_str = str(live.get("gpu") or "").strip()
    gpu_low = gpu_str.lower()
    free_gb: Optional[float] = None
    if ram_total is not None and ram_total > 0 and ram_used is not None:
        free_gb = max(0.0, ram_total - ram_used) / 1024.0
    elif _safe_float(live.get("ram_free_gb")) is not None:
        free_gb = max(0.0, float(_safe_float(live.get("ram_free_gb")) or 0.0))

    summary: Dict[str, Any] = {
        "reachable": reachable,
        "cpu_cores": cores,
        "cpu_load": load,
        "ram_used_mb": int(ram_used) if ram_used is not None else None,
        "ram_total_mb": int(ram_total) if ram_total is not None else None,
        "ram_free_gb": round(free_gb, 1) if free_gb is not None else None,
        "latency_ms": round(latency_ms, 1) if latency_ms is not None else None,
        "gpu": gpu_str or "none",
    }
    if isinstance(live.get("agy_cli_available"), bool):
        summary["agy_cli_available"] = bool(live["agy_cli_available"])
    if isinstance(live.get("supported_transports"), list):
        summary["supported_transports"] = list(live["supported_transports"])
    if not reachable:
        return -50.0, ["offline_included"], summary

    delta = 0.0
    reasons: List[str] = []
    if load is not None and load >= 0.0:
        eff_cores = max(1, cores or 1)
        cpu_bonus = round((1.0 - min(1.0, load / eff_cores)) * 20.0, 1)
        delta += cpu_bonus
        reasons.append(f"cpu_headroom=+{cpu_bonus}")
    if free_gb is not None:
        ram_bonus = round(min(25.0, free_gb / 4.0), 1)
        delta += ram_bonus
        reasons.append(f"ram_headroom=+{ram_bonus}({free_gb:.1f}GB)")
        if norm_type in _HIGH_RAM_TASKS and free_gb >= 16.0:
            delta += 10.0
            reasons.append("high_ram_bonus=+10")
    if latency_ms is not None and latency_ms > 0.0:
        lat_pen = round(min(10.0, latency_ms / 200.0), 1)
        if lat_pen > 0.0:
            delta -= lat_pen
            reasons.append(f"latency=-{lat_pen}({latency_ms:.0f}ms)")
    has_gpu = bool(gpu_low) and gpu_low not in {"none", "n/a", "unknown"}
    if has_gpu and norm_type in _GPU_TASKS:
        gpu_matched = (
            any(tok in gpu_low for tok in _CUDA_GPU_MARKERS)
            if norm_type == "cuda"
            else True
        )
        if gpu_matched:
            delta += 20.0
            reasons.append(f"live_gpu={gpu_str[:40]}")
    return delta, reasons, summary


def _score_physical_node(
    node: FleetNode,
    *,
    norm_type: str,
    req_tags: set[str],
    desired_tags: set[str],
    profile_roles: Tuple[str, ...],
    anchor_low: str,
    prefer_local: bool,
    offload: bool,
    include_offline: bool,
    live: Optional[Mapping[str, Any]],
    transport: Optional[str] = None,
) -> Tuple[Optional[Dict[str, Any]], bool, bool]:
    """Score one physical node; returns `(candidate_or_None, was_excluded_offline, was_excluded_unsupported)`."""
    node_tags = {t.lower() for t in node.hardware_tags}
    if req_tags and not req_tags.issubset(node_tags):
        return None, False, False
    if live is not None and live.get("reachable") is False and not include_offline:
        return None, True, False
    tr_ok = node_supports_transport(live, transport)
    if tr_ok is False and not include_offline:
        return None, False, True

    is_anchor = node.is_local or node.role.lower() == "anchor" or (bool(anchor_low) and node.alias.lower() == anchor_low)
    score = 0.0
    reasons: List[str] = []
    matched = sorted(desired_tags & node_tags)
    if matched:
        score += 30.0 * len(matched)
        reasons.append(f"hardware_tags={','.join(matched)}")
    if node.role.lower() in profile_roles:
        score += 20.0
        reasons.append(f"role={node.role}")

    if norm_type in _ANCHOR_PINNED_TASKS:
        if is_anchor:
            score += 50.0
            reasons.append("anchor_pinned")
    elif prefer_local and is_anchor:
        score += 15.0
        reasons.append("prefer_local")
    elif not prefer_local and not is_anchor and norm_type not in _VIRTUAL_ONLY_TASKS:
        if offload:
            score += 40.0
            reasons.append("offload_prefer_remote")
        elif norm_type in _REMOTE_HEAVY_TASKS:
            score += 15.0
            reasons.append("offload_prefer_remote")
        elif norm_type in _GPU_TASKS:
            score += 5.0
            reasons.append("offload_worker")

    if norm_type in _VIRTUAL_ONLY_TASKS and score <= 0:
        return None, False, False

    telemetry: Optional[Dict[str, Any]] = None
    if live is not None:
        t_delta, t_reasons, telemetry = _score_live_node_telemetry(live, norm_type)
        score += t_delta
        reasons.extend(t_reasons)
    if tr_ok is False:
        score -= 45.0
        reasons.append(f"unsupported_transport={str(transport).strip().lower()}")

    if score <= 0 and desired_tags and not (live is not None and include_offline):
        return None, False, False
    return {
        "target": node.alias,
        "surface": "ring3_local" if node.is_local else "ring3_ssh",
        "kind": "physical",
        "role": node.role,
        "score": round(score, 1),
        "reasons": reasons or ["fallback_physical"],
        "telemetry": telemetry,
    }, False, False


def _score_virtual_target(
    vt: VirtualTarget,
    *,
    norm_type: str,
    req_tags: set[str],
    desired_tags: set[str],
    profile_roles: Tuple[str, ...],
) -> Optional[Dict[str, Any]]:
    """Score one declarative virtual target (Ring 4 cloud/storage/compute)."""
    vt_caps = {c.lower() for c in vt.capabilities} | {vt.kind.lower(), vt.surface.lower()}
    if req_tags and not req_tags.issubset(vt_caps):
        return None
    score = 0.0
    reasons: List[str] = []
    matched = sorted(desired_tags & vt_caps)
    if matched:
        score += 25.0 * len(matched)
        reasons.append(f"capabilities={','.join(matched)}")
    if vt.kind.lower() in profile_roles:
        score += 20.0
        reasons.append(f"kind={vt.kind}")
    if norm_type and norm_type in vt.target_id.lower():
        score += 15.0
        reasons.append(f"target_match={vt.target_id}")
    if score <= 0:
        return None
    return {
        "target": vt.target_id,
        "surface": vt.surface or vt.kind,
        "kind": f"virtual:{vt.kind}",
        "role": vt.kind,
        "score": round(score, 1),
        "reasons": reasons,
        "telemetry": None,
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
    nodes_snapshot: Optional[Dict[str, Any]] = None,
    snapshot_path: Optional[Union[str, Path]] = None,
    exclude_nodes: Union[str, Sequence[str]] = (),
    include_offline: bool = False,
    offload: bool = False,
    transport: Optional[str] = None,
) -> Dict[str, Any]:
    """Match a task type & capability tags across physical Ring 3 nodes and virtual targets with live telemetry."""
    eff_manifest = manifest or load_manifest(
        manifest_path, policy=policy, workspace_root=workspace_root, missing_ok=True
    )
    norm_type = (task_type or "").strip().lower()
    req_tags = {t.strip().lower() for t in required_tags if t and t.strip()}
    raw_excludes = [exclude_nodes] if isinstance(exclude_nodes, str) else list(exclude_nodes or ())
    exclude_set = {
        tok.strip().lower()
        for item in raw_excludes
        if item is not None
        for tok in str(item).split(",")
        if tok.strip()
    }
    profile_tags, profile_roles = _TASK_ROUTING_PROFILES.get(norm_type, ((norm_type,), ()))
    desired_tags = set(profile_tags) | req_tags

    snapshot, _explicit_snap = _load_nodes_snapshot(nodes_snapshot, snapshot_path)
    raw_nodes = snapshot.get("nodes") if isinstance(snapshot, dict) else None
    live_by_alias = {
        str(entry["alias"]).strip().lower(): entry
        for entry in (raw_nodes if isinstance(raw_nodes, list) else ())
        if isinstance(entry, dict) and str(entry.get("alias") or "").strip()
    }

    candidates: List[Dict[str, Any]] = []
    excluded_offline: List[str] = []
    excluded_unsupported: List[str] = []
    matched_live = False
    anchor_low = (eff_manifest.anchor or "").strip().lower()

    for node in eff_manifest.enabled_nodes():
        if node.alias.lower() in exclude_set:
            continue
        live = live_by_alias.get(node.alias.lower())
        if live is not None:
            matched_live = True
        cand, was_offline, was_unsupported = _score_physical_node(
            node, norm_type=norm_type, req_tags=req_tags, desired_tags=desired_tags,
            profile_roles=profile_roles, anchor_low=anchor_low, prefer_local=prefer_local,
            offload=offload, include_offline=include_offline, live=live, transport=transport,
        )
        if was_offline:
            excluded_offline.append(node.alias)
        elif was_unsupported:
            excluded_unsupported.append(node.alias)
        elif cand is not None:
            candidates.append(cand)

    for vt in eff_manifest.enabled_virtual_targets():
        if vt.target_id.lower() in exclude_set:
            continue
        v_cand = _score_virtual_target(
            vt, norm_type=norm_type, req_tags=req_tags, desired_tags=desired_tags, profile_roles=profile_roles
        )
        if v_cand is not None:
            candidates.append(v_cand)

    candidates.sort(key=lambda c: (-float(c["score"]), c["kind"] != "physical", c["target"]))
    return {
        "ok": bool(candidates),
        "task_type": norm_type,
        "required_tags": sorted(req_tags),
        "offload": bool(offload),
        "exclude_nodes": sorted(exclude_set),
        "excluded_offline": excluded_offline,
        "excluded_unsupported": excluded_unsupported,
        "transport": str(transport).strip().lower() if transport else None,
        "live_telemetry_used": matched_live,
        "snapshot_age_s": _compute_snapshot_age_s(snapshot) if matched_live else None,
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
    ws = Path(workspace_root).resolve() if workspace_root is not None else safe_cwd().resolve()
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
