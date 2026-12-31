#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Deterministic X-Ray Showcase & 4-Ring Fleet Metrics Exporter (`website/data/xray.json`).

Pure-stdlib builder producing the canonical v2.2 "X-Ray" benchmark dataset:
- Turn-0 fixed-prefix archetypes (Desktop root, self subagent, swarm worker, fork)
- 300s KV cache TTL curves (Gemini vs 3P Claude 5.5 + live empirical markers)
- 5-file paired 3-layer read_file compactor benchmarks (-83.19% / -97.79% / -99.52%)
- Canonical 22.66 ms warm `agyis code` SQLite+FTS5 index benchmark
- 4-Ring Fleet topology across Linux, macOS Apple Silicon, and Windows 11 with 9 `fleet_*` MCP tools
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_fleet_mcp_tool_names() -> List[str]:
    """Read live sorted `FLEET_MCP_TOOL_NAMES` from harness (ADR-014: pipeline -> harness allowed)."""
    from harness.fleet.mcp_tools import FLEET_MCP_TOOL_NAMES

    return sorted(FLEET_MCP_TOOL_NAMES)


def _read_version(repo_root: Path) -> str:
    import tomllib

    py_file = repo_root / "pyproject.toml"
    if not py_file.is_file():
        return "2.2.0"
    try:
        doc = tomllib.loads(py_file.read_text(encoding="utf-8", errors="replace"))
        ver = doc.get("project", {}).get("version")
        if isinstance(ver, str) and ver.strip():
            return ver.strip()
    except (tomllib.TOMLDecodeError, ValueError):
        pass
    return "2.2.0"


def build_xray_metrics_payload(repo_root: Optional[Path] = None) -> Dict[str, Any]:
    """Build deterministic, timestamp-free, privacy-safe payload for website/data/xray.json."""
    root = Path(repo_root).resolve() if repo_root else REPO_ROOT
    fleet_tools = _load_fleet_mcp_tool_names()
    version = _read_version(root)

    return {
        "schema_version": "1.0.0",
        "era": {
            "id": "xray",
            "version": version,
            "codename": "X-Ray",
            "theme_pair": ["Radiograph Obsidian", "Clinical Lightbox"],
        },
        "constants": {
            "claude_tool_floor_tokens": 8883,
            "gemini_delta_floor_tokens": 2050,
            "ttl_hard_cliff_seconds": 300,
            "code_index_warm_ms": 22.66,
            "fleet_mcp_tools_count": len(fleet_tools),
            "peer_wakeup_latency_ms": 40,
            "idle_wakeup_cost_usd": 0.0,
            "skills_before": 35,
            "skills_after": 31,
            "os_support": ["linux", "macos-arm64", "windows-11"],
        },
        "fleet_mcp_tools": fleet_tools,
        "code_index": {
            "warm_latency_ms": 22.66,
            "engine": "SQLite + FTS5",
            "zero_deps": True,
            "db_path_rel": ".agyis/code_index.db",
        },
        "turn0_archetypes": {
            "desktop": {
                "title": "Top-Level Desktop Root (n=51)",
                "gemini_median": 38236,
                "claude_median": 51680,
                "claude_cache_t0": 8883,
                "gemini_cache_t0": 0,
                "skill_savings_ratio": 0.34,
                "segments": [
                    {"id": "tools", "gemini": 11263, "claude": 15220, "share_label": "29.7%"},
                    {"id": "skills", "gemini": 10732, "claude": 14510, "share_label": "28.0%"},
                    {"id": "rules", "gemini": 4787, "claude": 6470, "share_label": "14.9%"},
                    {"id": "system", "gemini": 3500, "claude": 4730, "share_label": "9.6%"},
                    {"id": "subagents", "gemini": 3014, "claude": 4075, "share_label": "7.5%"},
                    {"id": "mcp", "gemini": 2602, "claude": 3515, "share_label": "6.5%"},
                    {"id": "plugins", "gemini": 1609, "claude": 2175, "share_label": "3.8%"},
                    {"id": "cid", "gemini": 729, "claude": 985, "share_label": "CID"},
                ],
            },
            "self": {
                "title": "self Subagent (n=508, 26.7% ctx)",
                "gemini_median": 33204,
                "claude_median": 44880,
                "claude_cache_t0": 8883,
                "gemini_cache_t0": 0,
                "skill_savings_ratio": 0.34,
                "segments": [
                    {"id": "tools", "gemini": 9636, "claude": 13020, "share_label": "27.6%"},
                    {"id": "skills", "gemini": 9066, "claude": 12255, "share_label": "28.7%"},
                    {"id": "rules", "gemini": 4787, "claude": 6470, "share_label": "17.0%"},
                    {"id": "system", "gemini": 3240, "claude": 4380, "share_label": "10.6%"},
                    {"id": "subagents", "gemini": 2802, "claude": 3785, "share_label": "8.4%"},
                    {"id": "mcp", "gemini": 2404, "claude": 3250, "share_label": "7.2%"},
                    {"id": "cid", "gemini": 1269, "claude": 1720, "share_label": "CID"},
                ],
            },
            "swarm": {
                "title": "Native Swarm Worker (n=490)",
                "gemini_median": 18478,
                "claude_median": 24281,
                "claude_cache_t0": 8883,
                "gemini_cache_t0": 0,
                "skill_savings_ratio": 0.28,
                "segments": [
                    {"id": "tools", "gemini": 7693, "claude": 8883, "share_label": "41.0%"},
                    {"id": "system", "gemini": 5578, "claude": 7940, "share_label": "29.6%"},
                    {"id": "skills", "gemini": 2979, "claude": 4450, "share_label": "17.9%"},
                    {"id": "rules", "gemini": 1376, "claude": 1960, "share_label": "11.0%"},
                    {"id": "cid", "gemini": 852, "claude": 1048, "share_label": "CID"},
                ],
            },
            "fork": {
                "title": "Forked Child Session (n=22, 0% history hit)",
                "gemini_median": 37586,
                "claude_median": 51190,
                "claude_cache_t0": 8883,
                "gemini_cache_t0": 0,
                "skill_savings_ratio": 0.34,
                "segments": [
                    {"id": "tools", "gemini": 11280, "claude": 8883, "share_label": "Floor"},
                    {"id": "skills", "gemini": 10732, "claude": 12910, "share_label": "Skills"},
                    {"id": "rules", "gemini": 4824, "claude": 5890, "share_label": "Rules"},
                    {"id": "system", "gemini": 4523, "claude": 5620, "share_label": "System"},
                    {"id": "cid", "gemini": 827, "claude": 1087, "share_label": "CID!"},
                    {"id": "history", "gemini": 18400, "claude": 16800, "share_label": "0% Hit"},
                ],
            },
        },
        "ttl_curves": {
            "gemini": [
                {"t": 0, "hit": 95.8, "cold": 0.4, "label": "0-10s (n=29,132)"},
                {"t": 20, "hit": 96.0, "cold": 0.8, "label": "10-30s (n=29,447)"},
                {"t": 45, "hit": 95.1, "cold": 1.5, "label": "30-60s (n=5,120)"},
                {"t": 90, "hit": 92.3, "cold": 3.9, "label": "1-2m (n=2,156)"},
                {"t": 180, "hit": 79.9, "cold": 14.8, "label": "2-4m (n=2,053)"},
                {"t": 270, "hit": 74.4, "cold": 22.5, "label": "4-5m (n=338)"},
                {"t": 300, "hit": 68.5, "cold": 29.0, "label": "300s boundary"},
                {"t": 420, "hit": 63.3, "cold": 36.1, "label": "5-10m (n=773, 55.1% survive)"},
                {"t": 600, "hit": 55.1, "cold": 44.9, "label": "10m survival tail"},
            ],
            "claude": [
                {"t": 0, "hit": 96.1, "cold": 0.0, "label": "0-10s (0/254 cold)"},
                {"t": 20, "hit": 96.8, "cold": 0.0, "label": "10-30s (0/101 cold)"},
                {"t": 45, "hit": 92.4, "cold": 0.0, "label": "30-60s (0/19 cold)"},
                {"t": 90, "hit": 94.6, "cold": 0.0, "label": "1-2m (0/17 cold)"},
                {"t": 180, "hit": 97.7, "cold": 0.0, "label": "2-4m (0/39 cold)"},
                {"t": 288.6, "hit": 97.98, "cold": 0.0, "label": "288.6s last warm (0/435 cold)"},
                {"t": 300, "hit": 96.5, "cold": 0.0, "label": "300.0s hard TTL wall"},
                {"t": 301, "hit": 4.0, "cold": 100.0, "label": ">300s: 18/18 hard eviction"},
                {"t": 600, "hit": 4.0, "cold": 100.0, "label": "5-10m: 8,883 tool floor only"},
            ],
            "live_markers": [
                {"t": 288.6, "hit": 97.98, "pool": "claude", "tag": "288.6s 3P warm (97.98%)"},
                {"t": 379.6, "hit": 91.3, "pool": "gemini", "tag": "379.6s gem-warm (91.3%)"},
                {"t": 391.2, "hit": 89.0, "pool": "gemini", "tag": "391.2s gem-follow (89.0%)"},
                {"t": 431.9, "hit": 95.9, "pool": "gemini", "tag": "431.9s live Gem (95.9%)"},
                {"t": 386.9, "hit": 24.6, "pool": "claude", "tag": "386.9s claude-warm -> 8,883 floor"},
            ],
        },
        "claude_pricing": {
            "sonnet": {"name": "Claude Sonnet 5.5", "uncached": 2.0, "write": 2.5, "read": 0.1},
            "opus": {"name": "Claude Opus 5.5", "uncached": 4.0, "write": 5.0, "read": 0.2},
        },
        "compactor_benchmarks": {
            "suite": "5-file paired benchmark",
            "layers": [
                {
                    "id": "raw",
                    "label": "Raw baseline",
                    "trigger": "No compaction",
                    "saved_pct": 0.0,
                    "latency_ms": 0.0,
                },
                {
                    "id": "l3",
                    "label": "L3 AST Fold",
                    "trigger": "Unsliced >16 KB code files",
                    "saved_pct": 83.19,
                    "latency_ms": 10.62,
                },
                {
                    "id": "l2",
                    "label": "L2 Unified Diff",
                    "trigger": "Changed file (<40% raw size)",
                    "saved_pct": 97.79,
                    "latency_ms": 2.66,
                },
                {
                    "id": "l1",
                    "label": "L1 Dedup Stub",
                    "trigger": "Unchanged file in active checkpoint",
                    "saved_pct": 99.52,
                    "latency_ms": 1.19,
                },
            ],
            "summary": {
                "l3_saved_pct": 83.19,
                "l2_saved_pct": 97.79,
                "l1_saved_pct": 99.52,
                "min_latency_ms": 1.19,
                "max_latency_ms": 10.62,
            },
        },
        "rings": [
            {
                "id": "ring1",
                "kicker": "Ring 1 · Inward",
                "title": "One repo, parallel workers, $0 hooks",
                "summary": "Splits work across local subagents and /swarm while keeping the main session lean and fast.",
                "cli": "agyis cockpit route B\nagyis code outline <file>\nagyis audit prefix",
                "os_support": ["linux", "macos-arm64", "windows-11"],
                "highlights": [
                    "Run /swarm, invoke_subagent, and run_workflow with strict author/verifier separation.",
                    "Automatic model routing stops omitted subagent calls from burning xhigh quota.",
                    "22.66 ms warm SQLite + FTS5 code index with zero external dependencies.",
                    "3-layer read compactor (-83.19% / -97.79% / -99.52%) and silent edit checks.",
                ],
            },
            {
                "id": "ring2",
                "kicker": "Ring 2 · Workstation (Zero-SSH)",
                "title": "Clean handoffs between local threads",
                "summary": "Hands off work to sibling conversations on the same machine with zero network or SSH coupling.",
                "cli": "agyis crosstalk list\nagyis crosstalk handoff --new\nagyis checkpoint prep --note \"handoff\"",
                "os_support": ["linux", "macos-arm64", "windows-11"],
                "highlights": [
                    "Strictly single-host using local ConversationService and SQLite FTS5.",
                    "Redacted batons pass objectives, diffs, and test receipts instead of raw transcripts.",
                    "Atomic .wakeup_<cid>.json checkpoints survive compaction cleanly.",
                    "Inspect sibling workspace threads without leaking local secrets.",
                ],
            },
            {
                "id": "ring3",
                "kicker": "Ring 3 · Flagship /fleet (LAN)",
                "title": "One team across every machine you own",
                "summary": (
                    f"Connects Linux, macOS Apple Silicon, and Windows 11 machines behind a native Fleet Board "
                    f"sidecar, {len(fleet_tools)} fleet_* MCP tools, and 40 ms peer wakeups at $0 idle tokens."
                ),
                "cli": "/fleet\nagyis fleet onboard\nagyis fleet status\nagyis fleet dispatch <node> --mode auto --prompt \"<task>\"\nagyis fleet land <worker>",
                "os_support": ["linux", "macos-arm64", "windows-11"],
                "highlights": [
                    f"Native Aux Pane sidecar plus {len(fleet_tools)} fleet_* MCP tools with 1:1 CLI twins.",
                    "Standalone agyis fleet onboard across Linux, macOS Apple Silicon, and Windows 11 (zero knot-mesh required).",
                    "40 ms PeerWakeupRelay parks workers at $0 idle tokens and wakes peers directly.",
                    "Local Gate 2 custody via fleet_land keeps GPG signing and merges strictly on your primary machine.",
                ],
            },
            {
                "id": "ring4",
                "kicker": "Ring 4 · Cloud Burst (4A + 4B)",
                "title": "Sandboxed cloud runs, local Gate 2 harvest",
                "summary": "Burst overflow work into App/Web Remote Agents (4A) or gemini-api sandboxes (4B) with strict cleanroom boundaries.",
                "cli": "agyis onboard --remote-agent\nagyis fleet cloud-status\nagyis fleet dispatch --cloud --prompt \"<task>\"\nagyis fleet harvest <pr|job-id>",
                "os_support": ["cloud-linux-sandbox"],
                "highlights": [
                    "24 KiB bootstrap prepares zero-dep agyis CLI inside fresh cloud VMs.",
                    "Cleanroom gate refuses cloud bursts for repos with tracked dirtyroom state, telemetry DBs, or keys.",
                    "Sandboxes never hold GPG or production credentials and never auto-merge.",
                    "fleet harvest pulls Draft PRs into a local worktree for Gate 2 checks and GPG merge.",
                ],
            },
        ],
    }


def export_xray_metrics(out_path: Path, repo_root: Optional[Path] = None) -> Dict[str, Any]:
    """Write canonical website/data/xray.json atomically with LF line endings."""
    payload = build_xray_metrics_payload(repo_root=repo_root)
    text = json.dumps(payload, indent=2) + "\n"
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8", newline="\n")
    return {
        "status": "exported",
        "path": str(out_path),
        "bytes": len(text.encode("utf-8")),
        "fleet_mcp_tools_count": payload["constants"]["fleet_mcp_tools_count"],
        "code_index_warm_ms": payload["constants"]["code_index_warm_ms"],
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Export canonical v2.2 X-Ray showcase metrics JSON.")
    parser.add_argument("--out", default="website/data/xray.json", help="Output path for xray.json")
    parser.add_argument("--json", action="store_true", help="Print export summary as JSON")
    args = parser.parse_args(argv)
    res = export_xray_metrics(Path(args.out))
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"Exported {res['path']} ({res['bytes']} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
