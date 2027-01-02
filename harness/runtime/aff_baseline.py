# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Function-level complexity ratchet & grandfathered baseline management for AFF v2."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from harness.utils.state import atomic_write_json

from .aff_models import (
    MAX_FUNCTION_CC,
    MAX_FUNCTION_LINES,
    WARN_FUNCTION_LINES,
    SmellDefect,
)

DEFAULT_AFF_BASELINE_REL_PATH = ".agyis/aff_baseline.json"


def _rel_posix_path(root_path: Path, py_file: Path) -> str:
    """Return repo-relative POSIX path for py_file."""
    try:
        return py_file.relative_to(root_path).as_posix()
    except ValueError:
        return py_file.as_posix()


def _is_valid_entry(val: Any) -> bool:
    """Validate a single baseline entry dict with integer loc and cc."""
    if not isinstance(val, dict):
        return False
    loc = val.get("loc")
    cc = val.get("cc")
    return (
        isinstance(loc, int)
        and not isinstance(loc, bool)
        and loc >= 0
        and isinstance(cc, int)
        and not isinstance(cc, bool)
        and cc >= 0
    )


def load_aff_baseline(baseline_path: Path) -> Optional[Dict[str, Dict[str, int]]]:
    """Load AFF v2 complexity baseline. Returns None if missing, {} if corrupt/invalid (fail-closed)."""
    if not baseline_path.exists():
        return None
    if not baseline_path.is_file():
        return {}
    try:
        payload = json.loads(baseline_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    if not isinstance(payload, dict) or payload.get("schema_version") != 2:
        return {}
    entries = payload.get("entries")
    if not isinstance(entries, dict):
        return {}
    validated: Dict[str, Dict[str, int]] = {}
    for key, val in entries.items():
        if not isinstance(key, str) or not _is_valid_entry(val):
            return {}
        validated[key] = {"loc": int(val["loc"]), "cc": int(val["cc"])}
    return validated


def _collect_current_function_map(
    root_path: Path,
    py_files: List[Path],
    facts_by_file: Dict[Path, Dict[str, Any]],
) -> Dict[str, Tuple[str, str, int, int, int]]:
    """Map '<rel_posix>::<qualname>' -> (rel_posix, qualname, lineno, loc, cc)."""
    func_map: Dict[str, Tuple[str, str, int, int, int]] = {}
    for py_file in py_files:
        facts = facts_by_file.get(py_file)
        if not facts or facts.get("parse_defect") or facts.get("exempt"):
            continue
        rel_posix = _rel_posix_path(root_path, py_file)
        for qualname, lineno, loc, cc in facts.get("functions", ()):
            key = f"{rel_posix}::{qualname}"
            cur_lineno, cur_loc, cur_cc = int(lineno), int(loc), int(cc)
            prev = func_map.get(key)
            if prev is None:
                func_map[key] = (rel_posix, qualname, cur_lineno, cur_loc, cur_cc)
            else:
                max_loc = max(prev[3], cur_loc)
                max_cc = max(prev[4], cur_cc)
                best_lineno = cur_lineno if (cur_loc, cur_cc) > (prev[3], prev[4]) else prev[2]
                func_map[key] = (rel_posix, qualname, best_lineno, max_loc, max_cc)
    return func_map


def evaluate_function_complexity(
    root_path: Path,
    py_files: List[Path],
    facts_by_file: Dict[Path, Dict[str, Any]],
    baseline_entries: Optional[Dict[str, Dict[str, int]]],
    strict_no_baseline: bool = False,
) -> Tuple[List[SmellDefect], int, int]:
    """Evaluate per-function LOC/CC budgets against optional grandfathered baseline."""
    smells: List[SmellDefect] = []
    grandfathered_count = 0
    stale_baseline_count = 0

    func_map = _collect_current_function_map(root_path, py_files, facts_by_file)
    for key, (rel_posix, qualname, lineno, loc, cc) in func_map.items():
        if loc <= WARN_FUNCTION_LINES and cc <= MAX_FUNCTION_CC:
            continue
        if loc <= MAX_FUNCTION_LINES and cc <= MAX_FUNCTION_CC:
            smells.append(
                SmellDefect(
                    rel_posix,
                    lineno,
                    "FUNCTION_COMPLEXITY",
                    "WARNING",
                    f"Function '{qualname}' exceeds advisory {WARN_FUNCTION_LINES}-line budget (LOC={loc}; hard limit {MAX_FUNCTION_LINES}).",
                    f"Consider decomposing function into focused helpers <= {WARN_FUNCTION_LINES} LOC (hard limit {MAX_FUNCTION_LINES}).",
                )
            )
            continue
        if strict_no_baseline or baseline_entries is None or key not in baseline_entries:
            smells.append(
                SmellDefect(
                    rel_posix,
                    lineno,
                    "FUNCTION_COMPLEXITY",
                    "MAJOR",
                    f"Function '{qualname}' exceeds complexity budget (LOC={loc} > {MAX_FUNCTION_LINES} or CC={cc} > {MAX_FUNCTION_CC}).",
                    f"Decompose function into focused helpers with <= {MAX_FUNCTION_LINES} LOC and <= {MAX_FUNCTION_CC} cyclomatic complexity.",
                )
            )
            continue
        base = baseline_entries[key]
        if loc > base["loc"] or cc > base["cc"]:
            smells.append(
                SmellDefect(
                    rel_posix,
                    lineno,
                    "COMPLEXITY_REGRESSION",
                    "MAJOR",
                    f"Function '{qualname}' regressed above baseline (LOC={loc} > {base['loc']} or CC={cc} > {base['cc']}).",
                    "Refactor function back within or below its grandfathered baseline.",
                )
            )
        else:
            grandfathered_count += 1

    if baseline_entries:
        for key, base in baseline_entries.items():
            cur = func_map.get(key)
            if cur is None:
                stale_baseline_count += 1
                continue
            _, _, _, loc, cc = cur
            if (loc <= MAX_FUNCTION_LINES and cc <= MAX_FUNCTION_CC) or (loc < base["loc"] or cc < base["cc"]):
                stale_baseline_count += 1

    return smells, grandfathered_count, stale_baseline_count


def _build_baseline_payload(entries: Dict[str, Dict[str, int]]) -> Dict[str, Any]:
    """Construct deterministic v2 baseline JSON payload."""
    sorted_entries = {k: {"loc": entries[k]["loc"], "cc": entries[k]["cc"]} for k in sorted(entries)}
    return {
        "schema_version": 2,
        "thresholds": {
            "max_function_lines": MAX_FUNCTION_LINES,
            "max_function_cc": MAX_FUNCTION_CC,
        },
        "entries": sorted_entries,
    }


def update_aff_baseline(
    root_path: Path,
    py_files: List[Path],
    facts_by_file: Dict[Path, Dict[str, Any]],
    baseline_path: Path,
) -> Dict[str, Any]:
    """Initialize or shrink-ratchet the AFF v2 function complexity baseline."""
    func_map = _collect_current_function_map(root_path, py_files, facts_by_file)
    violations: Dict[str, Dict[str, int]] = {
        key: {"loc": loc, "cc": cc}
        for key, (_, _, _, loc, cc) in func_map.items()
        if loc > MAX_FUNCTION_LINES or cc > MAX_FUNCTION_CC
    }

    if not baseline_path.exists():
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(baseline_path, _build_baseline_payload(violations))
        return {
            "ok": True,
            "mode": "initialized",
            "before": 0,
            "after": len(violations),
            "removed": 0,
            "tightened": 0,
            "path": str(baseline_path),
        }

    existing = load_aff_baseline(baseline_path)
    if existing is None:
        existing = {}

    regressions: List[Dict[str, Any]] = []
    for key in sorted(violations):
        cur = violations[key]
        if key not in existing:
            regressions.append({"key": key, "reason": "unbaselined", "loc": cur["loc"], "cc": cur["cc"]})
            continue
        base = existing[key]
        if cur["loc"] > base["loc"] or cur["cc"] > base["cc"]:
            regressions.append({
                "key": key,
                "reason": "regression",
                "loc": cur["loc"],
                "cc": cur["cc"],
                "baseline_loc": base["loc"],
                "baseline_cc": base["cc"],
            })

    if regressions:
        return {
            "ok": False,
            "mode": "rejected",
            "regressions": regressions,
            "path": str(baseline_path),
        }

    new_entries: Dict[str, Dict[str, int]] = {}
    removed = 0
    tightened = 0
    for key in sorted(existing):
        if key not in violations:
            removed += 1
            continue
        base = existing[key]
        cur = violations[key]
        new_loc = min(cur["loc"], base["loc"])
        new_cc = min(cur["cc"], base["cc"])
        if new_loc < base["loc"] or new_cc < base["cc"]:
            tightened += 1
        new_entries[key] = {"loc": new_loc, "cc": new_cc}

    atomic_write_json(baseline_path, _build_baseline_payload(new_entries))
    return {
        "ok": True,
        "mode": "shrunk",
        "before": len(existing),
        "after": len(new_entries),
        "removed": removed,
        "tightened": tightened,
        "path": str(baseline_path),
    }
