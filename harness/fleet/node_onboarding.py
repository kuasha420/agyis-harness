# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Standalone Automated Fleet Node Onboarding, Discovery & Non-Destructive CRUD.

Pure-stdlib leaf above ``manifest``, ``status``, and ``capabilities``. Never reads private
key files, never mutates remote hosts automatically, and writes manifests with mode 0600.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import glob
import json
from pathlib import Path
import re
import shlex
import subprocess
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, Union

from harness.fleet.manifest import (
    LOCAL_NODE_ALIASES, MANIFEST_SCHEMA_VERSION, VALID_NODE_ROLES, FleetManifest, FleetManifestError, FleetNode,
    _ALIAS_RE, default_virtual_targets, load_manifest, parse_node_spec, resolve_manifest_path, save_manifest,
)
from harness.fleet.status import LocalProbeRunner, collect_fleet_status, probe_node_status
from harness.fleet.win_probes import (
    WINDOWS_NODE_TAGS,
    build_win_repo_discovery_command,
    is_windows_node,
    run_local_shell,
)
from harness.remote.runner import RemoteRunner
from harness.telemetry.config import resolve_machine_id

GIT_FORGE_HOSTS = frozenset({
    "github.com", "gitlab.com", "bitbucket.org",
    "ssh.dev.azure.com", "codeberg.org", "source.developers.google.com",
    "aur.archlinux.org",
})
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
REPO_SCAN_ROOTS = ("~/Dev", "~/dev", "~/Projects", "~/projects", "~/src", "~/Code")
_RAM_BUCKETS_GB = (4, 8, 16, 24, 32, 48, 64, 96, 128, 192, 256, 512)
_HANDHELD_TOKENS = ("steam", "deck", "steamos", "jupiter", "galileo", "vangogh", "van gogh")
_CUDA_TOKENS = ("nvidia", "cuda", "geforce", "rtx", "gtx", "quadro", "tesla")
_ROCM_TOKENS = ("rocm", "radeon", "amd")
_VULKAN_TOKENS = ("vulkan", "radv", "vangogh", "van gogh", "steam", "mesa")
_APPLE_TOKENS = ("apple", "metal", "m1", "m2", "m3", "m4")
_BRACKETED_IPV6_RE = re.compile(r"^\[([^\]]+)\](?::(\d+))?$")
_UNSAFE_HOST_RE = re.compile(r"[\s\x00-\x1f\x7f]")
MAX_INCLUDE_FILES = 64
TailscaleRunner = Callable[[List[str], float], subprocess.CompletedProcess[str]]


def _sanitize_alias(raw: str, fallback: str = "node") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_.-]+", "-", (raw or "").strip()).strip(".-_") or fallback
    cleaned = (f"n-{cleaned}" if not cleaned[0].isalnum() else cleaned)[:64]
    return cleaned if _ALIAS_RE.match(cleaned) else fallback


def _split_ssh_directive(line: str) -> Tuple[str, str]:
    s = line.strip()
    if not s or s.startswith("#"):
        return "", ""
    parts = re.split(r"(?:\s*=\s*|\s+)", s, maxsplit=1)
    val = parts[1].strip() if len(parts) > 1 else ""
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        val = val[1:-1].strip()
    return parts[0].strip().lower(), val


def _parse_port_int(raw: str) -> Optional[int]:
    txt = (raw or "").strip()
    return int(txt) if (txt.isdigit() and 1 <= int(txt) <= 65535) else None


def _clean_host_token(raw: str) -> str:
    s = (raw or "").strip()
    return s[1:-1].strip() if (len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"')) else s


def _finalize_ssh_block(
    patterns: List[str], attrs: Dict[str, Any], *,
    include_forges: bool, seen: Set[str], out: List[Dict[str, Any]],
) -> None:
    hostname = _clean_host_token(str(attrs.get("hostname") or ""))
    if hostname and (hostname.startswith("-") or _UNSAFE_HOST_RE.search(hostname)):
        return
    for raw_pat in patterns:
        pat = _clean_host_token(raw_pat)
        if not pat or any(ch in pat for ch in ("*", "?", "!")) or pat.startswith("-") or _UNSAFE_HOST_RE.search(pat):
            continue
        low_pat, low_host = pat.lower(), (hostname or pat).lower()
        if low_pat in LOCAL_HOSTS or low_host in LOCAL_HOSTS:
            continue
        if not include_forges and (low_pat in GIT_FORGE_HOSTS or low_host in GIT_FORGE_HOSTS):
            continue
        alias = _sanitize_alias(pat)
        if low_pat in seen or alias.lower() in seen:
            continue
        seen.update((low_pat, alias.lower()))
        out.append({
            "alias": alias, "ssh_host": pat, "hostname": hostname or pat,
            "user": _clean_host_token(str(attrs.get("user") or "")), "port": attrs.get("port"),
            "has_identity_file": bool(attrs.get("has_identity_file")), "source": "ssh_config",
        })


def _walk_ssh_config_file(
    cfg_path: Path, base_dir: Path, *,
    include_forges: bool, visited: Set[Path], seen: Set[str], out: List[Dict[str, Any]],
) -> None:
    if len(visited) >= MAX_INCLUDE_FILES:
        return
    try:
        resolved = cfg_path.resolve()
    except OSError:
        return
    if resolved in visited or not resolved.is_file():
        return
    visited.add(resolved)
    try:
        content = resolved.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return

    def _toks(val: str) -> List[str]:
        if not val:
            return []
        try:
            return shlex.split(val)
        except ValueError:
            return [_clean_host_token(t) for t in val.split() if _clean_host_token(t)]

    cur_patterns: List[str] = []
    cur_attrs: Dict[str, Any] = {}
    in_match = False
    for raw_line in content.splitlines():
        key, val = _split_ssh_directive(raw_line)
        if not key:
            continue
        if key == "include":
            for token in _toks(val):
                exp = str(Path(_clean_host_token(token)).expanduser())
                exp = exp if Path(exp).is_absolute() else str(base_dir / exp)
                for match in sorted(glob.glob(exp)):
                    if len(visited) >= MAX_INCLUDE_FILES:
                        break
                    _walk_ssh_config_file(Path(match), base_dir, include_forges=include_forges, visited=visited, seen=seen, out=out)
        elif key == "host":
            _finalize_ssh_block(cur_patterns, cur_attrs, include_forges=include_forges, seen=seen, out=out)
            cur_patterns, cur_attrs, in_match = _toks(val), {}, False
        elif key == "match":
            _finalize_ssh_block(cur_patterns, cur_attrs, include_forges=include_forges, seen=seen, out=out)
            cur_patterns, cur_attrs, in_match = [], {}, True
        elif not in_match and cur_patterns:
            if key == "hostname":
                cur_attrs["hostname"] = val
            elif key == "user":
                cur_attrs["user"] = val
            elif key == "port":
                cur_attrs["port"] = _parse_port_int(val)
            elif key == "identityfile":
                cur_attrs["has_identity_file"] = bool(val)  # Presence only; never read key files.
    _finalize_ssh_block(cur_patterns, cur_attrs, include_forges=include_forges, seen=seen, out=out)


def parse_ssh_config_hosts(
    ssh_config_path: Optional[Union[str, Path]] = None, *, include_forges: bool = False,
) -> List[Dict[str, Any]]:
    """Parse OpenSSH client config host entries without reading private key files."""
    cfg_path = Path(ssh_config_path).expanduser() if ssh_config_path else Path.home() / ".ssh" / "config"
    if not cfg_path.is_file():
        return []
    out: List[Dict[str, Any]] = []
    _walk_ssh_config_file(cfg_path, cfg_path.parent, include_forges=include_forges, visited=set(), seen=set(), out=out)
    return out


def discover_tailscale_peers(
    *, runner: Optional[TailscaleRunner] = None, timeout: float = 1.5,
) -> List[Dict[str, Any]]:
    """Optional fail-open Tailscale peer discovery via ``tailscale status --json``."""
    exec_fn = runner or (lambda c, t: subprocess.run(c, capture_output=True, text=True, timeout=t, check=False))
    try:
        proc = exec_fn(["tailscale", "status", "--json"], timeout)
    except (FileNotFoundError, OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return []
    try:
        payload = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        return []
    peers = payload.get("Peer") if isinstance(payload, dict) else None
    if not isinstance(peers, dict):
        return []
    out: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    for peer in peers.values():
        if not isinstance(peer, dict) or peer.get("Self") or not peer.get("Online"):
            continue
        dns_name = str(peer.get("DNSName") or "").strip().rstrip(".")
        host_name = str(peer.get("HostName") or "").strip()
        ips = peer.get("TailscaleIPs") if isinstance(peer.get("TailscaleIPs"), list) else []
        ssh_host = dns_name or (str(ips[0]).strip() if ips else "") or host_name
        if not ssh_host or ssh_host.lower() in LOCAL_HOSTS:
            continue
        alias = _sanitize_alias(host_name or (dns_name.split(".", 1)[0] if dns_name else ssh_host))
        if alias.lower() in seen:
            continue
        seen.add(alias.lower())
        out.append({"alias": alias, "ssh_host": ssh_host, "os_hint": str(peer.get("OS") or "").strip().lower(), "source": "tailscale"})
    return out


def discover_ssh_candidates(
    *, ssh_config_path: Optional[Union[str, Path]] = None, include_tailscale: bool = True,
    include_mdns: bool = True, include_forges: bool = False, manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None, tailscale_runner: Optional[TailscaleRunner] = None,
    mdns_runner: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """Merge SSH config hosts, deduplicated Tailscale peers, and mDNS candidates."""
    eff_manifest = manifest if manifest is not None else load_manifest(manifest_path, missing_ok=True)
    reg_aliases = {n.alias.lower() for n in eff_manifest.nodes} if eff_manifest else set()
    reg_hosts = {n.ssh_host.lower() for n in eff_manifest.nodes} if eff_manifest else set()
    local_ids: Set[str] = {n.alias.lower() for n in eff_manifest.nodes if n.is_local} if eff_manifest else set()
    if eff_manifest and eff_manifest.anchor:
        local_ids.add(eff_manifest.anchor.lower())
    mid = resolve_machine_id()
    if mid:
        local_ids.add(_sanitize_alias(mid).lower())
    candidates: List[Dict[str, Any]] = []
    seen_a: Set[str] = set()
    seen_h: Set[str] = set()
    for entry in parse_ssh_config_hosts(ssh_config_path, include_forges=include_forges):
        a_low, h_low = entry["alias"].lower(), entry["ssh_host"].lower()
        if a_low in local_ids or h_low in local_ids:
            continue
        entry["already_registered"] = a_low in reg_aliases or h_low in reg_hosts
        candidates.append(entry)
        seen_a.add(a_low)
        seen_h.add(h_low)
        if entry.get("hostname"):
            seen_h.add(str(entry["hostname"]).lower())
    if include_tailscale:
        for peer in discover_tailscale_peers(runner=tailscale_runner):
            a_low, h_low = peer["alias"].lower(), peer["ssh_host"].lower()
            if a_low in seen_a or h_low in seen_h or a_low in local_ids or h_low in local_ids:
                continue
            peer["already_registered"] = a_low in reg_aliases or h_low in reg_hosts
            candidates.append(peer)
            seen_a.add(a_low)
            seen_h.add(h_low)
    if include_mdns:
        from harness.fleet.node_discovery import discover_mdns_candidates
        for peer in discover_mdns_candidates(timeout_s=2.0, runner=mdns_runner):
            a_low, h_low = peer["alias"].lower(), peer["ssh_host"].lower()
            if a_low in seen_a or h_low in seen_h or a_low in local_ids or h_low in local_ids:
                continue
            peer["already_registered"] = a_low in reg_aliases or h_low in reg_hosts
            candidates.append(peer)
            seen_a.add(a_low)
            seen_h.add(h_low)
    return candidates


def parse_target_endpoint(
    raw_target: str, *, alias_override: Optional[str] = None, port_override: Optional[int] = None,
) -> Tuple[str, str, Optional[int], Optional[str], Tuple[str, ...]]:
    """Parse ``host``, ``user@host[:port]``, IPv6 ``[addr]:port``, or ``alias=ssh_host[:role[:tags]]``."""
    raw = (raw_target or "").strip()
    if not raw or _UNSAFE_HOST_RE.search(raw):
        raise FleetManifestError(f"Invalid target endpoint {raw_target!r}.")
    def _unsafe(host: str) -> bool:
        return (not host) or host.startswith("-") or bool(_UNSAFE_HOST_RE.search(host))

    role: Optional[str] = None
    tags: Tuple[str, ...] = ()
    port: Optional[int] = None
    if "=" in raw:
        spec = parse_node_spec(raw)
        alias, ssh_host, role, tags, port = spec.alias, spec.ssh_host, spec.role, spec.hardware_tags, spec.ssh_port
        if _unsafe(ssh_host):
            raise FleetManifestError(f"Invalid SSH host in target {raw_target!r}: {ssh_host!r}")
    else:
        if "@" in raw:
            user_part, host_part = raw.rsplit("@", 1)
            if not user_part or user_part.startswith("-"):
                raise FleetManifestError(f"Invalid user in target endpoint {raw_target!r}.")
        else:
            user_part, host_part = "", raw
        if _unsafe(host_part):
            raise FleetManifestError(f"Invalid target host {host_part!r}.")
        m_v6 = _BRACKETED_IPV6_RE.match(host_part)
        if m_v6:
            host_part = m_v6.group(1)
            if _unsafe(host_part):
                raise FleetManifestError(f"Invalid IPv6 host in target {raw_target!r}.")
            if m_v6.group(2) is not None:
                port = _parse_port_int(m_v6.group(2))
                if port is None:
                    raise FleetManifestError(f"Invalid SSH port in target {raw_target!r}: {m_v6.group(2)!r}")
        elif host_part.count(":") == 1:
            h_only, p_str = host_part.rsplit(":", 1)
            port = _parse_port_int(p_str)
            if port is None or _unsafe(h_only):
                raise FleetManifestError(f"Invalid host:port in target {raw_target!r}.")
            host_part = h_only
        ssh_host = f"{user_part}@{host_part}" if user_part else host_part
        if _unsafe(ssh_host):
            raise FleetManifestError(f"Invalid SSH host {ssh_host!r}.")
        is_ipv4 = bool(re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", host_part))
        is_ipv6 = host_part.count(":") >= 2
        alias = _sanitize_alias(host_part if (is_ipv4 or is_ipv6) else host_part.split(".", 1)[0])
    if alias_override:
        eff_alias = alias_override.strip()
        if not _ALIAS_RE.match(eff_alias):
            raise FleetManifestError(f"Invalid node alias {eff_alias!r}.")
        alias = eff_alias
    if port_override is not None:
        if not (1 <= int(port_override) <= 65535):
            raise FleetManifestError(f"Invalid SSH port {port_override!r}; expected 1..65535.")
        port = int(port_override)
    return alias, ssh_host, port, role, tags


def _ram_bucket_gb(ram_total_mb: Any) -> Optional[int]:
    if not isinstance(ram_total_mb, (int, float)) or ram_total_mb <= 0:
        return None
    gb = ram_total_mb / 1024.0
    nearest = min(_RAM_BUCKETS_GB, key=lambda b: abs(b - gb))
    return nearest if abs(nearest - gb) / max(nearest, 1) <= 0.20 else max(1, int(round(gb)))


def derive_hardware_tags(probe: Mapping[str, Any]) -> List[str]:
    """Derive deterministic unique hardware capability tags from a node probe payload."""
    tags: List[str] = []
    add = lambda t: tags.append(t) if t and t not in tags else None
    os_low = str(probe.get("os_name") or "").strip().lower()
    arch_low = str(probe.get("arch") or "").strip().lower()
    gpu_low = str(probe.get("gpu") or "").strip().lower()
    host_low = str(probe.get("hostname") or probe.get("alias") or "").strip().lower()
    if arch_low in {"arm64", "aarch64"}:
        add("arm64")
    elif arch_low in {"x86_64", "amd64"}:
        add("x86_64")
    if os_low in {"darwin", "macos"}:
        add("macos")
    elif os_low == "linux":
        add("linux")
    elif os_low in {"windows", "win32", "windows_nt"} or os_low.startswith(("mingw", "msys")):
        add("windows")
    if "macos" in tags and "arm64" in tags:
        add("apple_silicon")
    cpu_cores = probe.get("cpu_cores")
    if isinstance(cpu_cores, int) and cpu_cores > 0:
        add(f"cpu_{cpu_cores}")
    ram_gb = _ram_bucket_gb(probe.get("ram_total_mb"))
    if ram_gb is not None:
        add(f"ram_{ram_gb}gb")
    if gpu_low not in {"", "none", "unknown"}:
        add("gpu")
    if any(tok in gpu_low for tok in _CUDA_TOKENS):
        add("cuda")
    if any(tok in gpu_low for tok in _ROCM_TOKENS):
        add("rocm")
    if any(tok in gpu_low for tok in _VULKAN_TOKENS) or "rocm" in tags:
        add("vulkan")
    if ("macos" in tags and "arm64" in tags) or any(tok in gpu_low for tok in _APPLE_TOKENS):
        add("metal")
    if (isinstance(cpu_cores, int) and cpu_cores >= 8) or (ram_gb is not None and ram_gb >= 16):
        add("build")
    if any(tok in f"{os_low} {gpu_low} {host_low}" for tok in _HANDHELD_TOKENS):
        add("handheld")
    return tags


def infer_node_role(probe: Mapping[str, Any], *, is_local: bool = False) -> str:
    """Infer node role (``anchor``, ``handheld``, ``compute``, or ``worker``)."""
    if is_local:
        return "anchor"
    tags = set(derive_hardware_tags(probe))
    if "handheld" in tags:
        return "handheld"
    if "cuda" in tags or "rocm" in tags or int(probe.get("cpu_cores") or 0) >= 16 or int(probe.get("ram_total_mb") or 0) >= 60000:
        return "compute"
    return "worker"


def discover_remote_repos(
    node: FleetNode, *, runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalProbeRunner] = None, timeout: float = 5.0, max_repos: int = 5,
) -> List[str]:
    """Bounded shallow git repo scan across common workspace roots (max 5 portable ~/... paths)."""
    if max_repos <= 0:
        return []
    win_node = is_windows_node(node)
    if win_node:
        cmd = build_win_repo_discovery_command(max_repos=max_repos)
    else:
        roots_sh = " ".join(f'"$HOME"/{shlex.quote(r[2:])}' for r in REPO_SCAN_ROOTS if r.startswith("~/"))
        cmd = (
            f'set +e; for _d in {roots_sh}; do [ -d "$_d" ] || continue; '
            'find "$_d" -maxdepth 2 -name .git 2>/dev/null; done '
            '| awk -v h="$HOME" \'{sub(/\\/\\.git$/, ""); '
            'if (length(h) > 0 && substr($0, 1, length(h) + 1) == h "/") $0 = "~" substr($0, length(h) + 1); '
            f"if (!seen[$0]++) print}}' | head -n {int(max_repos)}"
        )
    try:
        if node.is_local:
            exec_local = local_runner or (lambda c, t: run_local_shell(c, is_windows=win_node, timeout=t))
            proc = exec_local(cmd, timeout)
        else:
            eff = runner or RemoteRunner(default_timeout=max(1, int(timeout)))
            proc = eff.run(target=node.ssh_host, remote_cmd=cmd, port=node.ssh_port, timeout=max(1, int(timeout)), capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    repos: List[str] = []
    for line in (proc.stdout or "").splitlines():
        p = line.strip()
        if p and p not in repos:
            repos.append(p)
        if len(repos) >= max_repos:
            break
    return repos


def _build_next_steps(alias: str, probe: Mapping[str, Any], *, port: Optional[int] = None) -> Tuple[List[str], Optional[str]]:
    host = str(probe.get("ssh_host") or alias)
    port_flag = f"-p {int(port)} " if port else ""
    quoted_host = shlex.quote(host)
    if not probe.get("reachable"):
        from harness.fleet.node_discovery import diagnose_ssh_failure
        err_text = str(probe.get("error") or "")
        return diagnose_ssh_failure(err_text, host, port=int(port) if port else 22), None
    steps: List[str] = []
    bootstrap: Optional[str] = None
    os_low = str(probe.get("os_name") or "").strip().lower()
    is_win = (
        os_low in {"windows", "win32", "windows_nt"}
        or os_low.startswith(("mingw", "msys"))
        or any(str(t).strip().lower() in WINDOWS_NODE_TAGS for t in (probe.get("hardware_tags") or ()))
    )
    if not probe.get("agyis_cli_available"):
        if is_win:
            steps.append("Install agyis-harness CLI on the remote Windows host via install.ps1 (not executed automatically).")
            bootstrap = (
                f"ssh {port_flag}-- {quoted_host} "
                '"powershell -NoProfile -Command \\"Invoke-WebRequest -UseBasicParsing '
                'https://kuasha420.github.io/agyis-harness/install.ps1 -OutFile $env:TEMP\\agyis-install.ps1; '
                'powershell -NoProfile -ExecutionPolicy Bypass -File $env:TEMP\\agyis-install.ps1\\""'
            )
        else:
            steps.append("Install agyis-harness CLI on the remote host (not executed automatically).")
            bootstrap = f"ssh {port_flag}-- {quoted_host} 'command -v uv >/dev/null && uv tool install agyis-harness || pipx install agyis-harness'"
    if not probe.get("agy_cli_available"):
        steps.append("Install antigravity-cli (`agy`) on the remote host to enable headless worker dispatch.")
    elif int(probe.get("active_ls_count") or 0) == 0:
        steps.append(f"Remote `{alias}` supports headless dispatch now; open Antigravity Desktop or `agy remote-control` for visible mobile sessions.")
    return steps, bootstrap


def probe_onboarding_candidate(
    candidate: Mapping[str, Any], *, runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalProbeRunner] = None, timeout: float = 10.0, discover_repos: bool = False,
) -> Dict[str, Any]:
    """Probe a single discovery candidate and attach recommended tags, role, and next steps."""
    res = dict(candidate)
    alias = str(res.get("alias") or _sanitize_alias(str(res.get("ssh_host") or "node")))
    port = res.get("port")
    tmp = FleetNode(
        alias=alias, ssh_host=str(res.get("ssh_host") or alias),
        ssh_port=int(port) if isinstance(port, int) else None, is_local=bool(res.get("is_local")),
    )
    probe = probe_node_status(tmp, runner=runner, local_runner=local_runner, timeout=timeout)
    res.update({"reachable": bool(probe.get("reachable")), "latency_ms": probe.get("latency_ms", 0.0), "error": probe.get("error")})
    if probe.get("reachable"):
        for k in ("hostname", "os_name", "arch", "cpu_cores", "ram_total_mb", "gpu", "active_ls_count", "agy_cli_available", "agy_cli_version", "agentapi_available", "supported_transports", "agyis_cli_available", "agyis_cli_version"):
            res[k] = probe.get(k)
        res["recommended_tags"] = derive_hardware_tags(probe)
        res["recommended_role"] = infer_node_role(probe, is_local=tmp.is_local)
        if discover_repos:
            disc_node = (
                FleetNode(
                    alias=tmp.alias,
                    ssh_host=tmp.ssh_host,
                    ssh_port=tmp.ssh_port,
                    hardware_tags=tuple(res["recommended_tags"]),
                    is_local=tmp.is_local,
                )
                if not tmp.hardware_tags and res["recommended_tags"]
                else tmp
            )
            res["discovered_repos"] = discover_remote_repos(
                disc_node, runner=runner, local_runner=local_runner, timeout=timeout
            )
        else:
            res["discovered_repos"] = []
    else:
        res.update({"recommended_tags": [], "recommended_role": "worker", "discovered_repos": []})
    res["next_steps"], res["bootstrap_command"] = _build_next_steps(alias, probe, port=tmp.ssh_port)
    return res


def probe_candidates_parallel(
    candidates: Sequence[Mapping[str, Any]], *, runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalProbeRunner] = None, timeout: float = 10.0,
    discover_repos: bool = False, max_workers: int = 8,
) -> List[Dict[str, Any]]:
    """Probe onboarding candidates concurrently while preserving input order."""
    if not candidates:
        return []
    with ThreadPoolExecutor(max_workers=min(max(1, max_workers), len(candidates))) as pool:
        futs = [pool.submit(probe_onboarding_candidate, c, runner=runner, local_runner=local_runner, timeout=timeout, discover_repos=discover_repos) for c in candidates]
        return [f.result() for f in futs]


def _merge_unique(existing: Iterable[str], incoming: Iterable[str]) -> Tuple[str, ...]:
    merged: List[str] = []
    for item in (*existing, *incoming):
        cleaned = str(item).strip()
        if cleaned and cleaned not in merged:
            merged.append(cleaned)
    return tuple(merged)


def _refresh_snapshot_safe(
    manifest_path: Path, *, runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalProbeRunner] = None,
) -> Optional[str]:
    try:
        collect_fleet_status(manifest_path=manifest_path, include_cloud=False, timeout=12.0, write_snapshot=True, runner=runner, local_runner=local_runner)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        return str(exc)
    return None


def ensure_manifest_with_anchor(
    *, manifest_path: Optional[Union[str, Path]] = None, workspace_root: Optional[Union[str, Path]] = None,
    local_runner: Optional[LocalProbeRunner] = None, probe_local: bool = True,
) -> Tuple[Path, FleetManifest, bool]:
    """Load existing fleet manifest or bootstrap a 0600 manifest with an auto-probed local anchor."""
    path = resolve_manifest_path(manifest_path, workspace_root=workspace_root)
    if path.is_file():
        return path, load_manifest(path), False
    anchor_alias = _sanitize_alias(resolve_machine_id(workspace_root=workspace_root), fallback="anchor-local")
    repo_roots = (str(Path(workspace_root).resolve()),) if workspace_root is not None else ()
    anchor_tags: Tuple[str, ...] = ()
    if probe_local:
        probe = probe_node_status(FleetNode(alias=anchor_alias, ssh_host="localhost", role="anchor", is_local=True), local_runner=local_runner, timeout=5.0)
        if probe.get("reachable"):
            anchor_tags = tuple(derive_hardware_tags(probe))
    manifest = FleetManifest(
        schema_version=MANIFEST_SCHEMA_VERSION, anchor=anchor_alias,
        nodes=[FleetNode(alias=anchor_alias, ssh_host="localhost", role="anchor", hardware_tags=anchor_tags, repo_roots=repo_roots, enabled=True, is_local=True)],
        virtual_targets=default_virtual_targets(),
    )
    return save_manifest(manifest, path), manifest, True


def upsert_fleet_node(
    target: str, *, manifest_path: Optional[Union[str, Path]] = None, alias: Optional[str] = None,
    role: Optional[str] = None, recommended_role: Optional[str] = None,
    tags: Optional[Sequence[str]] = None, repo_roots: Optional[Sequence[str]] = None,
    port: Optional[int] = None, enabled: Optional[bool] = None, is_local: Optional[bool] = None,
    probe: bool = True, discover_repos: bool = False, runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalProbeRunner] = None, timeout: float = 8.0, dry_run: bool = False,
    refresh_snapshot: bool = True, workspace_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Non-destructively add or update a fleet node, preserving existing nodes, tags, and repos."""
    parsed_alias, ssh_host, parsed_port, parsed_role, parsed_tags = parse_target_endpoint(target, alias_override=alias, port_override=port)
    path = resolve_manifest_path(manifest_path, workspace_root=workspace_root)
    created_manifest = False
    if path.is_file():
        manifest = load_manifest(path)
    elif dry_run:
        raw_anchor = _sanitize_alias(resolve_machine_id(workspace_root=workspace_root), fallback="anchor-local")
        manifest = FleetManifest(schema_version=MANIFEST_SCHEMA_VERSION, anchor=raw_anchor, nodes=[FleetNode(alias=raw_anchor, ssh_host="localhost", role="anchor", is_local=True)], virtual_targets=default_virtual_targets())
        created_manifest = True
    else:
        path, manifest, created_manifest = ensure_manifest_with_anchor(manifest_path=path, workspace_root=workspace_root, local_runner=local_runner, probe_local=probe)
    existing = next((n for n in manifest.nodes if n.alias == parsed_alias), None)
    base_is_local = existing.is_local if existing is not None else False
    eff_is_local = base_is_local if is_local is None else bool(is_local)
    if (parsed_alias.lower() in LOCAL_NODE_ALIASES and not eff_is_local) or (
        base_is_local and (not eff_is_local or ssh_host.lower() not in LOCAL_HOSTS)
    ):
        raise FleetManifestError(f"Refusing to clobber reserved/local anchor alias {parsed_alias!r} with {ssh_host!r}.")

    prev_tags = existing.hardware_tags if existing else ()
    prev_repos = existing.repo_roots if existing else ()
    prev_role = existing.role if existing else None
    prev_port = existing.ssh_port if existing else None
    prev_aa_port = existing.agentapi_port if existing else None
    prev_enabled = existing.enabled if existing else True
    eff_alias = existing.alias if existing else parsed_alias
    eff_port = parsed_port if parsed_port is not None else prev_port

    probe_info: Dict[str, Any] = {}
    if probe:
        cand = {"alias": parsed_alias, "ssh_host": ssh_host, "port": eff_port, "is_local": eff_is_local}
        probe_info = probe_onboarding_candidate(cand, runner=runner, local_runner=local_runner, timeout=timeout, discover_repos=discover_repos)
    eff_role = (role or parsed_role or prev_role or recommended_role or probe_info.get("recommended_role") or "worker").strip().lower()
    if eff_role not in VALID_NODE_ROLES:
        raise FleetManifestError(f"Invalid role {eff_role!r}; expected one of {sorted(VALID_NODE_ROLES)}.")
    new_node = FleetNode(
        alias=eff_alias, ssh_host=ssh_host, role=eff_role,
        hardware_tags=_merge_unique(prev_tags, (*parsed_tags, *(tags or ()), *(probe_info.get("recommended_tags") or ()))),
        repo_roots=_merge_unique(prev_repos, (*(repo_roots or ()), *(probe_info.get("discovered_repos") or ()))),
        agentapi_port=prev_aa_port, ssh_port=eff_port,
        enabled=prev_enabled if enabled is None else bool(enabled), is_local=eff_is_local,
    )
    action = "planned" if dry_run else ("updated" if existing else "added")
    if not dry_run:
        manifest.nodes = [new_node if n.alias == existing.alias else n for n in manifest.nodes] if existing else [*manifest.nodes, new_node]
        save_manifest(manifest, path)
        if refresh_snapshot:
            _refresh_snapshot_safe(path, runner=runner, local_runner=local_runner)
    return {
        "ok": True, "action": action, "manifest_path": str(path), "created_manifest": created_manifest,
        "node": new_node.to_dict(), "probe": probe_info or None,
        "next_steps": list(probe_info.get("next_steps") or ()), "bootstrap_command": probe_info.get("bootstrap_command"),
    }


def remove_fleet_node(alias: str, *, manifest_path: Optional[Union[str, Path]] = None, refresh_snapshot: bool = True) -> Dict[str, Any]:
    """Remove a non-anchor node from the fleet manifest."""
    path = resolve_manifest_path(manifest_path)
    manifest = load_manifest(path)
    node = manifest.get_node(alias)
    if node is None:
        raise ValueError(f"Fleet node not found: {alias!r}")
    if node.is_local or node.alias == manifest.anchor:
        raise ValueError(f"Refusing to remove local anchor node {node.alias!r}.")
    manifest.nodes = [n for n in manifest.nodes if n.alias != node.alias]
    save_manifest(manifest, path)
    if refresh_snapshot:
        _refresh_snapshot_safe(path)
    return {"ok": True, "action": "removed", "alias": node.alias, "manifest_path": str(path)}


def set_fleet_node_enabled(alias: str, enabled: bool, *, manifest_path: Optional[Union[str, Path]] = None, refresh_snapshot: bool = True) -> Dict[str, Any]:
    """Enable or disable a node in the fleet manifest without removing its configuration."""
    path = resolve_manifest_path(manifest_path)
    manifest = load_manifest(path)
    node = manifest.get_node(alias)
    if node is None:
        raise ValueError(f"Fleet node not found: {alias!r}")
    updated = FleetNode(
        alias=node.alias, ssh_host=node.ssh_host, role=node.role, hardware_tags=node.hardware_tags,
        repo_roots=node.repo_roots, agentapi_port=node.agentapi_port, ssh_port=node.ssh_port,
        enabled=bool(enabled), is_local=node.is_local,
    )
    manifest.nodes = [updated if n.alias == node.alias else n for n in manifest.nodes]
    save_manifest(manifest, path)
    if refresh_snapshot:
        _refresh_snapshot_safe(path)
    return {"ok": True, "action": "enabled" if enabled else "disabled", "manifest_path": str(path), "node": updated.to_dict()}


def list_fleet_nodes(*, manifest_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Return structured fleet manifest node listing."""
    path = resolve_manifest_path(manifest_path)
    manifest = load_manifest(path)
    return {"ok": True, "manifest_path": str(path), "anchor": manifest.anchor, "node_count": len(manifest.nodes), "virtual_target_count": len(manifest.virtual_targets), "nodes": [n.to_dict() for n in manifest.nodes]}


def refresh_fleet_nodes(
    alias: Optional[str] = None, *, all_nodes: bool = False, manifest_path: Optional[Union[str, Path]] = None,
    discover_repos: bool = False, runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalProbeRunner] = None, timeout: float = 8.0, refresh_snapshot: bool = True,
) -> Dict[str, Any]:
    """Re-probe one or all enabled fleet nodes and non-destructively merge fresh tags/repos."""
    path = resolve_manifest_path(manifest_path)
    manifest = load_manifest(path)
    if alias and not all_nodes:
        target = manifest.get_node(alias)
        if target is None:
            raise ValueError(f"Fleet node not found: {alias!r}")
        targets = [target]
    else:
        targets = manifest.enabled_nodes()
    refreshed: List[Dict[str, Any]] = []
    node_map = {n.alias: n for n in manifest.nodes}
    cands = [{"alias": n.alias, "ssh_host": n.ssh_host, "port": n.ssh_port, "is_local": n.is_local} for n in targets]
    infos = probe_candidates_parallel(cands, runner=runner, local_runner=local_runner, timeout=timeout, discover_repos=discover_repos)
    for node, info in zip(targets, infos):
        if info.get("reachable"):
            node_map[node.alias] = FleetNode(
                alias=node.alias, ssh_host=node.ssh_host, role=node.role,
                hardware_tags=_merge_unique(node.hardware_tags, info.get("recommended_tags") or ()),
                repo_roots=_merge_unique(node.repo_roots, info.get("discovered_repos") or ()),
                agentapi_port=node.agentapi_port, ssh_port=node.ssh_port, enabled=node.enabled, is_local=node.is_local,
            )
        refreshed.append({"alias": node.alias, "reachable": bool(info.get("reachable")), "error": info.get("error"), "recommended_tags": info.get("recommended_tags") or [], "discovered_repos": info.get("discovered_repos") or [], "next_steps": info.get("next_steps") or []})
    manifest.nodes = [node_map[n.alias] for n in manifest.nodes]
    save_manifest(manifest, path)
    if refresh_snapshot:
        _refresh_snapshot_safe(path, runner=runner, local_runner=local_runner)
    return {"ok": True, "manifest_path": str(path), "refreshed": refreshed}


__all__ = [
    "GIT_FORGE_HOSTS", "LOCAL_HOSTS", "REPO_SCAN_ROOTS", "derive_hardware_tags",
    "discover_remote_repos", "discover_ssh_candidates", "discover_tailscale_peers",
    "ensure_manifest_with_anchor", "infer_node_role", "list_fleet_nodes",
    "parse_ssh_config_hosts", "parse_target_endpoint", "probe_candidates_parallel",
    "probe_onboarding_candidate", "refresh_fleet_nodes", "remove_fleet_node",
    "set_fleet_node_enabled", "upsert_fleet_node",
]
