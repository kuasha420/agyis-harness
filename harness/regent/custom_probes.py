# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Declarative custom probes for Regent Governor (ADR-037). Zero arbitrary shell execution."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Callable, Dict, List, Optional

from harness.policy.models import (
    RegentJsonMetricProbe,
    RegentProbesPolicy,
    RegentProcessWatchProbe,
)

MAX_JSON_METRIC_BYTES = 256 * 1024  # 256 KiB


def _traverse_key_path(data: Any, key_path: str) -> tuple[bool, Any]:
    """Traverse a dotted key_path through nested dicts and lists."""
    current = data
    for segment in key_path.split("."):
        if isinstance(current, dict):
            if segment not in current:
                return False, None
            current = current[segment]
        elif isinstance(current, list):
            if not segment.isdigit():
                return False, None
            idx = int(segment)
            if idx < 0 or idx >= len(current):
                return False, None
            current = current[idx]
        else:
            return False, None
    return True, current


def _eval_json_metric(
    probe: RegentJsonMetricProbe,
    ws_root: Path,
) -> Dict[str, Any]:
    """Evaluate a single declarative JSON metric probe confined to ws_root."""
    base_result: Dict[str, Any] = {
        "name": probe.name,
        "path": probe.path,
        "key_path": probe.key_path,
        "cap": float(probe.cap),
        "warn_pct": float(probe.warn_pct),
        "value": None,
        "pct": None,
        "warn": False,
    }
    raw_path = Path(probe.path)
    candidate = raw_path if raw_path.is_absolute() else (ws_root / raw_path)
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        return {**base_result, "status": "error", "error": str(exc)}
    if not resolved.is_relative_to(ws_root):
        return {**base_result, "status": "error", "error": "path_outside_workspace"}
    if not resolved.is_file():
        return {**base_result, "status": "missing", "error": "file_not_found"}
    try:
        size = resolved.stat().st_size
    except OSError as exc:
        return {**base_result, "status": "error", "error": str(exc)}
    if size > MAX_JSON_METRIC_BYTES:
        return {**base_result, "status": "error", "error": "file_too_large"}
    try:
        data = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {**base_result, "status": "error", "error": f"invalid_json: {exc}"}
    found, raw_val = _traverse_key_path(data, probe.key_path)
    if not found:
        return {**base_result, "status": "error", "error": "key_not_found"}
    if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
        return {**base_result, "status": "error", "error": "value_not_numeric"}
    value = float(raw_val)
    cap = float(probe.cap)
    pct = round((value / cap) * 100.0, 2) if cap > 0.0 else None
    warn = bool(pct is not None and pct >= float(probe.warn_pct))
    return {
        **base_result,
        "value": value,
        "pct": pct,
        "warn": warn,
        "status": "warn" if warn else "ok",
    }


def _eval_mount_paths(mount_paths: tuple[str, ...]) -> List[Dict[str, Any]]:
    """Inspect disk usage for configured mount paths, fail-open on missing mounts."""
    results: List[Dict[str, Any]] = []
    for mp in mount_paths:
        target = Path(mp)
        if not target.exists():
            results.append({"path": mp, "status": "missing", "error": "mount_not_found"})
            continue
        try:
            usage = shutil.disk_usage(target)
        except OSError as exc:
            results.append({"path": mp, "status": "unavailable", "error": str(exc)})
            continue
        used_pct = round((usage.used / usage.total) * 100.0, 2) if usage.total > 0 else 0.0
        results.append(
            {
                "path": mp,
                "status": "ok",
                "total_bytes": usage.total,
                "used_bytes": usage.used,
                "free_bytes": usage.free,
                "used_pct": used_pct,
            }
        )
    return results


def _eval_process_watch(
    watch: RegentProcessWatchProbe,
    proc_rows: List[Dict[str, Any]],
    children_by_ppid: Dict[int, List[int]],
) -> Dict[str, Any]:
    """Evaluate a single declarative process watchlist rule."""
    try:
        pattern = re.compile(watch.pattern)
    except re.error as exc:
        return {
            "name": watch.name,
            "pattern": watch.pattern,
            "status": "error",
            "error": f"invalid_regex: {exc}",
            "count": 0,
            "max_instances": watch.max_instances,
            "over_limit": False,
            "require_children": watch.require_children,
            "matched_pids": [],
            "protected_pids": [],
            "orphan_pids": [],
            "alert": False,
        }

    protect_set = set(watch.protect_pids)
    matched_pids: List[int] = []
    protected_pids: List[int] = []
    orphan_pids: List[int] = []

    for row in proc_rows:
        args = str(row.get("args") or "")
        if not pattern.search(args):
            continue
        pid = int(row.get("pid", 0))
        matched_pids.append(pid)
        if pid in protect_set:
            protected_pids.append(pid)
        if watch.require_children and not children_by_ppid.get(pid):
            orphan_pids.append(pid)

    over_limit = len(matched_pids) > watch.max_instances
    alert = over_limit or bool(orphan_pids)
    return {
        "name": watch.name,
        "pattern": watch.pattern,
        "status": "warn" if alert else "ok",
        "count": len(matched_pids),
        "max_instances": watch.max_instances,
        "over_limit": over_limit,
        "require_children": watch.require_children,
        "matched_pids": matched_pids,
        "protected_pids": protected_pids,
        "orphan_pids": orphan_pids,
        "alert": alert,
    }


def _eval_netns(
    enabled: bool,
    netns_runner: Optional[Callable[[], Any]],
) -> Dict[str, Any]:
    """Inspect network namespaces via injectable runner or `ip netns list` (fail-open)."""
    if not enabled:
        return {"enabled": False, "status": "skipped", "namespaces": []}
    if netns_runner is not None:
        try:
            raw = netns_runner()
        except Exception as exc:
            return {"enabled": True, "status": "unavailable", "namespaces": [], "error": str(exc)}
        if isinstance(raw, dict):
            return {"enabled": True, **raw}
        if isinstance(raw, (list, tuple)):
            return {"enabled": True, "status": "ok", "namespaces": [str(x) for x in raw]}
        return {"enabled": True, "status": "ok", "namespaces": [ln.strip() for ln in str(raw).splitlines() if ln.strip()]}
    if sys.platform != "linux" or shutil.which("ip") is None:
        return {"enabled": True, "status": "unavailable", "namespaces": []}
    try:
        proc = subprocess.run(
            ["ip", "netns", "list"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"enabled": True, "status": "unavailable", "namespaces": [], "error": str(exc)}
    if proc.returncode != 0:
        return {"enabled": True, "status": "unavailable", "namespaces": []}
    namespaces = [ln.strip().split()[0] for ln in proc.stdout.splitlines() if ln.strip()]
    return {"enabled": True, "status": "ok", "namespaces": namespaces}


def evaluate_custom_probes(
    probes_policy: RegentProbesPolicy,
    *,
    workspace_root: Path,
    proc_rows: Optional[List[Dict[str, Any]]] = None,
    netns_runner: Optional[Callable[[], Any]] = None,
) -> Dict[str, Any]:
    """Evaluate all declarative Regent probes safely without arbitrary shell execution."""
    ws_root = Path(workspace_root).resolve()
    json_results = [_eval_json_metric(probe, ws_root) for probe in probes_policy.json_metrics]
    mount_results = _eval_mount_paths(probes_policy.mount_paths)

    rows = list(proc_rows) if proc_rows is not None else []
    children_by_ppid: Dict[int, List[int]] = {}
    for row in rows:
        try:
            ppid = int(row.get("ppid", -1))
            pid = int(row.get("pid", 0))
        except (TypeError, ValueError):
            continue
        children_by_ppid.setdefault(ppid, []).append(pid)

    proc_results = [
        _eval_process_watch(watch, rows, children_by_ppid)
        for watch in probes_policy.process_watchlist
    ]
    netns_result = _eval_netns(probes_policy.check_netns, netns_runner)
    has_warnings = any(item.get("warn") for item in json_results) or any(
        item.get("alert") for item in proc_results
    )
    return {
        "json_metrics": json_results,
        "mount_paths": mount_results,
        "process_watchlist": proc_results,
        "netns": netns_result,
        "has_warnings": has_warnings,
    }


__all__ = ["MAX_JSON_METRIC_BYTES", "evaluate_custom_probes"]
