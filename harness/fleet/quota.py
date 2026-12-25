# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Tiered Shared Quota Pre-Dispatch Gate (v2.2 D8).

Polls `$0`-token `agy usage --json` (pluggable runner for hermetic tests;
fail-open with warning if `agy` is unavailable) and enforces:
  - remaining >= soft_warn_pct (20%): allow
  - hard_floor_pct (5%) <= remaining < soft_warn_pct (20%): soft_warn + effort downgrade
  - remaining < hard_floor_pct (5%): block unless --force is explicitly passed
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import shutil
import subprocess
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from harness.policy.loader import load_policy_safe
from harness.policy.models import AgyisPolicy

UsageRunner = Callable[[Sequence[str], float], subprocess.CompletedProcess[str]]

_EFFORT_DOWNGRADE_MAP: Dict[str, str] = {
    "xhigh": "medium",
    "high": "medium",
    "medium": "medium",
    "low": "low",
}


@dataclass(frozen=True)
class QuotaPoolSnapshot:
    """Normalized quota pool reading extracted from `agy usage --json`."""

    pool: str
    remaining_pct: float
    reset_time: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class QuotaGateResult:
    """Pre-dispatch quota gate verdict."""

    decision: str  # allow | soft_warn | block | allow_forced
    allowed: bool
    remaining_pct: Optional[float]
    soft_warn_pct: float
    hard_floor_pct: float
    requested_effort: Optional[str]
    recommended_effort: Optional[str]
    downgraded: bool = False
    forced: bool = False
    fail_open: bool = False
    pools: List[QuotaPoolSnapshot] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["pools"] = [p.to_dict() for p in self.pools]
        return data


def _default_usage_runner(cmd: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(cmd),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def downgrade_effort(requested_effort: Optional[str]) -> tuple[str, bool]:
    """Downgrade reasoning effort under soft-warn pressure (`xhigh`/`high` -> `medium`)."""
    raw = (requested_effort or "").strip().lower()
    if not raw:
        return "medium", True
    mapped = _EFFORT_DOWNGRADE_MAP.get(raw, "medium")
    return mapped, mapped != raw


def _is_real_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _extract_pct_from_mapping(obj: Mapping[str, Any]) -> Optional[float]:
    if "remaining_fraction" in obj and _is_real_number(obj["remaining_fraction"]):
        frac = float(obj["remaining_fraction"])
        return round(max(0.0, min(1.0, frac)) * 100.0, 2)
    for key in ("remaining_pct", "remaining_percent", "remainingPercent"):
        if key in obj and _is_real_number(obj[key]):
            return round(max(0.0, min(100.0, float(obj[key]))), 2)
    if "used_fraction" in obj and _is_real_number(obj["used_fraction"]):
        frac = 1.0 - float(obj["used_fraction"])
        return round(max(0.0, min(1.0, frac)) * 100.0, 2)
    return None


def parse_usage_payload(payload: Any) -> List[QuotaPoolSnapshot]:
    """Normalize diverse `agy usage --json` response structures (incl. groups[].buckets[]) into snapshots."""
    pools: List[QuotaPoolSnapshot] = []
    if not isinstance(payload, Mapping):
        return pools

    def _visit(prefix: str, node: Any) -> None:
        if isinstance(node, list):
            for idx, item in enumerate(node):
                if isinstance(item, Mapping):
                    item_label = str(
                        item.get("pool")
                        or item.get("id")
                        or item.get("name")
                        or f"{prefix}_{idx}"
                    ).strip()
                    pct = _extract_pct_from_mapping(item)
                    if pct is not None:
                        pools.append(
                            QuotaPoolSnapshot(
                                pool=item_label,
                                remaining_pct=pct,
                                reset_time=str(item.get("reset_time") or item.get("resetTime") or "") or None,
                            )
                        )
                    else:
                        child_prefix = f"{prefix}.{item_label}" if prefix else item_label
                        for key, val in item.items():
                            if isinstance(val, (Mapping, list)):
                                _visit(f"{child_prefix}.{key}", val)
                elif isinstance(item, list):
                    _visit(f"{prefix}_{idx}", item)
            return

        if not isinstance(node, Mapping):
            return

        pct = _extract_pct_from_mapping(node)
        if pct is not None:
            name = str(
                node.get("pool")
                or node.get("id")
                or prefix
                or node.get("name")
                or "default"
            ).strip()
            pools.append(
                QuotaPoolSnapshot(
                    pool=name,
                    remaining_pct=pct,
                    reset_time=str(node.get("reset_time") or node.get("resetTime") or "") or None,
                )
            )
            return

        for key, val in node.items():
            if isinstance(val, (Mapping, list)):
                child_prefix = f"{prefix}.{key}" if prefix else str(key)
                _visit(child_prefix, val)

    _visit("", payload)
    return pools


def poll_agy_usage(
    *,
    runner: Optional[UsageRunner] = None,
    agy_bin: Optional[str] = None,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """Poll `$0`-token `agy usage --json` cleanly, failing open when unavailable."""
    eff_bin = agy_bin or shutil.which("agy") or "agy"
    cmd = [eff_bin, "usage", "--json"]
    exec_fn = runner or _default_usage_runner
    try:
        proc = exec_fn(cmd, timeout)
    except (FileNotFoundError, OSError, subprocess.SubprocessError) as exc:
        return {
            "available": False,
            "pools": [],
            "raw": None,
            "warning": f"agy usage unavailable ({exc}); failing open.",
        }

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:200]
        return {
            "available": False,
            "pools": [],
            "raw": None,
            "warning": f"agy usage exited {proc.returncode} ({detail}); failing open.",
        }

    raw_stdout = (proc.stdout or "").strip()
    if not raw_stdout:
        return {
            "available": False,
            "pools": [],
            "raw": None,
            "warning": "agy usage returned empty output; failing open.",
        }
    try:
        parsed = json.loads(raw_stdout)
    except json.JSONDecodeError as exc:
        return {
            "available": False,
            "pools": [],
            "raw": raw_stdout[:200],
            "warning": f"agy usage returned invalid JSON ({exc}); failing open.",
        }

    pools = parse_usage_payload(parsed)
    if not pools:
        return {
            "available": False,
            "pools": [],
            "raw": parsed,
            "warning": "agy usage JSON contained no recognizable remaining quota pools; failing open.",
        }
    return {
        "available": True,
        "pools": pools,
        "raw": parsed,
        "warning": None,
    }


def evaluate_quota_gate(
    *,
    policy: Optional[AgyisPolicy] = None,
    workspace_root: Optional[Any] = None,
    requested_effort: Optional[str] = None,
    pool_filter: Optional[str] = None,
    force: bool = False,
    runner: Optional[UsageRunner] = None,
    usage_snapshot: Optional[Dict[str, Any]] = None,
) -> QuotaGateResult:
    """Evaluate tiered soft-warn (<20%) and hard-floor (<5%) quota policy before dispatch."""
    eff_policy = policy if policy is not None else load_policy_safe(workspace_root=workspace_root)
    soft_pct = float(eff_policy.fleet.quota_soft_warn_pct)
    hard_pct = float(eff_policy.fleet.quota_hard_floor_pct)

    snap = usage_snapshot if usage_snapshot is not None else poll_agy_usage(runner=runner)
    if not snap.get("available"):
        warn = str(snap.get("warning") or "agy usage unavailable; failing open.")
        return QuotaGateResult(
            decision="allow",
            allowed=True,
            remaining_pct=None,
            soft_warn_pct=soft_pct,
            hard_floor_pct=hard_pct,
            requested_effort=requested_effort,
            recommended_effort=requested_effort,
            downgraded=False,
            forced=force,
            fail_open=True,
            pools=[],
            warnings=[warn],
            reason=warn,
        )

    pools: List[QuotaPoolSnapshot] = list(snap.get("pools") or [])
    filtered = pools
    if pool_filter and pool_filter.strip():
        needle = pool_filter.strip().lower()
        matched = [p for p in pools if needle in p.pool.lower()]
        if matched:
            filtered = matched

    min_pool = min(filtered, key=lambda p: p.remaining_pct)
    rem = min_pool.remaining_pct

    if rem >= soft_pct:
        return QuotaGateResult(
            decision="allow",
            allowed=True,
            remaining_pct=rem,
            soft_warn_pct=soft_pct,
            hard_floor_pct=hard_pct,
            requested_effort=requested_effort,
            recommended_effort=requested_effort,
            pools=pools,
            reason=f"Quota healthy ({rem:.1f}% remaining in '{min_pool.pool}' >= {soft_pct:.1f}%).",
        )

    rec_effort, did_downgrade = downgrade_effort(requested_effort)
    if rem >= hard_pct:
        msg = (
            f"Quota soft-warn: {rem:.1f}% remaining in '{min_pool.pool}' "
            f"(below {soft_pct:.1f}% threshold); recommending effort '{rec_effort}'"
            + (f" (downgraded from '{requested_effort}')." if did_downgrade and requested_effort else ".")
        )
        return QuotaGateResult(
            decision="soft_warn",
            allowed=True,
            remaining_pct=rem,
            soft_warn_pct=soft_pct,
            hard_floor_pct=hard_pct,
            requested_effort=requested_effort,
            recommended_effort=rec_effort,
            downgraded=did_downgrade,
            pools=pools,
            warnings=[msg],
            reason=msg,
        )

    if force:
        msg = (
            f"Quota hard-floor bypassed via --force: {rem:.1f}% remaining in '{min_pool.pool}' "
            f"(< {hard_pct:.1f}% floor); recommending effort '{rec_effort}'."
        )
        return QuotaGateResult(
            decision="allow_forced",
            allowed=True,
            remaining_pct=rem,
            soft_warn_pct=soft_pct,
            hard_floor_pct=hard_pct,
            requested_effort=requested_effort,
            recommended_effort=rec_effort,
            downgraded=did_downgrade,
            forced=True,
            pools=pools,
            warnings=[msg],
            reason=msg,
        )

    block_msg = (
        f"Quota hard-floor blocked dispatch: {rem:.1f}% remaining in '{min_pool.pool}' "
        f"is below {hard_pct:.1f}% hard floor. Wait for quota reset or pass --force to override."
    )
    return QuotaGateResult(
        decision="block",
        allowed=False,
        remaining_pct=rem,
        soft_warn_pct=soft_pct,
        hard_floor_pct=hard_pct,
        requested_effort=requested_effort,
        recommended_effort=rec_effort,
        downgraded=did_downgrade,
        pools=pools,
        warnings=[block_msg],
        reason=block_msg,
    )


__all__ = [
    "QuotaGateResult",
    "QuotaPoolSnapshot",
    "UsageRunner",
    "downgrade_effort",
    "evaluate_quota_gate",
    "parse_usage_payload",
    "poll_agy_usage",
]
