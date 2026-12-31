# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Fail-open LAN mDNS/Bonjour `_ssh._tcp` discovery and first-contact SSH diagnostics."""

from __future__ import annotations

import re
import shlex
import shutil
import socket
import subprocess
import sys
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_SANITIZE_ALIAS_RE = re.compile(r"[^a-z0-9-]+")
_DNSSD_ADDR_RE = re.compile(r"can be reached at\s+([^\s:]+):(\d+)", re.IGNORECASE)
_DNSSD_BROWSE_ADD_RE = re.compile(r"^\s*\S+\s+Add\s+\d+\s+\d+\s+\S+\s+\S+\s+(.+?)\s*$")
_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_MAX_DNSSD_LOOKUPS = 16

MdnsRunner = Callable[[List[str], float], Tuple[int, str]]


def _sanitize_alias(raw: str, fallback: str = "node") -> str:
    slug = _SANITIZE_ALIAS_RE.sub("-", raw.strip().lower()).strip("-")
    return slug[:64].rstrip("-") or fallback


def _local_hostnames() -> Set[str]:
    names: Set[str] = set(_LOCAL_HOSTS)
    try:
        hn = socket.gethostname().strip().lower()
        if hn:
            names.add(hn)
            names.add(hn.split(".", 1)[0])
            names.add(f"{hn.split('.', 1)[0]}.local")
    except OSError:
        pass
    return names


def _default_mdns_runner(cmd: List[str], timeout_s: float) -> Tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=max(0.2, float(timeout_s)),
            check=False,
        )
        return proc.returncode, proc.stdout or ""
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode("utf-8", errors="ignore") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        return 124, out
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def _parse_avahi_output(stdout: str, local_names: Set[str]) -> List[Dict[str, Any]]:
    """Parse `avahi-browse -t -p -r _ssh._tcp` semicolon-delimited output."""
    candidates: List[Dict[str, Any]] = []
    seen_hosts: Set[str] = set()
    for raw_line in (stdout or "").splitlines():
        line = raw_line.strip()
        if not line.startswith("="):
            continue
        parts = line.split(";")
        if len(parts) < 9:
            continue
        # Format: =;iface;proto;name;type;domain;hostname;address;port;txt
        service_name = parts[3].strip()
        hostname = parts[6].strip().rstrip(".")
        address = parts[7].strip()
        port_raw = parts[8].strip()
        if not hostname and not address:
            continue
        host_low = hostname.lower()
        short_host = host_low.split(".", 1)[0]
        if (
            host_low in local_names
            or short_host in local_names
            or address.lower() in _LOCAL_HOSTS
        ):
            continue
        ssh_host = hostname or address
        dedup_key = ssh_host.lower()
        if dedup_key in seen_hosts:
            continue
        seen_hosts.add(dedup_key)
        try:
            port = int(port_raw)
        except ValueError:
            port = 22
        alias_seed = short_host or service_name or address
        candidates.append({
            "alias": _sanitize_alias(alias_seed),
            "ssh_host": ssh_host,
            "hostname": hostname or address,
            "port": port,
            "source": "mdns",
        })
    return candidates


def _parse_dnssd_browse_instances(stdout: str) -> List[str]:
    """Extract deduplicated service instance names from `dns-sd -B _ssh._tcp local.` output."""
    instances: List[str] = []
    seen: Set[str] = set()
    for raw_line in (stdout or "").splitlines():
        m = _DNSSD_BROWSE_ADD_RE.match(raw_line)
        if not m:
            continue
        instance = m.group(1).strip()
        if not instance or instance in seen:
            continue
        seen.add(instance)
        instances.append(instance)
    return instances


def _parse_dnssd_lookup_target(stdout: str) -> Optional[Tuple[str, int]]:
    """Extract validated `(hostname, port)` from `dns-sd -L` lookup output."""
    for raw_line in (stdout or "").splitlines():
        m = _DNSSD_ADDR_RE.search(raw_line)
        if not m:
            continue
        hostname = m.group(1).strip().rstrip(".")
        if not hostname or not _SAFE_HOST_RE.match(hostname):
            continue
        try:
            port = int(m.group(2))
        except ValueError:
            port = 22
        return hostname, port
    return None


def _parse_dnssd_output(stdout: str, local_names: Set[str]) -> List[Dict[str, Any]]:
    """Parse bounded `dns-sd` lookup output on macOS."""
    candidates: List[Dict[str, Any]] = []
    seen_hosts: Set[str] = set()
    for raw_line in (stdout or "").splitlines():
        m = _DNSSD_ADDR_RE.search(raw_line)
        if not m:
            continue
        hostname = m.group(1).strip().rstrip(".")
        if not hostname or not _SAFE_HOST_RE.match(hostname):
            continue
        host_low = hostname.lower()
        short_host = host_low.split(".", 1)[0]
        if host_low in local_names or short_host in local_names:
            continue
        if host_low in seen_hosts:
            continue
        seen_hosts.add(host_low)
        try:
            port = int(m.group(2))
        except ValueError:
            port = 22
        candidates.append({
            "alias": _sanitize_alias(short_host or hostname),
            "ssh_host": hostname,
            "hostname": hostname,
            "port": port,
            "source": "mdns",
        })
    return candidates


def discover_mdns_candidates(
    timeout_s: float = 2.0,
    *,
    runner: Optional[MdnsRunner] = None,
    platform_name: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Fail-open LAN mDNS/Bonjour `_ssh._tcp` discovery.

    Returns candidate dicts (`alias`, `ssh_host`, `hostname`, `port`, `source="mdns"`).
    Never raises or blocks longer than `timeout_s` when discovery tools are missing.
    """
    eff_platform = (platform_name or sys.platform).lower()
    eff_runner = runner or _default_mdns_runner
    local_names = _local_hostnames()
    bounded_timeout = max(0.2, min(float(timeout_s), 5.0))

    if eff_platform == "darwin":
        dnssd_bin = shutil.which("dns-sd")
        if not dnssd_bin and runner is None:
            return []
        exe = dnssd_bin or "dns-sd"
        browse_cmd = [exe, "-B", "_ssh._tcp", "local."]
        _, browse_out = eff_runner(browse_cmd, bounded_timeout)
        instances = _parse_dnssd_browse_instances(browse_out)[:_MAX_DNSSD_LOOKUPS]
        if not instances:
            return []
        candidates: List[Dict[str, Any]] = []
        seen_hosts: Set[str] = set()
        lookup_timeout = max(0.2, min(bounded_timeout, 1.5))
        for instance in instances:
            lookup_cmd = [exe, "-L", instance, "_ssh._tcp", "local."]
            _, lookup_out = eff_runner(lookup_cmd, lookup_timeout)
            target = _parse_dnssd_lookup_target(lookup_out)
            if not target:
                continue
            hostname, port = target
            host_low = hostname.lower()
            short_host = host_low.split(".", 1)[0]
            if host_low in local_names or short_host in local_names or host_low in seen_hosts:
                continue
            seen_hosts.add(host_low)
            candidates.append({
                "alias": _sanitize_alias(short_host or hostname),
                "ssh_host": hostname,
                "hostname": hostname,
                "port": port,
                "source": "mdns",
            })
        return candidates

    avahi_bin = shutil.which("avahi-browse")
    if not avahi_bin and runner is None:
        return []
    cmd = [avahi_bin or "avahi-browse", "-t", "-p", "-r", "_ssh._tcp"]
    _, out = eff_runner(cmd, bounded_timeout)
    return _parse_avahi_output(out, local_names)


def diagnose_ssh_failure(
    stderr: str,
    ssh_host: str,
    port: int = 22,
) -> List[str]:
    """Return actionable first-contact SSH remediation steps for common failure modes."""
    text = (stderr or "").strip()
    low = text.lower()
    port_flag = f"-p {int(port)} " if port and int(port) != 22 else ""
    quoted_host = shlex.quote(ssh_host)
    hints: List[str] = []

    if "host key verification failed" in low or "remote host identification" in low:
        hints.append(
            f"Trust host key on first contact: ssh -o StrictHostKeyChecking=accept-new {port_flag}-- {quoted_host} echo ok"
        )
    if "permission denied (publickey" in low or "permission denied" in low:
        hints.append(
            f"Generate/copy SSH key: ssh-keygen -t ed25519 (if needed) && ssh-copy-id {port_flag}{quoted_host}"
        )
    if "connection refused" in low:
        hints.append(
            "Check SSH server is running: `sudo systemctl status sshd` on Linux, "
            "or enable System Settings -> General -> Sharing -> Remote Login on macOS."
        )
    if any(tok in low for tok in ("could not resolve hostname", "name or service not known", "connection timed out", "no route to host")):
        hints.append(
            f"Check LAN/mDNS/IP reachability for '{ssh_host}' (verify host is powered on, on the same network, or use its IP address)."
        )

    if not hints:
        hints.append(f"Verify SSH access: ssh {port_flag}-- {quoted_host} echo ok")
    return hints


__all__ = [
    "MdnsRunner",
    "diagnose_ssh_failure",
    "discover_mdns_candidates",
]
