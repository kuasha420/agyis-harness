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

from collections import OrderedDict
from dataclasses import asdict, dataclass, field
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from harness.fleet.board_client import resolve_nodes_snapshot_path, write_secure_json
from harness.policy.loader import load_policy_safe
from harness.policy.models import AgyisPolicy

UsageRunner = Callable[[Sequence[str], float], subprocess.CompletedProcess[str]]

DEFAULT_QUOTA_CACHE_TTL_S: float = 60.0
MAX_QUOTA_CACHE_BYTES: int = 65536
_MAX_MEM_CACHE_ENTRIES: int = 16
_MAX_FUTURE_SKEW_S: float = 5.0

_QUOTA_CACHE_LOCK = threading.Lock()
_QUOTA_MEM_CACHE: OrderedDict[str, Tuple[Tuple[int, int, int], float, Tuple["QuotaPoolSnapshot", ...]]] = OrderedDict()

_EFFORT_DOWNGRADE_MAP: Dict[str, str] = {
    "xhigh": "medium",
    "high": "medium",
    "medium": "medium",
    "low": "low",
}

_THIRD_PARTY_MODEL_RE = re.compile(
    r"(?:^|[^a-z0-9])(claude|sonnet|opus|anthropic|gpt|o3|o4|openai|3p|third[_-]?party)(?:$|[^a-z0-9])",
    re.IGNORECASE,
)


def infer_quota_pool(model: Optional[str]) -> str:
    """Infer target quota pool ('3p' for explicit 3P/Claude/OpenAI models, else 'gemini')."""
    raw = (model or "").strip().lower()
    if not raw or raw == "inherit":
        return "gemini"
    return "3p" if _THIRD_PARTY_MODEL_RE.search(raw) else "gemini"


def _is_gemini_pool_name(pool_name: str) -> bool:
    return "gemini" in pool_name.lower()


def _is_3p_pool_name(pool_name: str) -> bool:
    low = pool_name.lower()
    return bool(_THIRD_PARTY_MODEL_RE.search(low))


def _compute_pool_headroom(pools: Sequence["QuotaPoolSnapshot"]) -> Tuple[Optional[float], Optional[float]]:
    gem_vals = [p.remaining_pct for p in pools if _is_gemini_pool_name(p.pool)]
    tp_vals = [p.remaining_pct for p in pools if _is_3p_pool_name(p.pool)]
    return (min(gem_vals) if gem_vals else None, min(tp_vals) if tp_vals else None)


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
    target_pool: str = "gemini"
    gemini_remaining_pct: Optional[float] = None
    third_party_remaining_pct: Optional[float] = None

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


def resolve_quota_cache_path(cache_path: Optional[Union[str, Path]] = None) -> Path:
    """Resolve `fleet_quota_cache.json` beside `fleet_nodes.json` (preserving symlinks for O_NOFOLLOW checks)."""
    if cache_path is not None and str(cache_path).strip():
        return Path(str(cache_path).strip()).expanduser()
    return resolve_nodes_snapshot_path(None, for_write=True).parent / "fleet_quota_cache.json"


def clear_quota_cache() -> None:
    """Clear the bounded in-memory quota cache."""
    with _QUOTA_CACHE_LOCK:
        _QUOTA_MEM_CACHE.clear()


def _resolve_cache_ttl(cache_ttl_s: Optional[float]) -> float:
    if cache_ttl_s is not None:
        val = float(cache_ttl_s)
        return val if math.isfinite(val) and val > 0.0 else 0.0
    raw_env = (os.environ.get("AGYIS_QUOTA_CACHE_TTL_S") or "").strip()
    if raw_env:
        try:
            env_val = float(raw_env)
            if math.isfinite(env_val):
                return max(0.0, env_val)
        except ValueError:
            pass
    return DEFAULT_QUOTA_CACHE_TTL_S


def _put_mem_cache(
    cache_key: str,
    file_sig: Tuple[int, int, int],
    cached_at: float,
    pools: Tuple[QuotaPoolSnapshot, ...],
) -> None:
    with _QUOTA_CACHE_LOCK:
        _QUOTA_MEM_CACHE[cache_key] = (file_sig, cached_at, pools)
        _QUOTA_MEM_CACHE.move_to_end(cache_key)
        while len(_QUOTA_MEM_CACHE) > _MAX_MEM_CACHE_ENTRIES:
            _QUOTA_MEM_CACHE.popitem(last=False)


def _evict_mem_cache(cache_key: str) -> None:
    with _QUOTA_CACHE_LOCK:
        _QUOTA_MEM_CACHE.pop(cache_key, None)


def _parse_cached_pools(raw_pools: Any) -> Optional[Tuple[QuotaPoolSnapshot, ...]]:
    if not isinstance(raw_pools, list) or not raw_pools:
        return None
    parsed: List[QuotaPoolSnapshot] = []
    for item in raw_pools:
        if not isinstance(item, dict):
            return None
        name, rem, reset_t = item.get("pool"), item.get("remaining_pct"), item.get("reset_time")
        if (
            not isinstance(name, str)
            or not name.strip()
            or not _is_real_number(rem)
            or (reset_t is not None and not isinstance(reset_t, str))
        ):
            return None
        pct = float(rem)
        if not math.isfinite(pct) or not (0.0 <= pct <= 100.0):
            return None
        parsed.append(QuotaPoolSnapshot(pool=name.strip(), remaining_pct=round(pct, 2), reset_time=reset_t or None))
    return tuple(parsed)


def _read_quota_cache(
    path: Path, *, ttl_s: float, now_epoch: float
) -> Optional[Tuple[float, Tuple[QuotaPoolSnapshot, ...]]]:
    """Read warm quota pools from bounded in-memory or 0600 O_NOFOLLOW disk cache within TTL."""
    if ttl_s <= 0.0:
        return None
    cache_key = os.path.abspath(str(path))
    try:
        st = os.lstat(path)
    except OSError:
        _evict_mem_cache(cache_key)
        return None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or not (0 < st.st_size <= MAX_QUOTA_CACHE_BYTES):
        _evict_mem_cache(cache_key)
        return None
    file_sig = (st.st_ino, st.st_mtime_ns, st.st_size)

    with _QUOTA_CACHE_LOCK:
        mem_hit = _QUOTA_MEM_CACHE.get(cache_key)
        if mem_hit is not None and mem_hit[0] == file_sig:
            if -_MAX_FUTURE_SKEW_S <= (now_epoch - mem_hit[1]) <= ttl_s:
                _QUOTA_MEM_CACHE.move_to_end(cache_key)
                return mem_hit[1], mem_hit[2]
            _QUOTA_MEM_CACHE.pop(cache_key, None)
            return None

    fd = -1
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode) or not (0 < fst.st_size <= MAX_QUOTA_CACHE_BYTES):
            return None
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = -1
            raw_text = fh.read(MAX_QUOTA_CACHE_BYTES + 1)
    except (OSError, UnicodeDecodeError):
        return None
    finally:
        if fd >= 0:
            os.close(fd)

    if len(raw_text) > MAX_QUOTA_CACHE_BYTES:
        return None
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or data.get("raw_ok") is not True or not _is_real_number(data.get("cached_at_epoch")):
        return None
    cached_at = float(data["cached_at_epoch"])
    if not math.isfinite(cached_at) or not (-_MAX_FUTURE_SKEW_S <= (now_epoch - cached_at) <= ttl_s):
        return None
    pools_tuple = _parse_cached_pools(data.get("pools"))
    if pools_tuple is None:
        return None
    _put_mem_cache(cache_key, file_sig, cached_at, pools_tuple)
    return cached_at, pools_tuple


def _write_quota_cache(path: Path, pools: Sequence[QuotaPoolSnapshot], *, cached_at_epoch: float) -> None:
    """Atomically persist real quota pools (`0600`, symlink-rejecting) and update bounded memory cache."""
    if not pools:
        return
    payload = {"cached_at_epoch": float(cached_at_epoch), "pools": [p.to_dict() for p in pools], "raw_ok": True}
    try:
        write_secure_json(path, payload)
        st = os.lstat(path)
    except OSError:
        return
    if stat.S_ISREG(st.st_mode):
        _put_mem_cache(os.path.abspath(str(path)), (st.st_ino, st.st_mtime_ns, st.st_size), float(cached_at_epoch), tuple(pools))


def _fail_open_snap(warning: str, raw: Any = None) -> Dict[str, Any]:
    return {"available": False, "pools": [], "raw": raw, "warning": warning, "cached": False}


def poll_agy_usage(
    *,
    runner: Optional[UsageRunner] = None,
    agy_bin: Optional[str] = None,
    timeout: float = 15.0,
    use_cache: Optional[bool] = None,
    refresh: bool = False,
    cache_ttl_s: Optional[float] = None,
    cache_path: Optional[Union[str, Path]] = None,
    now_fn: Optional[Callable[[], float]] = None,
) -> Dict[str, Any]:
    """Poll `$0`-token `agy usage --json` cleanly with 60s TTL cache, failing open when unavailable."""
    eff_ttl = _resolve_cache_ttl(cache_ttl_s)
    cache_enabled = (eff_ttl > 0.0) and (bool(use_cache) if use_cache is not None else (runner is None))
    clock = now_fn or time.time
    eff_cache_path = resolve_quota_cache_path(cache_path) if cache_enabled else None

    if cache_enabled and not refresh and eff_cache_path is not None:
        hit = _read_quota_cache(eff_cache_path, ttl_s=eff_ttl, now_epoch=float(clock()))
        if hit is not None:
            cached_at, cached_pools = hit
            return {"available": True, "pools": list(cached_pools), "raw": None, "warning": None, "cached": True, "cached_at_epoch": cached_at}

    eff_bin = agy_bin or shutil.which("agy") or "agy"
    cmd = [eff_bin, "usage", "--json"]
    exec_fn = runner or _default_usage_runner
    try:
        proc = exec_fn(cmd, timeout)
    except (FileNotFoundError, OSError, subprocess.SubprocessError) as exc:
        return _fail_open_snap(f"agy usage unavailable ({exc}); failing open.")

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:200]
        return _fail_open_snap(f"agy usage exited {proc.returncode} ({detail}); failing open.")

    raw_stdout = (proc.stdout or "").strip()
    if not raw_stdout:
        return _fail_open_snap("agy usage returned empty output; failing open.")
    try:
        parsed = json.loads(raw_stdout)
    except json.JSONDecodeError as exc:
        return _fail_open_snap(f"agy usage returned invalid JSON ({exc}); failing open.", raw=raw_stdout[:200])

    pools = parse_usage_payload(parsed)
    if not pools:
        return _fail_open_snap("agy usage JSON contained no recognizable remaining quota pools; failing open.", raw=parsed)
    if cache_enabled and eff_cache_path is not None:
        _write_quota_cache(eff_cache_path, pools, cached_at_epoch=float(clock()))
    return {"available": True, "pools": pools, "raw": parsed, "warning": None, "cached": False}


def evaluate_quota_gate(
    *,
    policy: Optional[AgyisPolicy] = None,
    workspace_root: Optional[Any] = None,
    requested_effort: Optional[str] = None,
    pool_filter: Optional[str] = None,
    model: Optional[str] = None,
    force: bool = False,
    runner: Optional[UsageRunner] = None,
    usage_snapshot: Optional[Dict[str, Any]] = None,
    use_cache: Optional[bool] = None,
    refresh: bool = False,
    cache_ttl_s: Optional[float] = None,
    cache_path: Optional[Union[str, Path]] = None,
    now_fn: Optional[Callable[[], float]] = None,
) -> QuotaGateResult:
    """Evaluate pool-aware tiered soft-warn and hard-floor quota policy before dispatch."""
    eff_policy = policy if policy is not None else load_policy_safe(workspace_root=workspace_root)
    if pool_filter and pool_filter.strip():
        target_pool = infer_quota_pool(pool_filter)
    else:
        target_pool = infer_quota_pool(model)

    if target_pool == "3p":
        soft_pct = float(eff_policy.fleet.third_party_soft_warn_pct)
        hard_pct = float(eff_policy.fleet.third_party_hard_floor_pct)
    else:
        soft_pct = float(eff_policy.fleet.quota_soft_warn_pct)
        hard_pct = float(eff_policy.fleet.quota_hard_floor_pct)

    snap = (
        usage_snapshot
        if usage_snapshot is not None
        else poll_agy_usage(
            runner=runner,
            use_cache=use_cache,
            refresh=refresh,
            cache_ttl_s=cache_ttl_s,
            cache_path=cache_path,
            now_fn=now_fn,
        )
    )
    gemini_rem: Optional[float] = None
    tp_rem: Optional[float] = None

    def _verdict(
        decision: str,
        allowed: bool,
        *,
        remaining_pct: Optional[float],
        recommended_effort: Optional[str],
        downgraded: bool = False,
        forced: bool = False,
        fail_open: bool = False,
        pools_val: Optional[List[QuotaPoolSnapshot]] = None,
        warnings: Optional[List[str]] = None,
        reason: str = "",
    ) -> QuotaGateResult:
        eff_warnings = list(warnings or [])
        if (
            target_pool == "3p"
            and gemini_rem is not None
            and tp_rem is not None
            and gemini_rem >= tp_rem + 15.0
        ):
            adv = (
                f"Gemini-first advisory: 3P model requested while Gemini has more headroom "
                f"({gemini_rem:.1f}% vs {tp_rem:.1f}% 3P; 12x-48x larger pool, $0 cache writes)."
            )
            eff_warnings.append(adv)
        return QuotaGateResult(
            decision=decision,
            allowed=allowed,
            remaining_pct=remaining_pct,
            soft_warn_pct=soft_pct,
            hard_floor_pct=hard_pct,
            requested_effort=requested_effort,
            recommended_effort=recommended_effort,
            downgraded=downgraded,
            forced=forced,
            fail_open=fail_open,
            pools=pools_val or [],
            warnings=eff_warnings,
            reason=reason,
            target_pool=target_pool,
            gemini_remaining_pct=gemini_rem,
            third_party_remaining_pct=tp_rem,
        )

    if not snap.get("available"):
        warn = str(snap.get("warning") or "agy usage unavailable; failing open.")
        return _verdict(
            "allow", True, remaining_pct=None, recommended_effort=requested_effort,
            forced=force, fail_open=True, warnings=[warn], reason=warn,
        )

    pools: List[QuotaPoolSnapshot] = list(snap.get("pools") or [])
    gemini_rem, tp_rem = _compute_pool_headroom(pools)
    filtered = pools
    if pool_filter and pool_filter.strip():
        needle = pool_filter.strip().lower()
        matched = [p for p in pools if needle in p.pool.lower()]
        if matched:
            filtered = matched
    elif target_pool == "3p":
        matched = [p for p in pools if _is_3p_pool_name(p.pool)]
        if matched:
            filtered = matched
    else:
        matched = [p for p in pools if _is_gemini_pool_name(p.pool)]
        if matched:
            filtered = matched

    min_pool = min(filtered, key=lambda p: p.remaining_pct)
    rem = min_pool.remaining_pct
    if rem >= soft_pct:
        return _verdict(
            "allow", True, remaining_pct=rem, recommended_effort=requested_effort, pools_val=pools,
            reason=f"Quota healthy ({rem:.1f}% remaining in '{min_pool.pool}' >= {soft_pct:.1f}%).",
        )

    rec_effort, did_downgrade = downgrade_effort(requested_effort)
    if rem >= hard_pct:
        msg = (
            f"Quota soft-warn: {rem:.1f}% remaining in '{min_pool.pool}' "
            f"(below {soft_pct:.1f}% threshold); recommending effort '{rec_effort}'"
            + (f" (downgraded from '{requested_effort}')." if did_downgrade and requested_effort else ".")
        )
        return _verdict(
            "soft_warn", True, remaining_pct=rem, recommended_effort=rec_effort,
            downgraded=did_downgrade, pools_val=pools, warnings=[msg], reason=msg,
        )

    if force:
        msg = (
            f"Quota hard-floor bypassed via --force: {rem:.1f}% remaining in '{min_pool.pool}' "
            f"(< {hard_pct:.1f}% floor); recommending effort '{rec_effort}'."
        )
        return _verdict(
            "allow_forced", True, remaining_pct=rem, recommended_effort=rec_effort,
            downgraded=did_downgrade, forced=True, pools_val=pools, warnings=[msg], reason=msg,
        )

    block_msg = (
        f"Quota hard-floor blocked dispatch: {rem:.1f}% remaining in '{min_pool.pool}' "
        f"is below {hard_pct:.1f}% hard floor. Wait for quota reset or pass --force to override."
    )
    return _verdict(
        "block", False, remaining_pct=rem, recommended_effort=rec_effort,
        downgraded=did_downgrade, pools_val=pools, warnings=[block_msg], reason=block_msg,
    )


__all__ = [
    "DEFAULT_QUOTA_CACHE_TTL_S",
    "MAX_QUOTA_CACHE_BYTES",
    "QuotaGateResult",
    "QuotaPoolSnapshot",
    "UsageRunner",
    "clear_quota_cache",
    "downgrade_effort",
    "evaluate_quota_gate",
    "infer_quota_pool",
    "parse_usage_payload",
    "poll_agy_usage",
    "resolve_quota_cache_path",
]
