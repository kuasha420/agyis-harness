# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Parallel ControlMaster SSH Fleet Status & Atomic Watchtower Snapshot (v2.2 Ring 3).

Collects reachability, CPU/RAM/GPU/disk, `agy remote-control` daemon state,
active LS count, git branch/dirty state across configured repo roots, plus
local `agy usage --json` summary and declarative virtual targets.
Writes an atomic `fleet_nodes.json` snapshot under state dir for Watchtower UI.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import re
import shlex
import subprocess
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Union

from harness.fleet.board_client import resolve_nodes_snapshot_path
from harness.fleet.capabilities import (
    build_capability_probe_snippet,
    derive_supported_transports,
    parse_capability_probe_lines,
)
from harness.fleet.manifest import FleetManifest, FleetNode, load_manifest
from harness.fleet.quota import QuotaGateResult, UsageRunner, evaluate_quota_gate
from harness.fleet.win_probes import (
    build_win_node_probe_command,
    is_windows_node,
    looks_like_windows_shell_error,
    run_local_shell,
)
from harness.policy.loader import load_policy_safe
from harness.policy.models import AgyisPolicy
from harness.remote.runner import RemoteRunner
from harness.utils.macos_probes import (
    MACOS_DAEMON_ACTIVE_SH,
    MACOS_LS_COUNT_SH,
    build_macos_ram_probe_sh,
)
from harness.utils.state import atomic_write_json, utc_now_iso

LocalProbeRunner = Callable[[str, float], subprocess.CompletedProcess[str]]
MAX_STATUS_WORKERS = 8
MAX_PROBED_REPO_ROOTS = 5
_VERSION_TOKEN_RE = re.compile(r"(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)")


def _build_gpu_probe_snippet() -> str:
    """Build a bounded (<=0.6s/tier), POSIX-sh GPU probe (NVIDIA -> ROCm -> lspci -> sysfs DRM)."""
    rocm_awk = (
        r"""awk -F',' '"""
        r"""$1 ~ /^card[0-9]+$/ {v=$2; gsub(/^[ \t]+|[ \t\r]+$/,"",v); if(v!="" && v!="N/A"){print v; exit}} """
        r"""/Card [Ss]eries:/ {sub(/^.*Card [Ss]eries:[ \t]*/,""); gsub(/^[ \t]+|[ \t\r]+$/,""); if($0!="" && $0!="N/A"){print; exit}}'"""
    )
    lspci_awk = (
        r"""awk '{"""
        r"""if(tolower($0) !~ /vga|3d|display/) next; """
        r"""if(++n>2) exit; """
        r"""sub(/^[^ ]+[ \t]+[^:]+:[ \t]*/,""); """
        r"""gsub(/[ \t]*\((rev|prog-if) [^)]+\)/,""); """
        r"""sub(/^Advanced Micro Devices, Inc\. \[AMD\/ATI\][ \t]*/,"AMD "); """
        r"""sub(/^Advanced Micro Devices, Inc\. \[AMD\][ \t]*/,"AMD "); """
        r"""sub(/^NVIDIA Corporation[ \t]*/,"NVIDIA "); """
        r"""sub(/^Intel Corporation[ \t]*/,"Intel "); """
        r"""gsub(/[ \t\r]+/," "); sub(/^ /,""); sub(/ $/,""); """
        r"""if($0!="") out=(out ? out " + " : "") $0} """
        r"""END {if(out!="") print substr(out,1,120)}'"""
    )
    return "; ".join(
        [
            'GPU_OUT=""',
            (
                "if [ -c /dev/nvidia0 ] && [ -e /dev/nvidiactl ] && command -v nvidia-smi >/dev/null 2>&1; then "
                "if command -v timeout >/dev/null 2>&1; then "
                "GPU_OUT=$(timeout 0.4s nvidia-smi --query-gpu=name,memory.used,memory.total --format=csv,noheader 2>/dev/null | head -n 1); "
                "else GPU_OUT=$(nvidia-smi --query-gpu=name,memory.used,memory.total --format=csv,noheader 2>/dev/null | head -n 1); fi; fi"
            ),
            (
                'if [ -z "$GPU_OUT" ] && command -v rocm-smi >/dev/null 2>&1; then '
                "GPU_OUT=$(if command -v timeout >/dev/null 2>&1; then "
                "timeout 0.4s rocm-smi --showproductname --csv 2>/dev/null; "
                "else rocm-smi --showproductname --csv 2>/dev/null; fi | "
                f"{rocm_awk}); fi"
            ),
            (
                'if [ -z "$GPU_OUT" ] && command -v lspci >/dev/null 2>&1; then '
                "GPU_OUT=$(if command -v timeout >/dev/null 2>&1; then "
                "timeout 0.6s lspci 2>/dev/null; "
                "else lspci 2>/dev/null; fi | "
                f"{lspci_awk}); fi"
            ),
            (
                'if [ -z "$GPU_OUT" ] && [ -d /sys/class/drm ]; then '
                "for _c in 0 1 2 3 4 5 6 7; do "
                '_vf="/sys/class/drm/card$_c/device/vendor"; '
                '[ -r "$_vf" ] || continue; '
                'read -r _vid < "$_vf" 2>/dev/null || continue; '
                '_df="/sys/class/drm/card$_c/device/device"; _did=""; '
                '[ -r "$_df" ] && read -r _did < "$_df" 2>/dev/null; '
                'case "$_vid" in 0x1002|0x1002*) _vn=AMD;; 0x10de|0x10DE*) _vn=NVIDIA;; 0x8086|0x8086*) _vn=Intel;; *) _vn="$_vid";; esac; '
                'GPU_OUT="${_vn}${_did:+ DRM $_did}"; break; done; fi'
            ),
            (
                'if [ -z "$GPU_OUT" ] && command -v ioreg >/dev/null 2>&1; then '
                'GPU_OUT=$(ioreg -r -d 1 -c AGXAccelerator 2>/dev/null | '
                r"""awk -F'"' '/"model" =/{m=$4} /"gpu-core-count" =/{sub(/^.*= */,""); c=$1+0} END{if(m!="") print (c>0 ? m " (" c "-core GPU)" : m)}'); fi"""
            ),
            (
                'if [ -z "$GPU_OUT" ] && command -v system_profiler >/dev/null 2>&1; then '
                'GPU_OUT=$(system_profiler SPDisplaysDataType 2>/dev/null | '
                r"""awk -F': ' '/Chipset Model:/{v=$2; gsub(/^[ \t]+|[ \t\r]+$/,"",v); if(v!=""){print v; exit}}'); fi"""
            ),
            r"""[ -n "$GPU_OUT" ] && GPU_OUT=$(printf '%s\n' "$GPU_OUT" | awk '{gsub(/[\r\n\t ]+/," "); sub(/^ /,""); sub(/ $/,""); if($0!="") out=(out ? out " " : "") $0} END{print substr(out,1,120)}')""",
            'echo "GPU=${GPU_OUT:-none}"',
        ]
    )


def build_node_probe_command(repo_roots: Sequence[str] = ()) -> str:
    """Build a compact POSIX shell command emitting KEY=VALUE host telemetry lines."""
    parts: List[str] = [
        "set +e",
        "read -r _h < /proc/sys/kernel/hostname 2>/dev/null || _h=$(hostname 2>/dev/null || uname -n); echo HOST=$_h",
        "echo OS=$(uname -s 2>/dev/null || echo unknown)",
        "echo ARCH=$(uname -m 2>/dev/null || echo unknown)",
        "echo CPU_CORES=$(nproc 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 0)",
        "read -r _la _ < /proc/loadavg 2>/dev/null || _la=$(sysctl -n vm.loadavg 2>/dev/null | awk '{print $2}'); [ -z \"$_la\" ] && _la=$(uptime 2>/dev/null | awk -F'load averages?:' '{print $2}' | awk -F'[ ,]+' '{for(i=1;i<=NF;i++) if($i!=\"\"){print $i; exit}}'); echo LOADAVG=$_la",
        (
            "if command -v free >/dev/null 2>&1; then "
            "free -m 2>/dev/null | awk '/^Mem:/ {print \"MEM=\"$3\"/\"$2; f=1} END{if(!f) print \"MEM=unknown\"}'; "
            "elif command -v vm_stat >/dev/null 2>&1 && command -v sysctl >/dev/null 2>&1; then "
            f"{build_macos_ram_probe_sh(fallback_unknown=True)}; "
            "else echo MEM=unknown; fi"
        ),
        "df -h / 2>/dev/null | awk 'NR==2 {print \"DISK=\"$3\"/\"$2\" (\"$5\")\"; f=1} END{if(!f) print \"DISK=unknown\"}'",
        _build_gpu_probe_snippet(),
        (
            "if systemctl --user is-active agy-remote-control >/dev/null 2>&1 "
            "|| systemctl --user is-active antigravity-cli-daemon >/dev/null 2>&1 "
            f"|| {MACOS_DAEMON_ACTIVE_SH} "
            "|| pgrep -f '[a]gy remote-control' >/dev/null 2>&1; "
            "then echo RC_DAEMON=active; else echo RC_DAEMON=inactive; fi"
        ),
        f"{MACOS_LS_COUNT_SH}; echo LS_COUNT=${{LS_VAL:-0}}",
        build_capability_probe_snippet(),
        (
            '_AGYIS=""; '
            'if command -v agyis >/dev/null 2>&1; then _AGYIS=$(command -v agyis); '
            'else for _p in "$HOME/.local/bin/agyis" "/opt/homebrew/bin/agyis" "/usr/local/bin/agyis"; do '
            '[ -f "$_p" ] && [ -x "$_p" ] && _AGYIS="$_p" && break; done; fi; '
            'if [ -n "$_AGYIS" ]; then '
            '_AGV=$(if command -v timeout >/dev/null 2>&1; then timeout 2 "$_AGYIS" --version 2>&1; '
            'else "$_AGYIS" --version 2>&1; fi | head -n 1); '
            '_AGV=$(printf "%s" "$_AGV" | tr -d "\\r\\n" | cut -c1-80); '
            'printf "AGYIS_CLI=%s\\n" "${_AGV:-available}"; '
            'else printf "AGYIS_CLI=missing\\n"; fi'
        ),
    ]
    for root in list(repo_roots)[:MAX_PROBED_REPO_ROOTS]:
        if root == "~":
            q_root = '"$HOME"'
        elif root.startswith("~/"):
            rest = root[2:]
            q_root = f'"$HOME"/{shlex.quote(rest)}' if rest else '"$HOME"'
        else:
            q_root = shlex.quote(root)
        parts.append(
            f"if [ -d {q_root}/.git ] || [ -f {q_root}/.git ]; then "
            f"BR=$(git -C {q_root} rev-parse --abbrev-ref HEAD 2>/dev/null || echo detached); "
            f"HD=$(git -C {q_root} rev-parse --short HEAD 2>/dev/null || echo none); "
            f"DR=$(git -C {q_root} status --porcelain 2>/dev/null | wc -l | tr -d ' '); "
            f"echo GIT={q_root}\\|\"$BR\"\\|\"$HD\"\\|\"$DR\"; "
            f"else echo GIT={q_root}\\|missing\\|none\\|0; fi"
        )
    parts.append("true")
    return "; ".join(parts)


def parse_node_probe_output(raw_stdout: str) -> Dict[str, Any]:
    """Parse KEY=VALUE probe lines into normalized hardware, daemon, and git status fields."""
    info: Dict[str, Any] = {
        "hostname": "",
        "os_name": "",
        "arch": "",
        "cpu_cores": 0,
        "cpu_load": "",
        "ram_used_mb": None,
        "ram_total_mb": None,
        "gpu": "none",
        "disk_root": "unknown",
        "remote_control_daemon": "unknown",
        "active_ls_count": 0,
        "agyis_cli_available": False,
        "agyis_cli_version": None,
        "git_repos": [],
    }
    for raw_line in (raw_stdout or "").splitlines():
        line = raw_line.strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip().upper()
        val = val.strip()
        if key == "HOST":
            info["hostname"] = val
        elif key == "OS":
            info["os_name"] = "" if val.lower() in {"", "unknown"} else val.lower()
        elif key == "ARCH":
            info["arch"] = "" if val.lower() in {"", "unknown"} else val.lower()
        elif key == "CPU_CORES":
            info["cpu_cores"] = int(val) if val.isdigit() else 0
        elif key == "LOADAVG":
            info["cpu_load"] = val
        elif key == "MEM" and "/" in val:
            used_s, total_s = val.split("/", 1)
            if used_s.strip().isdigit() and total_s.strip().isdigit():
                info["ram_used_mb"] = int(used_s.strip())
                info["ram_total_mb"] = int(total_s.strip())
        elif key == "DISK":
            info["disk_root"] = val or "unknown"
        elif key == "GPU":
            clean_gpu = " ".join(val.split())[:120]
            info["gpu"] = clean_gpu or "none"
        elif key == "RC_DAEMON":
            info["remote_control_daemon"] = val or "unknown"
        elif key == "LS_COUNT":
            info["active_ls_count"] = int(val) if val.isdigit() else 0
        elif key == "AGYIS_CLI":
            low = val.lower()
            if val and low not in {"missing", "none", "false", "0"}:
                info["agyis_cli_available"] = True
                ver_match = _VERSION_TOKEN_RE.search(val)
                info["agyis_cli_version"] = (
                    ver_match.group(1) if ver_match else (None if low == "available" else val[:40])
                )
        elif key == "GIT":
            parts = val.split("|")
            if len(parts) >= 4:
                dirty_cnt = int(parts[3]) if parts[3].isdigit() else 0
                info["git_repos"].append(
                    {
                        "path": parts[0].strip("'\""),
                        "branch": parts[1],
                        "head": parts[2],
                        "dirty_count": dirty_cnt,
                        "dirty": dirty_cnt > 0,
                    }
                )
    cap_info = parse_capability_probe_lines(raw_stdout or "")
    info["agy_cli_available"] = bool(cap_info["agy_cli_available"])
    info["agy_cli_version"] = cap_info["agy_cli_version"]
    info["agentapi_available"] = bool(cap_info["agentapi_available"])
    info["supported_transports"] = derive_supported_transports(
        agy_cli_available=info["agy_cli_available"],
        agentapi_available=info["agentapi_available"],
        active_ls_count=int(info["active_ls_count"] or 0),
    )
    return info


def _default_local_probe(cmd: str, timeout: float, *, is_windows: bool = False) -> subprocess.CompletedProcess[str]:
    return run_local_shell(cmd, is_windows=is_windows, timeout=timeout)


def _exec_probe_command(
    node: FleetNode,
    probe_cmd: str,
    *,
    is_win: bool,
    runner: Optional[RemoteRunner],
    local_runner: Optional[LocalProbeRunner],
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    if node.is_local:
        if local_runner is not None:
            return local_runner(probe_cmd, timeout)
        return _default_local_probe(probe_cmd, timeout, is_windows=is_win)
    eff_runner = runner or RemoteRunner(default_timeout=max(1, int(timeout)))
    return eff_runner.run(
        target=node.ssh_host,
        remote_cmd=probe_cmd,
        port=node.ssh_port,
        timeout=max(1, int(timeout)),
        capture_output=True,
        text=True,
    )


def probe_node_status(
    node: FleetNode,
    *,
    runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalProbeRunner] = None,
    timeout: float = 8.0,
) -> Dict[str, Any]:
    """Probe a single physical node (local or SSH ControlMaster) with bounded timeout."""
    t0 = time.perf_counter()
    win_node = is_windows_node(node)
    probe_cmd = (
        build_win_node_probe_command(node.repo_roots)
        if win_node
        else build_node_probe_command(node.repo_roots)
    )
    base: Dict[str, Any] = {
        "alias": node.alias,
        "ssh_host": node.ssh_host,
        "role": node.role,
        "hardware_tags": list(node.hardware_tags),
        "is_local": node.is_local,
        "enabled": node.enabled,
        "reachable": False,
        "latency_ms": 0.0,
        "error": None,
    }

    try:
        proc = _exec_probe_command(
            node,
            probe_cmd,
            is_win=win_node,
            runner=runner,
            local_runner=local_runner,
            timeout=timeout,
        )
        # Automatic one-shot fallback when an untagged Windows OpenSSH host rejects POSIX sh.
        if (
            not win_node
            and proc.returncode != 0
            and looks_like_windows_shell_error(proc.stderr or "", proc.stdout or "")
        ):
            win_probe_cmd = build_win_node_probe_command(node.repo_roots)
            proc = _exec_probe_command(
                node,
                win_probe_cmd,
                is_win=True,
                runner=runner,
                local_runner=local_runner,
                timeout=timeout,
            )
    except (OSError, subprocess.SubprocessError) as exc:
        base["latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
        base["error"] = str(exc)
        return base

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    base["latency_ms"] = latency_ms
    if proc.returncode != 0:
        base["error"] = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:240]
        return base

    parsed = parse_node_probe_output(proc.stdout or "")
    base["reachable"] = True
    base.update(parsed)
    return base


def write_fleet_nodes_snapshot(
    snapshot: Dict[str, Any],
    *,
    snapshot_path: Optional[Union[str, Path]] = None,
) -> Path:
    """Atomically persist `fleet_nodes.json` at the canonical fleet data path (preserving real snapshots over synthetic fallbacks)."""
    target = resolve_nodes_snapshot_path(snapshot_path, for_write=True)
    if snapshot.get("synthetic_manifest") and target.is_file():
        try:
            existing = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            existing = None
        if (
            isinstance(existing, dict)
            and not existing.get("synthetic_manifest")
            and isinstance(existing.get("nodes"), list)
            and len(existing["nodes"]) >= 1
        ):
            return target
    atomic_write_json(target, snapshot, indent=2, trailing_newline=True)
    return target


def _fail_open_quota_result(policy: AgyisPolicy, exc: Exception) -> QuotaGateResult:
    """Build a fail-open QuotaGateResult so unexpected quota errors never discard node telemetry."""
    warn = f"quota gate exception ({exc}); failing open."
    return QuotaGateResult(
        decision="allow",
        allowed=True,
        remaining_pct=None,
        soft_warn_pct=float(policy.fleet.quota_soft_warn_pct),
        hard_floor_pct=float(policy.fleet.quota_hard_floor_pct),
        requested_effort=None,
        recommended_effort=None,
        downgraded=False,
        forced=False,
        fail_open=True,
        pools=[],
        warnings=[warn],
        reason=warn,
    )


def collect_fleet_status(
    *,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    policy: Optional[AgyisPolicy] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalProbeRunner] = None,
    usage_runner: Optional[UsageRunner] = None,
    include_cloud: bool = False,
    cloud_status_provider: Optional[Callable[[], Dict[str, Any]]] = None,
    timeout: float = 8.0,
    write_snapshot: bool = True,
    snapshot_path: Optional[Union[str, Path]] = None,
    refresh_quota: bool = False,
) -> Dict[str, Any]:
    """Run parallel ControlMaster SSH probes + concurrent quota gate and persist `fleet_nodes.json`."""
    eff_policy = policy if policy is not None else load_policy_safe(workspace_root=workspace_root)
    eff_manifest = manifest or load_manifest(
        manifest_path,
        policy=eff_policy,
        workspace_root=workspace_root,
        missing_ok=True,
    )
    nodes = eff_manifest.enabled_nodes()
    eff_runner = runner or RemoteRunner(default_timeout=max(1, int(timeout)))

    results_by_alias: Dict[str, Dict[str, Any]] = {}
    if nodes:
        workers = min(MAX_STATUS_WORKERS, max(2, len(nodes) + 1))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            quota_fut = pool.submit(
                evaluate_quota_gate,
                policy=eff_policy,
                runner=usage_runner,
                refresh=refresh_quota,
            )
            fut_map = {
                pool.submit(
                    probe_node_status,
                    node,
                    runner=eff_runner,
                    local_runner=local_runner,
                    timeout=timeout,
                ): node.alias
                for node in nodes
            }
            for fut in as_completed(fut_map):
                alias = fut_map[fut]
                try:
                    results_by_alias[alias] = fut.result()
                except Exception as exc:  # noqa: BLE001 — fail-open per-node isolation
                    results_by_alias[alias] = {
                        "alias": alias,
                        "reachable": False,
                        "error": f"probe exception: {exc}",
                    }
            try:
                quota_res = quota_fut.result()
            except Exception as exc:  # noqa: BLE001 — fail-open quota isolation preserves node probes
                quota_res = _fail_open_quota_result(eff_policy, exc)
    else:
        try:
            quota_res = evaluate_quota_gate(policy=eff_policy, runner=usage_runner, refresh=refresh_quota)
        except Exception as exc:  # noqa: BLE001 — fail-open quota isolation
            quota_res = _fail_open_quota_result(eff_policy, exc)

    ordered_nodes = [results_by_alias[n.alias] for n in nodes if n.alias in results_by_alias]

    cloud_info: Optional[Dict[str, Any]] = None
    if include_cloud:
        if cloud_status_provider is not None:
            cloud_info = cloud_status_provider()
        else:
            from harness.fleet.cloud import get_cloud_status

            cloud_info = get_cloud_status(repo_root=workspace_root, policy=eff_policy)

    reachable_count = sum(1 for n in ordered_nodes if n.get("reachable"))
    snapshot: Dict[str, Any] = {
        "schema_version": "fleet.nodes.v1",
        "generated_at": utc_now_iso(strip_microseconds=True),
        "anchor": eff_manifest.anchor,
        "synthetic_manifest": bool(eff_manifest.is_synthetic),
        "summary": {
            "total_nodes": len(ordered_nodes),
            "reachable_nodes": reachable_count,
            "unreachable_nodes": len(ordered_nodes) - reachable_count,
            "virtual_targets_enabled": len(eff_manifest.enabled_virtual_targets()),
        },
        "nodes": ordered_nodes,
        "virtual_targets": [vt.to_dict() for vt in eff_manifest.virtual_targets],
        "quota": quota_res.to_dict(),
    }
    if cloud_info is not None:
        snapshot["cloud"] = cloud_info

    persisted_path: Optional[Path] = None
    if write_snapshot:
        try:
            persisted_path = write_fleet_nodes_snapshot(snapshot, snapshot_path=snapshot_path)
        except OSError:
            persisted_path = None
    snapshot["snapshot_path"] = str(persisted_path) if persisted_path else None
    return snapshot


__all__ = [
    "LocalProbeRunner",
    "build_node_probe_command",
    "collect_fleet_status",
    "parse_node_probe_output",
    "probe_node_status",
    "write_fleet_nodes_snapshot",
]
