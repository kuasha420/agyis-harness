# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Per-node Fleet transport capability probes, routing filters, and fail-fast preflight (Issue #187)."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Callable, Dict, List, Mapping, Optional, Union

from harness.fleet.board_client import resolve_nodes_snapshot_path
from harness.fleet.manifest import FleetManifest, FleetNode, LOCAL_NODE_ALIASES, load_manifest
from harness.fleet.win_probes import (
    build_win_capability_probe_command,
    is_windows_node,
    looks_like_windows_shell_error,
)
from harness.remote.runner import RemoteRunner
from harness.runtime.surface_checks import find_agentapi_binary, find_agy_binary
from harness.utils.macos_probes import MACOS_LS_COUNT_SH

_SEMVER_RE = re.compile(r"(\d+\.\d+\.\d+)")
LocalCapProbeRunner = Callable[[str, float], subprocess.CompletedProcess[str]]


def derive_supported_transports(
    *,
    agy_cli_available: bool,
    agentapi_available: bool = False,
    active_ls_count: int = 0,
) -> List[str]:
    """Derive supported Fleet worker transports from host binary and Desktop LS capabilities."""
    transports: List[str] = []
    if agy_cli_available:
        transports.append("headless_stream")
    if active_ls_count > 0 or agentapi_available:
        transports.append("visible")
    return transports


def build_capability_probe_snippet() -> str:
    """Build a bounded POSIX sh snippet probing `agy` (antigravity-cli) and `agentapi` on Linux/macOS."""
    agy_probe = (
        '_AGY=""; '
        'if command -v agy >/dev/null 2>&1; then _AGY=$(command -v agy); '
        'else for _p in "$HOME/.gemini/antigravity/bin/agy" "$HOME/.gemini/antigravity-cli/bin/agy" '
        '"$HOME/.local/bin/agy" "$HOME/.cargo/bin/agy" "/opt/homebrew/bin/agy" "/usr/local/bin/agy"; do '
        '[ -f "$_p" ] && [ -x "$_p" ] && _AGY="$_p" && break; done; fi; '
        'if [ -n "$_AGY" ]; then '
        '_AV=$(if command -v timeout >/dev/null 2>&1; then timeout 2 "$_AGY" --version 2>&1; '
        'else "$_AGY" --version 2>&1; fi | head -n 1); '
        '_AV=$(printf "%s" "$_AV" | tr -d "\\r\\n" | cut -c1-80); '
        'printf "AGY_CLI=%s\\n" "${_AV:-available}"; '
        'else printf "AGY_CLI=missing\\n"; fi'
    )
    agentapi_probe = (
        '_AA=""; '
        'if [ -n "${ANTIGRAVITY_AGENTAPI_EXE:-}" ] && [ -f "$ANTIGRAVITY_AGENTAPI_EXE" ] && [ -x "$ANTIGRAVITY_AGENTAPI_EXE" ]; then '
        '_AA="$ANTIGRAVITY_AGENTAPI_EXE"; '
        'elif command -v agentapi >/dev/null 2>&1; then _AA=$(command -v agentapi); '
        'else for _p in "$HOME/.gemini/antigravity/bin/agentapi" "$HOME/.local/bin/agentapi"; do '
        '[ -f "$_p" ] && [ -x "$_p" ] && _AA="$_p" && break; done; fi; '
        'if [ -n "$_AA" ]; then printf "AGENTAPI=available\\n"; else printf "AGENTAPI=missing\\n"; fi'
    )
    return f"{agy_probe}; {agentapi_probe}"


def parse_capability_probe_lines(raw_stdout: str) -> Dict[str, Any]:
    """Parse `AGY_CLI=` and `AGENTAPI=` probe lines into normalized capability fields."""
    agy_available = False
    agy_version: Optional[str] = None
    agentapi_available = False
    ls_count: Optional[int] = None

    for raw_line in (raw_stdout or "").splitlines():
        line = raw_line.strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip().upper()
        val = val.strip()
        if key == "AGY_CLI":
            low = val.lower()
            if val and low not in {"missing", "none", "false", "0"}:
                agy_available = True
                m = _SEMVER_RE.search(val)
                agy_version = m.group(1) if m else (None if low == "available" else val[:40])
        elif key == "AGENTAPI":
            low = val.lower()
            agentapi_available = bool(val) and low not in {"missing", "none", "false", "0"}
        elif key == "LS_COUNT" and val.isdigit():
            ls_count = int(val)

    out: Dict[str, Any] = {
        "agy_cli_available": agy_available,
        "agy_cli_version": agy_version,
        "agentapi_available": agentapi_available,
    }
    if ls_count is not None:
        out["active_ls_count"] = ls_count
    return out


def node_supports_transport(
    live: Optional[Mapping[str, Any]],
    transport: Optional[str],
) -> Optional[bool]:
    """Return True/False when snapshot records capability for `transport`, or None if unknown."""
    norm = str(transport or "").strip().lower()
    if not live or not norm or norm in {"local", "cloud", "cloud_4b"}:
        return None
    supported = live.get("supported_transports")
    if isinstance(supported, list):
        norm_supported = {str(item).strip().lower() for item in supported if str(item).strip()}
        if norm in {"headless_stream", "headless"}:
            return "headless_stream" in norm_supported
        if norm == "visible":
            return "visible" in norm_supported
        return None
    if norm in {"headless_stream", "headless"}:
        if "agy_cli_available" in live and isinstance(live.get("agy_cli_available"), bool):
            return bool(live["agy_cli_available"])
        return None
    if norm == "visible":
        has_aa = live.get("agentapi_available")
        ls_cnt = live.get("active_ls_count")
        if has_aa is True or (isinstance(ls_cnt, int) and not isinstance(ls_cnt, bool) and ls_cnt > 0):
            return True
        if has_aa is False:
            return False
        return None
    return None


def format_missing_agy_remediation(
    node_alias: str,
    *,
    active_ls_count: int = 0,
    agentapi_available: bool = False,
) -> str:
    """Build an actionable fail-fast error message when a target node lacks `antigravity-cli` (`agy`)."""
    base = (
        f"Preflight failed: node '{node_alias}' does not have `antigravity-cli` (`agy`) installed, "
        "which is required for headless_stream/headless workers."
    )
    if active_ls_count > 0 or agentapi_available:
        return (
            f"{base} Active Desktop LS / agentapi is available on '{node_alias}' — "
            "retry with `--visible` (or `transport=\"visible\"`), or install `antigravity-cli` (`agy`)."
        )
    return (
        f"{base} Install `antigravity-cli` (`agy`) on '{node_alias}' "
        "(and ensure it is on PATH or in ~/.gemini/antigravity/bin) or route to a node with `agy`."
    )


def _lookup_snapshot_node(
    alias: str,
    *,
    snapshot: Optional[Mapping[str, Any]] = None,
    snapshot_path: Optional[Union[str, Path]] = None,
    fallback_state_dir: Optional[Union[str, Path]] = None,
) -> Optional[Mapping[str, Any]]:
    data: Optional[Mapping[str, Any]] = snapshot if isinstance(snapshot, Mapping) else None
    if data is None:
        path = resolve_nodes_snapshot_path(
            snapshot_path,
            fallback_state_dir=fallback_state_dir,
            for_write=False,
        )
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except (OSError, json.JSONDecodeError, ValueError):
                data = None
    if not isinstance(data, Mapping):
        return None
    raw_nodes = data.get("nodes")
    if not isinstance(raw_nodes, list):
        return None
    target_low = alias.strip().lower()
    for entry in raw_nodes:
        if not isinstance(entry, Mapping):
            continue
        ent_alias = str(entry.get("alias") or "").strip().lower()
        if ent_alias == target_low or (target_low in LOCAL_NODE_ALIASES and entry.get("is_local") is True):
            return entry
    return None


def _resolve_fleet_node(
    node: Union[FleetNode, str],
    *,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
) -> FleetNode:
    if isinstance(node, FleetNode):
        return node
    raw = str(node or "local").strip() or "local"
    mf = manifest or load_manifest(manifest_path, missing_ok=True)
    resolved = mf.get_node(raw)
    if resolved is not None:
        return resolved
    is_loc = raw.lower() in LOCAL_NODE_ALIASES
    return FleetNode(alias=raw, ssh_host="localhost" if is_loc else raw, is_local=is_loc)


def preflight_node_transport(
    node: Union[FleetNode, str],
    transport: str,
    *,
    manifest: Optional[FleetManifest] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    snapshot: Optional[Mapping[str, Any]] = None,
    snapshot_path: Optional[Union[str, Path]] = None,
    fallback_state_dir: Optional[Union[str, Path]] = None,
    runner: Optional[RemoteRunner] = None,
    local_runner: Optional[LocalCapProbeRunner] = None,
    allow_live_probe: bool = True,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """Fail-fast capability check before spawning headless_stream, headless, or cloud_4b workers."""
    norm = str(transport or "headless_stream").strip().lower() or "headless_stream"
    if norm in {"cloud", "cloud_4b"}:
        if not allow_live_probe:
            return {"ok": True, "transport": "cloud_4b", "skipped": True}
        gemini_bin = shutil.which("gemini-api")
        if not gemini_bin:
            msg = (
                "Preflight failed: `gemini-api` CLI not found on PATH; "
                "Ring 4B `--cloud` workers require `gemini-api`. "
                "Install `gemini-api` and authenticate, or dispatch to a Ring 3 local/SSH node."
            )
            return {
                "ok": False,
                "code": "MISSING_GEMINI_API",
                "binary": "gemini-api",
                "transport": "cloud_4b",
                "error": msg,
                "remediation": msg,
            }
        return {"ok": True, "transport": "cloud_4b", "binary": gemini_bin, "source": "live"}

    if norm not in {"headless_stream", "headless"}:
        return {"ok": True, "transport": norm, "skipped": True}

    fleet_node = _resolve_fleet_node(node, manifest=manifest, manifest_path=manifest_path)
    has_explicit_snap = snapshot is not None or snapshot_path is not None
    if not has_explicit_snap and not allow_live_probe:
        return {"ok": True, "node": fleet_node.alias, "transport": norm, "skipped": True}
    live = _lookup_snapshot_node(
        fleet_node.alias,
        snapshot=snapshot,
        snapshot_path=snapshot_path,
        fallback_state_dir=fallback_state_dir,
    )
    snap_support = node_supports_transport(live, norm)
    # Only fast-fail from a negative snapshot when explicitly supplied OR live probing is disabled;
    # implicit on-disk fleet_nodes.json may predate installing `agy`, so re-verify live when allowed.
    if snap_support is False and live is not None and (has_explicit_snap or not allow_live_probe):
        ls_cnt = int(live.get("active_ls_count") or 0)
        aa_avail = bool(live.get("agentapi_available"))
        msg = format_missing_agy_remediation(
            fleet_node.alias,
            active_ls_count=ls_cnt,
            agentapi_available=aa_avail,
        )
        return {
            "ok": False,
            "code": "MISSING_AGY_CLI",
            "binary": "agy",
            "node": fleet_node.alias,
            "transport": norm,
            "suggest_visible": bool(ls_cnt > 0 or aa_avail),
            "source": "snapshot",
            "error": msg,
            "remediation": msg,
        }
    if snap_support is True:
        return {"ok": True, "node": fleet_node.alias, "transport": norm, "source": "snapshot"}

    if not allow_live_probe:
        return {"ok": True, "node": fleet_node.alias, "transport": norm, "skipped": True}

    win_node = is_windows_node(fleet_node)
    if fleet_node.is_local:
        if local_runner is not None:
            cmd = (
                build_win_capability_probe_command()
                if win_node
                else f"set +e; {build_capability_probe_snippet()}; {MACOS_LS_COUNT_SH}; echo LS_COUNT=${{LS_VAL:-0}}"
            )
            try:
                proc = local_runner(cmd, timeout)
            except (OSError, subprocess.SubprocessError):
                return {"ok": True, "node": fleet_node.alias, "transport": norm, "fail_open": True}
            if proc.returncode != 0:
                return {"ok": True, "node": fleet_node.alias, "transport": norm, "fail_open": True}
            parsed = parse_capability_probe_lines(proc.stdout or "")
            if not parsed["agy_cli_available"]:
                ls_cnt = int(parsed.get("active_ls_count") or 0)
                aa_avail = bool(parsed["agentapi_available"])
                msg = format_missing_agy_remediation(
                    fleet_node.alias, active_ls_count=ls_cnt, agentapi_available=aa_avail
                )
                return {
                    "ok": False, "code": "MISSING_AGY_CLI", "binary": "agy",
                    "node": fleet_node.alias, "transport": norm,
                    "suggest_visible": bool(ls_cnt > 0 or aa_avail),
                    "source": "live_probe", "error": msg, "remediation": msg,
                }
            return {"ok": True, "node": fleet_node.alias, "transport": norm, "source": "live_probe"}

        agy_bin = find_agy_binary()
        if agy_bin:
            return {"ok": True, "node": fleet_node.alias, "transport": norm, "binary": agy_bin, "source": "live"}
        aa_avail = bool(find_agentapi_binary())
        msg = format_missing_agy_remediation(fleet_node.alias, agentapi_available=aa_avail)
        return {
            "ok": False, "code": "MISSING_AGY_CLI", "binary": "agy",
            "node": fleet_node.alias, "transport": norm,
            "suggest_visible": aa_avail,
            "source": "live", "error": msg, "remediation": msg,
        }

    # Remote SSH live probe
    probe_cmd = (
        build_win_capability_probe_command()
        if win_node
        else f"set +e; {build_capability_probe_snippet()}; {MACOS_LS_COUNT_SH}; echo LS_COUNT=${{LS_VAL:-0}}; true"
    )
    eff_runner = runner or RemoteRunner(default_timeout=max(1, int(timeout)))
    try:
        proc = eff_runner.run(
            target=fleet_node.ssh_host,
            remote_cmd=probe_cmd,
            port=fleet_node.ssh_port,
            timeout=max(1, int(timeout)),
            capture_output=True,
            text=True,
        )
        if (
            not win_node
            and proc.returncode != 0
            and looks_like_windows_shell_error(proc.stderr or "", proc.stdout or "")
        ):
            proc = eff_runner.run(
                target=fleet_node.ssh_host,
                remote_cmd=build_win_capability_probe_command(),
                port=fleet_node.ssh_port,
                timeout=max(1, int(timeout)),
                capture_output=True,
                text=True,
            )
    except (OSError, subprocess.SubprocessError):
        return {"ok": True, "node": fleet_node.alias, "transport": norm, "fail_open": True}
    if proc.returncode != 0:
        return {"ok": True, "node": fleet_node.alias, "transport": norm, "fail_open": True}
    parsed = parse_capability_probe_lines(proc.stdout or "")
    if not parsed["agy_cli_available"]:
        ls_cnt = int(parsed.get("active_ls_count") or 0)
        aa_avail = bool(parsed["agentapi_available"])
        msg = format_missing_agy_remediation(
            fleet_node.alias, active_ls_count=ls_cnt, agentapi_available=aa_avail
        )
        return {
            "ok": False, "code": "MISSING_AGY_CLI", "binary": "agy",
            "node": fleet_node.alias, "transport": norm,
            "suggest_visible": bool(ls_cnt > 0 or aa_avail),
            "source": "live_ssh", "error": msg, "remediation": msg,
        }
    return {"ok": True, "node": fleet_node.alias, "transport": norm, "source": "live_ssh"}


def check_mcp_add_preflight(
    ctx: Any,
    driver: Any,
    node_alias: str,
    transport: str,
    *,
    real_popen: Any,
    fallback_state_dir: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, Any]]:
    """Run transport capability preflight for MCP `fleet_add`, returning an MCP error payload on failure."""
    if transport not in {"headless_stream", "cloud_4b"}:
        return None
    live_pf = bool(getattr(ctx, "auto_launch", False)) and (
        getattr(driver, "_popen", None) is real_popen
        if transport == "headless_stream"
        else getattr(ctx, "cloud_runner", None) is None
    )
    lr = getattr(ctx, "local_runner", None)
    cap_local_runner: Optional[LocalCapProbeRunner] = (
        (lambda cmd, t: lr(cmd, None, t)) if lr is not None else None
    )
    pf = preflight_node_transport(
        node_alias,
        transport,
        manifest=getattr(ctx, "manifest", None),
        manifest_path=getattr(ctx, "manifest_path", None),
        fallback_state_dir=fallback_state_dir,
        runner=getattr(ctx, "ssh_runner", None),
        local_runner=cap_local_runner,
        allow_live_probe=live_pf,
    )
    if pf.get("ok"):
        return None
    return {
        "content": [{"type": "text", "text": str(pf.get("error") or "Transport capability preflight failed.")}],
        "structuredContent": {"ok": False, "blocked": True, "gate": "capability_preflight", "preflight": pf},
        "isError": True,
    }


__all__ = [
    "build_capability_probe_snippet",
    "check_mcp_add_preflight",
    "derive_supported_transports",
    "find_agentapi_binary",
    "find_agy_binary",
    "format_missing_agy_remediation",
    "node_supports_transport",
    "parse_capability_probe_lines",
    "preflight_node_transport",
]
