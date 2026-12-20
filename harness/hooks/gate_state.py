# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Single-source reader for workspace pause_gate.json and plan_mode.json state."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import time
from typing import Any, Mapping, Optional, Tuple

_PARKED_STATUS_LINE_RE = re.compile(
    r"^(?:status:[ \t]*[\"']?(?:paused|pausing)[\"']?|[ \t]*-[ \t]*\*\*status\*\*:[ \t]*[\"']?(?:paused|pausing)[\"']?)[ \t]*\r?$",
    re.IGNORECASE | re.MULTILINE,
)
_PLAN_MODE_ENV_KEYS: Tuple[str, ...] = ("ANTIGRAVITY_MODE", "AGY_MODE", "AGYIS_MODE")
_ACTIVE_PAUSE_STATUSES: frozenset[str] = frozenset({"paused", "pausing"})


@dataclass(frozen=True)
class PauseGateStatus:
    """Structured result returned by read_pause_gate_status()."""

    active: bool
    status: str  # "paused" | "pausing" | "active" | "resumed" | "corrupt" | "none"
    source_path: Optional[Path] = None
    corrupt: bool = False
    reason: Optional[str] = None


def read_pause_gate_status(
    workspace: Path,
    *,
    fail_closed: bool = False,
    check_sentinel: bool = False,
    check_parked_md: bool = False,
    max_age_seconds: Optional[float] = None,
    extra_dirs: Tuple[str, ...] = (".agents/artifacts",),
) -> PauseGateStatus:
    """Single-source reader for pause_gate.json with authoritative non-paused short-circuit."""
    base_dir = Path(workspace)
    cutoff = (time.time() - max_age_seconds) if max_age_seconds is not None else None
    has_json_gate = False
    saw_corrupt: Optional[PauseGateStatus] = None

    for rel_dir in extra_dirs:
        gate_path = base_dir / rel_dir / "pause_gate.json"
        if not gate_path.is_file():
            continue
        has_json_gate = True
        try:
            data = json.loads(gate_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            if fail_closed:
                return PauseGateStatus(
                    active=True,
                    status="corrupt",
                    source_path=gate_path,
                    corrupt=True,
                    reason=f"pause_gate.json is unreadable or corrupt (fail-closed): {exc}",
                )
            saw_corrupt = PauseGateStatus(
                active=False, status="corrupt", source_path=gate_path, corrupt=True, reason=str(exc)
            )
            continue
        if not isinstance(data, dict):
            if fail_closed:
                return PauseGateStatus(
                    active=True,
                    status="corrupt",
                    source_path=gate_path,
                    corrupt=True,
                    reason="pause_gate.json is not a JSON object (fail-closed).",
                )
            saw_corrupt = PauseGateStatus(
                active=False,
                status="corrupt",
                source_path=gate_path,
                corrupt=True,
                reason="pause_gate.json is not a JSON object.",
            )
            continue
        raw_status = data.get("status")
        status = str(raw_status).strip().lower() if raw_status is not None else ""
        if status in _ACTIVE_PAUSE_STATUSES:
            if cutoff is not None:
                try:
                    if gate_path.stat().st_mtime < cutoff:
                        continue
                except OSError:
                    continue
            return PauseGateStatus(active=True, status=status, source_path=gate_path)
        if status:
            # Authoritative explicit non-paused status; never fall through to sentinel or PARKED_STATE.md.
            return PauseGateStatus(active=False, status=status, source_path=gate_path)

    if check_sentinel:
        sentinel = base_dir / ".pause_gate"
        if sentinel.exists():
            return PauseGateStatus(active=True, status="paused", source_path=sentinel)

    if not has_json_gate and check_parked_md:
        md_dirs = tuple(dict.fromkeys((*extra_dirs, ".agents/artifacts", ".agents/teamwork")))
        for rel_dir in md_dirs:
            parked_md = base_dir / rel_dir / "PARKED_STATE.md"
            if not parked_md.is_file():
                continue
            try:
                if cutoff is not None and parked_md.stat().st_mtime < cutoff:
                    continue
                content = parked_md.read_text(encoding="utf-8", errors="replace")
                if _PARKED_STATUS_LINE_RE.search(content):
                    return PauseGateStatus(active=True, status="paused", source_path=parked_md)
            except (OSError, ValueError, TypeError):
                continue

    if saw_corrupt is not None:
        return saw_corrupt
    return PauseGateStatus(active=False, status="none")


def is_pause_gate_active(workspace: Path, **kwargs: Any) -> bool:
    """Convenience boolean wrapper over read_pause_gate_status()."""
    return read_pause_gate_status(workspace, **kwargs).active


def is_plan_mode_active(
    workspace: Optional[Path] = None,
    payload: Optional[Mapping[str, Any]] = None,
    *,
    check_file: bool = True,
    fail_closed: bool = True,
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    """Single-source plan-mode detector checking payload, mode env vars, and plan_mode.json."""
    if isinstance(payload, Mapping):
        if any(payload.get(k) == "plan" for k in ("mode", "agent_mode", "agentMode")):
            return True
    eff_env = env if env is not None else os.environ
    if any(eff_env.get(k) == "plan" for k in _PLAN_MODE_ENV_KEYS):
        return True
    if check_file and workspace is not None:
        plan_file = Path(workspace) / ".agents" / "artifacts" / "plan_mode.json"
        if plan_file.is_file():
            try:
                pf_data = json.loads(plan_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, UnicodeDecodeError, ValueError):
                return bool(fail_closed)
            if not isinstance(pf_data, dict):
                return bool(fail_closed)
            return bool(pf_data.get("active") is True or pf_data.get("mode") == "plan")
    return False


__all__ = [
    "PauseGateStatus",
    "is_pause_gate_active",
    "is_plan_mode_active",
    "read_pause_gate_status",
]
