# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Template catalog and renderer for right-sized run_workflow scripts (Issue #91)."""

from __future__ import annotations

from importlib import resources
from pathlib import Path
from typing import Any, Dict, List, Optional

from harness.utils.state import atomic_write_text

_ASSETS_PACKAGE = "harness.workflows.assets"

WORKFLOW_CATALOG: Dict[str, Dict[str, Any]] = {
    "re_triage_fanout": {
        "name": "re_triage_fanout",
        "asset": "re_triage_fanout.py.tmpl",
        "description": "Parallel RE target triage (flash, inherit) followed by synthesis.",
        "workspace_mode": "inherit",
        "phases": ["RE Triage Fan-Out", "Synthesis & Barrier Update"],
        "args": ["targets", "binary", "workspace"],
    },
    "cleanroom_4vec_audit": {
        "name": "cleanroom_4vec_audit",
        "asset": "cleanroom_4vec_audit.py.tmpl",
        "description": "4-vector parallel cleanroom audit with aggregated PASS/FAIL gate.",
        "workspace_mode": "inherit",
        "phases": ["4-Vector Cleanroom Audit", "Gate Aggregation"],
        "args": ["spec_paths", "impl_paths", "obligations_path", "workspace"],
    },
    "boost_tournament": {
        "name": "boost_tournament",
        "asset": "boost_tournament.py.tmpl",
        "description": "Parallel isolated candidate approaches (share) with reviewer winner adjudication.",
        "workspace_mode": "share",
        "phases": ["Tournament Candidates", "Adjudicate Winner"],
        "args": ["task", "approaches", "verify_cmd"],
    },
}


def list_workflows() -> List[Dict[str, Any]]:
    """Returns metadata entries for all built-in run_workflow templates."""
    return [
        {
            "name": meta["name"],
            "asset": meta["asset"],
            "description": meta["description"],
            "workspace_mode": meta["workspace_mode"],
            "phases": list(meta["phases"]),
            "args": list(meta["args"]),
        }
        for meta in WORKFLOW_CATALOG.values()
    ]


def load_workflow_source(name: str) -> str:
    """Loads raw .py.tmpl source for a named workflow via importlib.resources."""
    meta = WORKFLOW_CATALOG.get(name)
    if meta is None:
        valid = ", ".join(WORKFLOW_CATALOG)
        raise KeyError(f"Unknown workflow template '{name}'. Valid templates: {valid}")
    asset_ref = resources.files(_ASSETS_PACKAGE).joinpath(meta["asset"])
    return asset_ref.read_text(encoding="utf-8")


def render_workflow(
    name: str,
    out_path: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """Renders a named workflow template, optionally writing it atomically to disk."""
    meta = WORKFLOW_CATALOG.get(name)
    if meta is None:
        valid = ", ".join(WORKFLOW_CATALOG)
        raise KeyError(f"Unknown workflow template '{name}'. Valid templates: {valid}")
    source = load_workflow_source(name)
    byte_count = len(source.encode("utf-8"))
    if out_path is None:
        return {
            "name": name,
            "asset": meta["asset"],
            "written": False,
            "bytes": byte_count,
            "source": source,
        }
    dest = Path(out_path)
    atomic_write_text(dest, source, encoding="utf-8", reject_symlink=True)
    return {
        "name": name,
        "asset": meta["asset"],
        "written": True,
        "out_path": str(dest),
        "bytes": byte_count,
    }


__all__ = [
    "WORKFLOW_CATALOG",
    "list_workflows",
    "load_workflow_source",
    "render_workflow",
]
