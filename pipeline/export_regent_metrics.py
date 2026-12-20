#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Deterministic, privacy-audited Regent v2.1.0 showcase bundle builder."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional


_SAMPLE_ENVELOPES: Dict[str, Dict[str, Any]] = {
    "procedure_pseudo_code": {
        "raw_bytes": 11420,
        "lossless_bytes": 2380,
        "compact_bytes": 1710,
        "raw_excerpt": '{\n  "address": "0x140042a10",\n  "symbol": "AuthSession::VerifyFrame",\n  "calling_convention": "__fastcall",\n  "evidence_metadata": {"repeated_schema_blocks": 14, "padding_bytes": 3840},\n  "warnings": ["Decompiler note: intrinsic_substituted on SIMD lane mask"],\n  "caveats": ["Dynamic vtable slot resolved via RIP-relative table at runtime"],\n  "pseudo_code": "undefined8 VerifyFrame(longlong ctx, byte *buf, uint len) { ... }"\n}',
        "lossless_excerpt": '{\n  "va": "0x140042a10",\n  "sym": "AuthSession::VerifyFrame",\n  "caveat_preserved": "Dynamic vtable slot resolved via RIP-relative table at runtime",\n  "safety_shield": "intrinsic_substituted neutralized (kept advisory only)",\n  "sig": "u64 VerifyFrame(ctx, buf, len)",\n  "body": "if (len < 12) return 0; crc = frame_crc32(buf, len - 4); return crc == *(u32*)(buf+len-4);"\n}',
        "compact_excerpt": '{\n  "va": "0x140042a10",\n  "sym": "AuthSession::VerifyFrame",\n  "caveat": "vtable slot dynamic",\n  "shield": "intrinsic_substituted advisory",\n  "summary": "len>=12 && trailing crc32 match"\n}',
        "caveat": "Dynamic vtable slot resolved via RIP-relative table at runtime",
        "shield_note": "intrinsic_substituted neutralized to advisory metadata",
    },
    "xrefs": {
        "raw_bytes": 12480,
        "lossless_bytes": 1790,
        "compact_bytes": 1180,
        "raw_excerpt": '{\n  "target": "0x140042a10",\n  "references": [\n    {"from": "0x140042a10", "kind": "CALL", "verbose_instruction_frame": "..."},\n    {"from": "0x140042a10", "kind": "DATA", "verbose_symbol_descriptor": "..."}\n  ],\n  "duplicate_header_blocks": 9\n}',
        "lossless_excerpt": '{\n  "va": "0x140042a10",\n  "total_refs": 18,\n  "grouped": {"CALL": 11, "DATA": 5, "JMP": 2},\n  "caveat_preserved": "Indirect tail-call targets require runtime trace verification",\n  "safety_shield": "intrinsic_substituted not present in xref edge table"\n}',
        "compact_excerpt": '{\n  "va": "0x140042a10",\n  "refs": "18 total (11 CALL, 5 DATA, 2 JMP)",\n  "caveat": "indirect tail-calls require runtime trace"\n}',
        "caveat": "Indirect tail-call targets require runtime trace verification",
        "shield_note": "No instruction-level intrinsic substitution on xref records",
    },
    "read_bytes": {
        "raw_bytes": 10960,
        "lossless_bytes": 1260,
        "compact_bytes": 910,
        "raw_excerpt": '{\n  "address": "0x140042a10",\n  "length": 512,\n  "per_byte_json_array": [72, 137, 92, 36, 8, 87, 72, 131, 236, 32, "..."],\n  "encoding_overhead_bytes": 9420\n}',
        "lossless_excerpt": '{\n  "va": "0x140042a10",\n  "len": 512,\n  "hex": "48895c2408574883ec20...",\n  "sha256_prefix": "9f2c8b14a7d3",\n  "caveat_preserved": "Read-only mapped section; relocations unapplied"\n}',
        "compact_excerpt": '{\n  "va": "0x140042a10",\n  "len": 512,\n  "digest": "9f2c8b14a7d3",\n  "caveat": "relocations unapplied"\n}',
        "caveat": "Read-only mapped section; relocations unapplied",
        "shield_note": "Hex packing preserves exact raw byte parity",
    },
    "binary_session": {
        "raw_bytes": 32998,
        "lossless_bytes": 304,
        "compact_bytes": 220,
        "raw_excerpt": '{\n  "session_id": "regent-demo",\n  "sections": ["...42 verbose section metadata blobs..."],\n  "registered_analyzers": ["...118 verbose analyzer option trees..."],\n  "duplicate_flags_kb": 31.8\n}',
        "lossless_excerpt": '{\n  "session": "regent-demo",\n  "arch": "x86_64",\n  "base_va": "0x140042a10",\n  "mode": "readOnly-noanalysis",\n  "sections": 12,\n  "caveat_preserved": "Headless session excludes unsaved mutable annotations"\n}',
        "compact_excerpt": '{\n  "session": "regent-demo",\n  "arch": "x86_64",\n  "mode": "ro-noanalysis",\n  "sections": 12\n}',
        "caveat": "Headless session excludes unsaved mutable annotations",
        "shield_note": "Strips duplicate analyzer option trees with zero state loss",
    },
    "search_strings": {
        "raw_bytes": 15713,
        "lossless_bytes": 1866,
        "compact_bytes": 1120,
        "raw_excerpt": '{\n  "query": "VerifyFrame",\n  "matches": [\n    {"va": "0x140042a10", "encoding": "ascii", "repeated_section_meta": "..."},\n    {"va": "0x140042a10", "encoding": "utf16", "repeated_section_meta": "..."}\n  ],\n  "verbose_wrapper_count": 48\n}',
        "lossless_excerpt": '{\n  "query": "VerifyFrame",\n  "hits": 6,\n  "deduped": ["0x140042a10 AuthSession::VerifyFrame", "0x140042a10 frame_crc32_mismatch"],\n  "caveat_preserved": "Wide/ANSI duplicates folded; hit count preserved"\n}',
        "compact_excerpt": '{\n  "query": "VerifyFrame",\n  "hits": 6,\n  "top": "0x140042a10 AuthSession::VerifyFrame"\n}',
        "caveat": "Wide/ANSI duplicates folded; hit count preserved",
        "shield_note": "Preserves exact match count while removing repeated wrapper JSON",
    },
}


def _mcp_tool_rows() -> List[Dict[str, Any]]:
    return [
        {"tool": "procedure_pseudo_code", "calls": 1272, "raw_bytes": 12828297, "pruned_bytes": 7331857, "reduction_pct": 42.8, "inline_pct": 70.6, "spills_eliminated": 59},
        {"tool": "xrefs", "calls": 525, "raw_bytes": 2689411, "pruned_bytes": 387692, "reduction_pct": 85.6, "inline_pct": 94.7, "spills_eliminated": 1},
        {"tool": "read_bytes", "calls": 292, "raw_bytes": 1382191, "pruned_bytes": 159051, "reduction_pct": 88.5, "inline_pct": 89.3, "spills_eliminated": 3},
        {"tool": "procedure_references", "calls": 2, "raw_bytes": 1323604, "pruned_bytes": 100738, "reduction_pct": 92.4, "inline_pct": 92.4, "spills_eliminated": 0},
        {"tool": "search_strings", "calls": 79, "raw_bytes": 1241302, "pruned_bytes": 147433, "reduction_pct": 88.1, "inline_pct": 96.8, "spills_eliminated": 14},
        {"tool": "inspect_native_instruction", "calls": 3, "raw_bytes": 1111288, "pruned_bytes": 182739, "reduction_pct": 83.6, "inline_pct": 83.6, "spills_eliminated": 0},
        {"tool": "binary_session", "calls": 20, "raw_bytes": 659974, "pruned_bytes": 6086, "reduction_pct": 99.1, "inline_pct": 99.1, "spills_eliminated": 20},
        {"tool": "resolve_containing_procedure", "calls": 124, "raw_bytes": 470621, "pruned_bytes": 133551, "reduction_pct": 71.6, "inline_pct": 71.6, "spills_eliminated": 0},
        {"tool": "search_procedures", "calls": 27, "raw_bytes": 178829, "pruned_bytes": 34400, "reduction_pct": 80.8, "inline_pct": 84.6, "spills_eliminated": 7},
    ]


def build_regent_metrics_payload(repo_root: Optional[Path] = None) -> Dict[str, Any]:
    """Return the sanitized, deterministic Regent v2.1.0 showcase payload."""
    _ = repo_root
    return {
        "schema_version": "1.0.0",
        "codename": "Regent",
        "release": "2.1.0",
        "mcp_pruning": {
            "corpus_calls": 2437,
            "corpus_raw_bytes": 22517787,
            "corpus_pruned_bytes": 8951539,
            "overall_reduction_pct": 60.2,
            "inline_reduction_pct": 80.1,
            "spills_before": 278,
            "spills_eliminated": 104,
            "spills_eliminated_pct": 37.4,
            "semantic_assertions_passed": 2335,
            "semantic_assertions_total": 2335,
            "spill_threshold_bytes": 10240,
            "tools": _mcp_tool_rows(),
            "samples": _SAMPLE_ENVELOPES,
        },
        "re_tiers": {
            "tiers": [
                {"tier": 1, "name": "Tier-1 Local CLI & SQLite", "commands": ["agyis re read", "agyis re scan", "agyis re xrefs", "agyis re vtable", "agyis re find"], "p50_ms": 4, "token_footprint": "120 tok", "mcp_required": False},
                {"tier": 2, "name": "Tier-1 Unified Disk Cache", "commands": ["agyis re decompile (cached)", "PostToolUse auto-tee"], "p50_ms": 9, "token_footprint": "450 tok", "mcp_required": False},
                {"tier": 3, "name": "Warm Bridge Daemon", "commands": ["rea_mcp.sock", "agyis re decompile"], "p50_ms": 620, "token_footprint": "1.9k tok", "mcp_required": False},
                {"tier": 4, "name": "Ghidra Direct-Mount (-noanalysis -readOnly)", "commands": ["rea:procedure_pseudo_code", "agyis re sync-db"], "p50_ms": 3800, "token_footprint": "2.3k tok (pruned)", "mcp_required": True},
            ],
            "cold_baseline_ms": 180000,
            "cli_error_reduction_pct": 95.2,
            "mcp_error_reduction_pct": 80.6,
            "cleanroom_checks": [
                {"vector": "V1 Static", "check": "Zero .dirtyroom imports in harness/", "status": "PASS"},
                {"vector": "V2 Golden", "check": "SHA-256 carved fixture provenance", "status": "PASS"},
                {"vector": "V3 Runtime", "check": "Differential PCAP framing parity", "status": "PASS"},
                {"vector": "V4 Cleanroom", "check": "18-key REA 6.9.0 obligation ledger sync", "status": "PASS"},
            ],
        },
        "overlay_and_hydration": {
            "reanalysis_tax_before_pct": 24.8,
            "post_compaction_repeats_before_pct": 88.1,
            "wakeup_manifest_max_bytes": 1536,
            "wakeup_top_vas": 30,
            "proof_chain": [
                {"step": 1, "stage": "Symbol & Address", "artifact": "0x140042a10 (AuthSession::VerifyFrame)", "detail": "Resolved via Tier-1 x64 RIP-relative xrefs + dirtyroom.db index", "contract": {"va": "0x140042a10", "symbol": "AuthSession::VerifyFrame", "source": "tier1_xrefs"}},
                {"step": 2, "stage": "Writable Overlay", "artifact": "dirtyroom.db v2 annotations + structs", "detail": "Auto-decorates CLI and pruned MCP outputs without mutating Ghidra", "contract": {"schema": "dirtyroom_v2", "tables": ["annotations", "structs", "struct_fields", "unknowns", "working_set"], "mode": "wal_atomic"}},
                {"step": 3, "stage": "Wakeup Hydration", "artifact": ".wakeup_<cid>.json (<1.5 KB)", "detail": "Top 30 analyzed VAs, active binary, and subagent roster restored post-compact", "contract": {"max_bytes": 1536, "top_vas": 30, "restores": ["active_va", "open_unknowns", "roster"]}},
                {"step": 4, "stage": "Obligation Ledger", "artifact": "obligation_ledger.json (REA 6.9.0)", "detail": "agyis verify --sync validates cleanroom boundary before promoting facts", "contract": {"schema_keys": 18, "vectors": ["V1", "V2", "V3", "V4"], "sync_cmd": "agyis verify --sync"}},
                {"step": 5, "stage": "Verified Spec", "artifact": "docs/specs/protocol-frame.md", "detail": "Zero binary names, zero raw dumps, 4-vector verified", "contract": {"dirtyroom_refs": 0, "binary_names": 0, "verified_vectors": 4}},
            ],
        },
        "cockpit_and_governance": {
            "mcp_app_uri": "ui://agyis/hud.html",
            "watchtower_endpoint": "http://localhost:40624/watchtower",
            "theme_modes": ["Crimson Regent (Dark)", "Crimson Regent (Light)"],
            "policy_sections": ["mcp_pruner", "re", "post_invocation", "subagents", "local_llm"],
            "post_invocation_max_retries": 2,
            "workflow_templates": ["re_triage_fanout", "cleanroom_4vec_audit", "boost_tournament"],
            "local_llm_roles": [
                {"role": "Trajectory & Quality Scorer", "command": "agyis audit score --recent 10", "cost": "$0 local (Gemma 4 26B)"},
                {"role": "Large Decompilation Summarizer", "command": "agyis re summarize 0x140042a10", "cost": "$0 local (writes dirtyroom.db summary)"},
            ],
            "model_routing": [
                {"model": "Gemini Helium Medium", "tier": "Primary Workhorse", "relative_cost": "1x baseline", "note": "Best quota-efficiency for surgical build waves"},
                {"model": "Gemini 4 Neon (High/XHigh)", "tier": "Architect & Verifier", "relative_cost": "2x Helium", "note": "Complex debugging, planning, Gate 2 audits"},
                {"model": "Gemini 4 Carbon", "tier": "Avoid", "relative_cost": "8x Helium (3x surcharge)", "note": "Flagged CARBON_3X_SURCHARGE in quota_pricing.py"},
            ],
        },
    }
