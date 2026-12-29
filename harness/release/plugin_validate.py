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
import sys
import tempfile
from typing import Any, Dict, List, Optional

from harness.utils.fs_links import resolve_git_symlink_stub


def _is_note_finding(item: Any) -> bool:
    """Return True only when a validator finding explicitly carries severity 'note'."""
    if not isinstance(item, dict):
        return False
    sev = str(item.get("severity") or "").strip().lower()
    return sev == "note"


_STUB_VALIDATED_ITEMS: tuple[str, ...] = (
    "plugin.json",
    "hooks.json",
    "mcp_config.json",
    "assets",
    "themes",
    "skills",
    "rules",
    "sidecars",
)


def _has_windows_git_symlink_stubs(root: Path) -> bool:
    """Return True when top-level plugin entries are Windows Git non-symlink text stubs."""
    for name in ("hooks.json", "mcp_config.json", "skills", "rules"):
        cand = root / name
        if cand.is_file() and not cand.is_symlink():
            if resolve_git_symlink_stub(cand, base_dir=root) != cand:
                return True
    return False


def _stage_dereferenced_plugin_tree(root: Path, stage_dir: Path) -> None:
    """Copy top-level plugin manifest items into ``stage_dir`` with Git text stubs dereferenced."""
    for name in _STUB_VALIDATED_ITEMS:
        cand = root / name
        if not cand.exists():
            continue
        eff = resolve_git_symlink_stub(cand, base_dir=root)
        dst = stage_dir / name
        if eff.is_dir():
            shutil.copytree(eff, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        elif eff.is_file():
            shutil.copy2(eff, dst)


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
    tmp_ctx: Optional[tempfile.TemporaryDirectory[str]] = None
    target_root = root
    if sys.platform == "win32" and _has_windows_git_symlink_stubs(root):
        tmp_ctx = tempfile.TemporaryDirectory(prefix="agyis_plugin_validate_")
        target_root = Path(tmp_ctx.name)
        _stage_dereferenced_plugin_tree(root, target_root)
    cmd = [agy_bin, "plugin", "validate", str(target_root), "--json"]
    if strict:
        cmd.insert(4, "--strict")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except (subprocess.SubprocessError, OSError) as exc:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()
        return {
            "status": "FAIL",
            "available": True,
            "exit_code": 1,
            "error": str(exc),
            "findings": [],
            "blocking_findings": [],
        }
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()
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
