# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hot-vs-Cold A/B ROI aggregation and audit formatting for Regent Governor (ADR-037)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from harness.regent.state import resolve_regent_state_dir

_MODE_LABELS = {
    "hot_btw": "Hot /btw",
    "cold_sovereign": "Cold Sovereign",
    "other": "Other",
    "total": "Total",
}
_INT_FIELDS = (
    "watches",
    "ticks_total",
    "ticks_silent",
    "steers_sent",
    "steers_acked",
    "steers_resolved",
    "steers_ignored",
    "false_stalls_disproved",
    "self_successions",
    "input_tokens",
    "cache_read_tokens",
    "output_tokens",
)


def _empty_bucket() -> Dict[str, Any]:
    return {k: 0 for k in _INT_FIELDS}


def _read_json_dict(path: Path) -> Dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def _normalize_mode(raw_mode: Any) -> str:
    mode = str(raw_mode or "").strip().lower()
    if mode in ("hot_btw", "cold_sovereign"):
        return mode
    return "other"


def _finalize_bucket(bucket: Dict[str, Any]) -> Dict[str, Any]:
    ticks = int(bucket["ticks_total"])
    silent = int(bucket["ticks_silent"])
    sent = int(bucket["steers_sent"])
    resolved = int(bucket["steers_resolved"])
    inp = int(bucket["input_tokens"])
    cache = int(bucket["cache_read_tokens"])
    prompt_total = inp + cache
    return {
        **bucket,
        "silent_ratio_pct": round((100.0 * silent / ticks), 1) if ticks > 0 else 0.0,
        "resolution_rate_pct": round((100.0 * resolved / sent), 1) if sent > 0 else 0.0,
        "cache_hit_pct": round((100.0 * cache / prompt_total), 1) if prompt_total > 0 else 0.0,
        "tokens_per_tick": round((prompt_total / ticks), 1) if ticks > 0 else 0.0,
    }


def _collect_records(regent_dir: Path) -> List[tuple[Dict[str, Any], Dict[str, Any]]]:
    """Pairs persisted state and ledger dicts by target stem without exposing host paths."""
    states: Dict[str, Dict[str, Any]] = {}
    ledgers: Dict[str, Dict[str, Any]] = {}
    for p in regent_dir.iterdir():
        if not p.is_file():
            continue
        name = p.name
        if name.endswith(".state.json"):
            states[name[: -len(".state.json")]] = _read_json_dict(p)
        elif name.endswith("_state.json"):
            states[name[: -len("_state.json")]] = _read_json_dict(p)
        elif name.endswith(".ledger.json"):
            ledgers[name[: -len(".ledger.json")]] = _read_json_dict(p)
        elif name.endswith("_ledger.json"):
            ledgers[name[: -len("_ledger.json")]] = _read_json_dict(p)
    stems = sorted(set(states) | set(ledgers))
    return [(states.get(s, {}), ledgers.get(s, {})) for s in stems]


def _accumulate(bucket: Dict[str, Any], metrics: Dict[str, Any]) -> None:
    bucket["watches"] += 1
    bucket["ticks_total"] += int(metrics.get("ticks_total", 0) or 0)
    bucket["ticks_silent"] += int(metrics.get("ticks_silent", 0) or 0)
    bucket["steers_sent"] += int(metrics.get("steers_sent", 0) or 0)
    bucket["steers_acked"] += int(metrics.get("steers_acked", 0) or 0)
    bucket["steers_resolved"] += int(metrics.get("steers_resolved", 0) or 0)
    bucket["steers_ignored"] += int(metrics.get("steers_ignored", 0) or 0)
    bucket["false_stalls_disproved"] += int(metrics.get("false_stalls_disproved", 0) or 0)
    bucket["self_successions"] += int(metrics.get("self_successions", 0) or 0)
    bucket["input_tokens"] += int(metrics.get("regent_input_tokens", 0) or 0)
    bucket["cache_read_tokens"] += int(metrics.get("regent_cache_read_tokens", 0) or 0)
    bucket["output_tokens"] += int(metrics.get("regent_output_tokens", 0) or 0)


def aggregate_regent_roi(
    *,
    state_dir: Optional[Path] = None,
    include_active: bool = True,
) -> dict[str, Any]:
    """Scans persisted Regent state/ledger files read-only and aggregates A/B mode ROI."""
    regent_dir = resolve_regent_state_dir(state_dir)
    if not regent_dir.is_dir():
        return {
            "schema_version": 1,
            "include_active": bool(include_active),
            "modes": {
                "hot_btw": _finalize_bucket(_empty_bucket()),
                "cold_sovereign": _finalize_bucket(_empty_bucket()),
                "other": _finalize_bucket(_empty_bucket()),
            },
            "total": _finalize_bucket(_empty_bucket()),
        }

    buckets = {
        "hot_btw": _empty_bucket(),
        "cold_sovereign": _empty_bucket(),
        "other": _empty_bucket(),
    }
    total = _empty_bucket()

    for state, ledger in _collect_records(regent_dir):
        metrics = ledger.get("metrics") if isinstance(ledger.get("metrics"), dict) else {}
        is_retired = bool(
            state.get("retired")
            or state.get("retired_at")
            or str(state.get("status") or "").lower() == "retired"
            or metrics.get("retired_at")
        )
        if not include_active and not is_retired:
            continue
        mode = _normalize_mode(state.get("mode") or metrics.get("mode"))
        _accumulate(buckets[mode], metrics)
        _accumulate(total, metrics)

    return {
        "schema_version": 1,
        "include_active": bool(include_active),
        "modes": {k: _finalize_bucket(v) for k, v in buckets.items()},
        "total": _finalize_bucket(total),
    }


def format_regent_roi_table(report: dict[str, Any]) -> str:
    """Formats a compact A/B ROI comparison table with zero PII or raw host paths."""
    modes = report.get("modes") if isinstance(report.get("modes"), dict) else {}
    total = report.get("total") if isinstance(report.get("total"), dict) else _finalize_bucket(_empty_bucket())
    rows: List[tuple[str, Dict[str, Any]]] = [
        ("hot_btw", modes.get("hot_btw") or _finalize_bucket(_empty_bucket())),
        ("cold_sovereign", modes.get("cold_sovereign") or _finalize_bucket(_empty_bucket())),
    ]
    other = modes.get("other")
    if isinstance(other, dict) and int(other.get("watches", 0) or 0) > 0:
        rows.append(("other", other))
    rows.append(("total", total))

    lines = [
        "Regent A/B ROI Audit (Hot /btw vs Cold Sovereign)",
        "MODE            WATCHES  TICKS  SILENT%  STEERS  RESOLVE%  CACHE%  TOK/TICK  SUCC",
        "-" * 83,
    ]
    for key, stats in rows:
        label = _MODE_LABELS.get(key, key)
        lines.append(
            f"{label:<15} "
            f"{int(stats.get('watches', 0)):>7d}  "
            f"{int(stats.get('ticks_total', 0)):>5d}  "
            f"{float(stats.get('silent_ratio_pct', 0.0)):>6.1f}%  "
            f"{int(stats.get('steers_sent', 0)):>6d}  "
            f"{float(stats.get('resolution_rate_pct', 0.0)):>7.1f}%  "
            f"{float(stats.get('cache_hit_pct', 0.0)):>5.1f}%  "
            f"{float(stats.get('tokens_per_tick', 0.0)):>8.1f}  "
            f"{int(stats.get('self_successions', 0)):>4d}"
        )
    return "\n".join(lines)


def execute_cmd_audit_regent(args: argparse.Namespace) -> int:
    """CLI handler for `agyis audit regent [--json] [--state-dir PATH]`."""
    s_dir = getattr(args, "state_dir", None)
    report = aggregate_regent_roi(state_dir=s_dir)
    if getattr(args, "json", False):
        print(json.dumps(report, indent=2))
    else:
        print(format_regent_roi_table(report))
    return 0


__all__ = [
    "aggregate_regent_roi",
    "execute_cmd_audit_regent",
    "format_regent_roi_table",
]
