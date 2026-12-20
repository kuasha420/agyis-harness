# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared wrapper for `agy plugin validate --strict --json` (release & doctor gates)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
from typing import Any, Dict, List


def _is_note_finding(item: Any) -> bool:
    """Return True only when a validator finding explicitly carries severity 'note'."""
    if not isinstance(item, dict):
        return False
    sev = str(item.get("severity") or "").strip().lower()
    return sev == "note"


def run_agy_plugin_validate(
    workspace_root: Path,
    *,
    strict: bool = True,
    timeout: float = 10.0,
) -> Dict[str, Any]:
    """Run `agy plugin validate <root> --strict --json` when `agy` is installed and plugin.json exists.

    Treats `returncode == 0` with `note`-only findings (e.g. missing optional logo) as `PASS`,
    while failing on any non-zero exit code or any non-`note` finding (`warning`, `error`, or missing severity).
    """
    root = Path(workspace_root).resolve()
    if not (root / "plugin.json").is_file():
        return {
            "status": "SKIPPED",
            "available": False,
            "reason": "no_plugin_manifest",
            "findings": [],
            "blocking_findings": [],
        }
    agy_bin = shutil.which("agy")
    if not agy_bin:
        return {
            "status": "SKIPPED",
            "available": False,
            "reason": "agy_not_installed",
            "findings": [],
            "blocking_findings": [],
        }
    cmd = [agy_bin, "plugin", "validate", str(root), "--json"]
    if strict:
        cmd.insert(4, "--strict")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except (subprocess.SubprocessError, OSError) as exc:
        return {
            "status": "FAIL",
            "available": True,
            "exit_code": 1,
            "error": str(exc),
            "findings": [],
            "blocking_findings": [],
        }
    parsed: Dict[str, Any] = {}
    raw_out = (proc.stdout or "").strip()
    if raw_out:
        try:
            obj = json.loads(raw_out)
            if isinstance(obj, dict):
                parsed = obj
        except json.JSONDecodeError:
            pass
    findings: List[Any] = parsed.get("findings") if isinstance(parsed.get("findings"), list) else []
    blocking_findings: List[Any] = [item for item in findings if not _is_note_finding(item)]
    ok = proc.returncode == 0 and len(blocking_findings) == 0
    return {
        "status": "PASS" if ok else "FAIL",
        "available": True,
        "exit_code": proc.returncode,
        "components": parsed.get("components") or {},
        "findings": findings,
        "blocking_findings": blocking_findings,
        "stderr": (proc.stderr or "").strip()[:500],
    }


__all__ = ["run_agy_plugin_validate"]
