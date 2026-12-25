# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Turn-0 Prefix & KV-Cache Hygiene Auditor (v2.2 Wave 2, <100ms pure stdlib).

Produces a deterministic Turn-0 prompt overhead breakdown across workspace/global
rules, skills (workspace + active global plugins), and configured MCP servers:
- Detects 2x duplicate skills (reusing `harness.delivery.skill_dedup`) and emits
  a clean read-only info note when developing inside `agyis-harness` while the
  global `agyis-harness` plugin is simultaneously enabled.
- Scans rules and skills for cache-busting volatile tokens (timestamps, dynamic
  counters, random UUIDs, hardcoded local home paths).
- Checks total customization overhead against Antigravity `agy 1.6.4`'s
  20,000-token customization budget and flags MCP priority crowding.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from harness.delivery.skill_dedup import (
    _read_disabled_plugins,
    detect_duplicate_skills,
    resolve_workspace_self_plugin_names,
)
from harness.utils.context import get_config_dir
from harness.utils.jsonc import loads_jsonc
from harness.utils.workspace import is_harness_workspace

CUSTOMIZATION_TOKEN_BUDGET: int = 20_000
BUDGET_WARN_RATIO: float = 0.80
BYTES_PER_TOKEN: float = 4.0
MCP_LAZY_BASE_TOKENS_PER_SERVER: int = 32
MCP_EAGER_EST_TOKENS_PER_SERVER: int = 1_500
MCP_CROWDING_TOKEN_FLOOR: int = 5_000
MAX_SCANNED_RULE_FILES: int = 128
MAX_SCANNED_SKILL_FILES: int = 512
MAX_VOLATILE_SCAN_BYTES: int = 16_384
MAX_SKILL_HEAD_READ_BYTES: int = 4_096
MAX_VOLATILE_FINDINGS: int = 50

_VOLATILE_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "timestamp",
        re.compile(
            r"(?:"
            r"\b20\d{2}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\b"
            r"|\$\(\s*date\b"
            r"|\{\{\s*(?:date|now|timestamp|current_time)\s*\}\}"
            r"|\b(?:generated_at|updated_at|timestamp)\s*[:=]\s*[\"']?(?:1[6-9]\d{8}|20\d{2}-\d{2}-\d{2})"
            r")",
            re.IGNORECASE,
        ),
    ),
    (
        "dynamic_counter",
        re.compile(
            r"(?:"
            r"\b(?:step_count|turn_count|call_count|iteration_count|run_counter|retry_count)\s*[:=]\s*\d+\b"
            r"|\{\{\s*(?:step|step_count|turn|turn_count|counter|iteration)\s*\}\}"
            r")",
            re.IGNORECASE,
        ),
    ),
    (
        "uuid",
        re.compile(
            r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
            re.IGNORECASE,
        ),
    ),
    (
        "local_home_path",
        re.compile(
            r"(?:"
            r"(?<![A-Za-z0-9_])/(?:home|Users)/[A-Za-z0-9._-]+(?:/[^\s\"'`>)\]]*)?"
            r"|[A-Za-z]:\\Users\\[A-Za-z0-9._-]+(?:\\[^\s\"'`>)\]]*)?"
            r")",
        ),
    ),
)

_SKIP_VOLATILE_LINE_RE = re.compile(r"^\s*(?:<!--\s*)?(?:SPDX-License-Identifier:|Copyright\s+\(c\))", re.IGNORECASE)


def _est_tokens(num_bytes: int) -> int:
    if num_bytes <= 0:
        return 0
    return max(1, int(round(num_bytes / BYTES_PER_TOKEN)))


def _extract_frontmatter_bytes(text: str) -> int:
    """Return UTF-8 byte length of leading YAML frontmatter, or first 512 bytes if absent."""
    if text.startswith("---"):
        lines = text.splitlines(keepends=True)
        if lines and lines[0].strip() == "---":
            buf: List[str] = [lines[0]]
            for line in lines[1:]:
                buf.append(line)
                if line.strip() == "---":
                    return len("".join(buf).encode("utf-8"))
    return len(text[:512].encode("utf-8"))


def _scan_rules_footprint(ws: Path, cfg: Path) -> Tuple[Dict[str, Any], List[Tuple[str, str, Path, str]]]:
    """Scan workspace and global rule files (`.agents/rules/`, `AGENTS.md`, `GEMINI.md`)."""
    candidates: List[Tuple[str, Path]] = [
        ("global", cfg / "AGENTS.md"),
        ("global", cfg / "GEMINI.md"),
    ]
    if cfg.name == "config":
        candidates.extend([
            ("global", cfg.parent / "AGENTS.md"),
            ("global", cfg.parent / "GEMINI.md"),
        ])

    candidates.extend([
        ("workspace", ws / "AGENTS.md"),
        ("workspace", ws / "GEMINI.md"),
        ("workspace", ws / ".agents" / "AGENTS.md"),
        ("workspace", ws / ".agents" / "GEMINI.md"),
    ])

    rules_dir = ws / ".agents" / "rules"
    if rules_dir.is_dir():
        try:
            rule_files = sorted(rules_dir.rglob("*.md"))[:MAX_SCANNED_RULE_FILES]
            for rf in rule_files:
                candidates.append(("workspace", rf))
        except OSError:
            pass

    seen_real: Set[str] = set()
    entries: List[Dict[str, Any]] = []
    scan_targets: List[Tuple[str, str, Path, str]] = []
    total_bytes = 0
    total_tokens = 0

    for scope, path in candidates:
        if len(entries) >= MAX_SCANNED_RULE_FILES:
            break
        if not path.is_file():
            continue
        real_key = os.path.realpath(str(path))
        if real_key in seen_real:
            continue
        seen_real.add(real_key)
        try:
            n_bytes = path.stat().st_size
            with path.open("r", encoding="utf-8", errors="ignore") as fh:
                chunk = fh.read(MAX_VOLATILE_SCAN_BYTES)
        except OSError:
            continue
        est_tok = _est_tokens(n_bytes)
        total_bytes += n_bytes
        total_tokens += est_tok
        entries.append({
            "scope": scope,
            "path": str(path),
            "bytes": n_bytes,
            "estimated_tokens": est_tok,
        })
        scan_targets.append(("rule", scope, path, chunk))

    return (
        {
            "count": len(entries),
            "bytes": total_bytes,
            "estimated_tokens": total_tokens,
            "entries": entries,
        },
        scan_targets,
    )


def _iter_skill_md_files(root: Path) -> List[Path]:
    """Return sorted direct `<skill>/SKILL.md` files under a skill root without deep unbounded recursion."""
    if not root.is_dir():
        return []
    found: List[Path] = []
    try:
        for child in sorted(root.iterdir()):
            if child.name.startswith(".") or not child.is_dir():
                continue
            sm = child / "SKILL.md"
            if sm.is_file():
                found.append(sm)
    except OSError:
        return []
    return found


def _scan_skills_footprint(ws: Path, cfg: Path) -> Tuple[Dict[str, Any], List[Tuple[str, str, Path, str]], Optional[Dict[str, Any]]]:
    """Scan workspace, standalone, and active global plugin skills plus self-repo dual-load info note."""
    disabled_plugins = _read_disabled_plugins(cfg)
    self_plugin_names = resolve_workspace_self_plugin_names(ws)
    is_self_harness = is_harness_workspace(ws)

    roots: List[Tuple[str, Path, Optional[str]]] = [
        ("workspace", ws / ".agents" / "skills", None),
        ("workspace", ws / "_agents" / "skills", None),
        ("global", cfg / "skills", None),
    ]

    active_self_plugins: List[str] = []
    plugins_root = cfg / "plugins"
    if plugins_root.is_dir():
        try:
            for pdir in sorted(plugins_root.iterdir()):
                if not pdir.is_dir() or pdir.name.startswith(".") or pdir.name in disabled_plugins:
                    continue
                if pdir.name in self_plugin_names:
                    active_self_plugins.append(pdir.name)
                canonical_dir = pdir / "skills"
                fallback_dir = pdir / "harness" / "skills"
                if canonical_dir.is_dir():
                    roots.append(("plugin", canonical_dir, pdir.name))
                elif fallback_dir.is_dir():
                    roots.append(("plugin", fallback_dir, pdir.name))
        except OSError:
            pass

    entries: List[Dict[str, Any]] = []
    scan_targets: List[Tuple[str, str, Path, str]] = []
    seen_entry_paths: Set[str] = set()
    seen_real_for_scan: Set[str] = set()
    ws_skills_count = 0
    ws_skills_tokens = 0
    total_fm_bytes = 0
    total_full_bytes = 0
    total_tokens = 0

    for scope, root, plugin_name in roots:
        if len(entries) >= MAX_SCANNED_SKILL_FILES:
            break
        for skill_md in _iter_skill_md_files(root):
            if len(entries) >= MAX_SCANNED_SKILL_FILES:
                break
            entry_key = str(skill_md)
            if entry_key in seen_entry_paths:
                continue
            seen_entry_paths.add(entry_key)
            try:
                full_bytes = skill_md.stat().st_size
                with skill_md.open("r", encoding="utf-8", errors="ignore") as fh:
                    head_text = fh.read(MAX_SKILL_HEAD_READ_BYTES)
            except OSError:
                continue
            fm_bytes = _extract_frontmatter_bytes(head_text)
            est_tok = _est_tokens(fm_bytes)
            total_fm_bytes += fm_bytes
            total_full_bytes += full_bytes
            total_tokens += est_tok
            if scope == "workspace":
                ws_skills_count += 1
                ws_skills_tokens += est_tok
            entries.append({
                "name": skill_md.parent.name,
                "scope": scope,
                "plugin": plugin_name,
                "path": entry_key,
                "frontmatter_bytes": fm_bytes,
                "bytes": full_bytes,
                "estimated_tokens": est_tok,
            })
            real_key = os.path.realpath(entry_key)
            if real_key not in seen_real_for_scan:
                seen_real_for_scan.add(real_key)
                scan_targets.append(("skill", scope, skill_md, head_text))

    self_repo_note: Optional[Dict[str, Any]] = None
    if is_self_harness and active_self_plugins and ws_skills_count > 0:
        plugin_label = ", ".join(sorted(set(active_self_plugins)))
        self_repo_note = {
            "kind": "self_repo_plugin_dual_load",
            "severity": "INFO",
            "read_only": True,
            "plugin_names": sorted(set(active_self_plugins)),
            "workspace_skill_count": ws_skills_count,
            "estimated_duplicate_tokens": ws_skills_tokens,
            "message": (
                f"Developing inside agyis-harness while global plugin ({plugin_label}) is active: "
                f"Antigravity loads both global plugin skills and {ws_skills_count} git-tracked "
                f".agents/skills/* symlinks (~{ws_skills_tokens:,} extra Turn-0 tokens). "
                "Read-only info note: keep git-tracked in-tree symlinks intact."
            ),
        }

    return (
        {
            "count": len(entries),
            "workspace_count": ws_skills_count,
            "frontmatter_bytes": total_fm_bytes,
            "bytes": total_full_bytes,
            "estimated_tokens": total_tokens,
            "entries": entries,
        },
        scan_targets,
        self_repo_note,
    )


def _scan_mcp_footprint(ws: Path, cfg: Path, mcp_config_path: Optional[Path]) -> Dict[str, Any]:
    """Scan configured global and optional workspace MCP servers and estimate Turn-0 tokens."""
    config_paths: List[Path] = []
    if mcp_config_path is not None:
        config_paths.append(mcp_config_path)
    else:
        config_paths.append(cfg / "mcp_config.json")
        for ws_cand in (ws / ".agents" / "mcp_config.json", ws / ".mcp.json"):
            if ws_cand.is_file():
                config_paths.append(ws_cand)

    servers_out: List[Dict[str, Any]] = []
    eager_servers: List[str] = []
    seen_servers: Set[str] = set()
    config_sources: List[str] = []
    total_bytes = 0
    total_tokens = 0
    parse_errors: List[str] = []

    for cpath in config_paths:
        if not cpath.is_file():
            continue
        config_sources.append(str(cpath))
        try:
            payload = loads_jsonc(cpath.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            parse_errors.append(str(cpath))
            continue
        if not isinstance(payload, dict):
            continue
        mcp_map = payload.get("mcpServers")
        if not isinstance(mcp_map, dict):
            continue

        for srv_name in sorted(mcp_map.keys()):
            if srv_name in seen_servers:
                continue
            cfg_val = mcp_map.get(srv_name)
            cfg_dict = cfg_val if isinstance(cfg_val, dict) else {}
            if cfg_dict.get("disabled") is True:
                continue
            seen_servers.add(srv_name)
            is_eager = bool(cfg_dict.get("eager") is True)
            desc = str(cfg_dict.get("description") or "")
            raw_tools = cfg_dict.get("tools")
            explicit_tool_tokens = 0
            if isinstance(raw_tools, list) and raw_tools:
                explicit_tool_tokens = _est_tokens(len(json.dumps(raw_tools).encode("utf-8")))
            decl_bytes = len(f"<mcp_server name='{srv_name}'>{desc}</mcp_server>".encode("utf-8"))
            if is_eager:
                est_tok = max(MCP_EAGER_EST_TOKENS_PER_SERVER, explicit_tool_tokens) + _est_tokens(decl_bytes)
                eager_servers.append(srv_name)
            else:
                est_tok = MCP_LAZY_BASE_TOKENS_PER_SERVER + _est_tokens(decl_bytes) + explicit_tool_tokens
            total_bytes += decl_bytes
            total_tokens += est_tok
            servers_out.append({
                "name": srv_name,
                "eager": is_eager,
                "bytes": decl_bytes,
                "estimated_tokens": est_tok,
                "source": str(cpath),
            })

    return {
        "config_paths": config_sources,
        "present": bool(config_sources),
        "parse_errors": parse_errors,
        "count": len(servers_out),
        "eager_servers": eager_servers,
        "bytes": total_bytes,
        "estimated_tokens": total_tokens,
        "servers": servers_out,
    }


def _scan_volatile_tokens(targets: Sequence[Tuple[str, str, Path, str]]) -> List[Dict[str, Any]]:
    """Scan already-loaded rule and skill text prefixes for cache-busting volatile tokens."""
    findings: List[Dict[str, Any]] = []
    for target_kind, scope, path, chunk in targets:
        if len(findings) >= MAX_VOLATILE_FINDINGS:
            break
        in_code_fence = False
        for line_no, raw_line in enumerate(chunk.splitlines(), start=1):
            if len(findings) >= MAX_VOLATILE_FINDINGS:
                break
            stripped = raw_line.lstrip()
            if target_kind == "skill" and stripped.startswith("```"):
                in_code_fence = not in_code_fence
                continue
            if in_code_fence or _SKIP_VOLATILE_LINE_RE.match(raw_line):
                continue
            for kind, pattern in _VOLATILE_PATTERNS:
                match = pattern.search(raw_line)
                if not match:
                    continue
                if kind == "local_home_path" and ("http://" in raw_line or "https://" in raw_line):
                    start_pos = match.start()
                    prefix = raw_line[max(0, start_pos - 12) : start_pos]
                    if "://" in prefix or ".com" in prefix or ".org" in prefix:
                        continue
                snippet = match.group(0).strip()[:80]
                findings.append({
                    "kind": kind,
                    "scope": scope,
                    "file": str(path),
                    "line": line_no,
                    "snippet": snippet,
                })
                if len(findings) >= MAX_VOLATILE_FINDINGS:
                    break
    return findings


def _build_remediations(
    *,
    duplicates: Sequence[str],
    mcp_crowding: bool,
    eager_servers: Sequence[str],
    over_budget: bool,
    budget_pct: float,
    token_budget: int,
    volatile_findings: Sequence[Dict[str, Any]],
) -> List[str]:
    """Assemble concise, deduplicated one-line remediation tips."""
    tips: List[str] = []
    if duplicates:
        tips.append(
            f"Prune {len(duplicates)} duplicate workspace skill(s) with 'agyis skills --prune-duplicates' to remove 2x Turn-0 overhead."
        )
    if mcp_crowding or eager_servers:
        if eager_servers:
            tips.append(
                f"Disable eager MCP loading for {', '.join(eager_servers[:4])} in mcp_config.json to prevent MCP priority crowding of the {token_budget:,}-token budget."
            )
        else:
            tips.append(
                f"Prune unused MCP servers in mcp_config.json to avoid MCP priority crowding against the {token_budget:,}-token budget."
            )
    if over_budget:
        tips.append(
            f"Reduce Turn-0 rules/skills/MCP below Antigravity's {token_budget:,}-token customization budget (currently {budget_pct:.1f}%)."
        )
    elif budget_pct >= BUDGET_WARN_RATIO * 100.0:
        tips.append(
            f"Turn-0 customization budget is at {budget_pct:.1f}% of {token_budget:,} tokens; trim AGENTS.md or consolidate micro-skills before adding more MCP servers."
        )

    volatile_kinds = {str(f.get("kind") or "") for f in volatile_findings}
    if "local_home_path" in volatile_kinds:
        tips.append(
            "Replace hardcoded /home/... or /Users/... paths in rules/skills with repo-relative or ~/ paths for cache-stable prefixes."
        )
    if volatile_kinds & {"timestamp", "dynamic_counter", "uuid"}:
        tips.append(
            "Remove volatile timestamps, dynamic counters, or UUIDs from static rules/skills to prevent Turn-0 KV-cache prefix invalidation."
        )
    return tips


def audit_turn0_prefix(
    workspace_root: Optional[Path | str] = None,
    *,
    config_dir: Optional[Path | str] = None,
    mcp_config_path: Optional[Path | str] = None,
    token_budget: int = CUSTOMIZATION_TOKEN_BUDGET,
) -> Dict[str, Any]:
    """Run deterministic <100ms Turn-0 prefix & KV-cache hygiene audit."""
    t0 = time.perf_counter()
    ws = Path(workspace_root).expanduser().resolve() if workspace_root is not None else Path.cwd().resolve()
    cfg = (
        Path(config_dir).expanduser().resolve()
        if config_dir is not None
        else get_config_dir(None, respect_plugins_env=True)
    )
    eff_mcp_path = Path(mcp_config_path).expanduser().resolve() if mcp_config_path is not None else None
    eff_budget = max(1, int(token_budget))

    rules, rule_targets = _scan_rules_footprint(ws, cfg)
    skills, skill_targets, self_repo_note = _scan_skills_footprint(ws, cfg)
    mcp = _scan_mcp_footprint(ws, cfg, eff_mcp_path)

    dup_report = detect_duplicate_skills(workspace_root=ws, config_dir=cfg)
    duplicate_names = list(dup_report.get("duplicates") or [])
    duplicate_items = list(dup_report.get("duplicate_items") or [])

    volatile_findings = _scan_volatile_tokens([*rule_targets, *skill_targets])

    rules_tok = int(rules["estimated_tokens"])
    skills_tok = int(skills["estimated_tokens"])
    mcp_tok = int(mcp["estimated_tokens"])
    total_tok = rules_tok + skills_tok + mcp_tok
    total_bytes = int(rules["bytes"]) + int(skills["frontmatter_bytes"]) + int(mcp["bytes"])
    budget_pct = round((total_tok / eff_budget) * 100.0, 1)
    over_budget = total_tok > eff_budget
    mcp_share_pct = round((mcp_tok / total_tok) * 100.0, 1) if total_tok > 0 else 0.0
    eager_servers = list(mcp.get("eager_servers") or [])

    mcp_priority_crowding = bool(
        (eager_servers and (mcp_tok >= 3_000 or over_budget or budget_pct >= 75.0))
        or (mcp_tok >= min(MCP_CROWDING_TOKEN_FLOOR, int(eff_budget * 0.25)) and (over_budget or budget_pct >= 80.0))
        or (over_budget and mcp_tok > 0 and mcp_share_pct >= 20.0)
    )

    info_notes: List[Dict[str, Any]] = []
    if self_repo_note is not None:
        info_notes.append(self_repo_note)

    remediations = _build_remediations(
        duplicates=duplicate_names,
        mcp_crowding=mcp_priority_crowding,
        eager_servers=eager_servers,
        over_budget=over_budget,
        budget_pct=budget_pct,
        token_budget=eff_budget,
        volatile_findings=volatile_findings,
    )

    if over_budget:
        status = "FAIL"
    elif duplicate_names or volatile_findings or mcp_priority_crowding or budget_pct >= BUDGET_WARN_RATIO * 100.0:
        status = "WARNING"
    else:
        status = "PASS"

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "status": status,
        "workspace_dir": str(ws),
        "config_dir": str(cfg),
        "elapsed_ms": elapsed_ms,
        "rules": rules,
        "skills": skills,
        "mcp": mcp,
        "total_bytes": total_bytes,
        "total_estimated_tokens": total_tok,
        "budget": {
            "limit_tokens": eff_budget,
            "used_tokens": total_tok,
            "remaining_tokens": max(0, eff_budget - total_tok),
            "utilization_pct": budget_pct,
            "over_budget": over_budget,
            "mcp_share_pct": mcp_share_pct,
            "mcp_priority_crowding": mcp_priority_crowding,
        },
        "duplicate_skills": {
            "status": dup_report.get("status", "PASS"),
            "count": len(duplicate_names),
            "duplicates": duplicate_names,
            "duplicate_items": duplicate_items,
            "remediation": dup_report.get("remediation"),
        },
        "self_repo_dual_load_note": self_repo_note,
        "info_notes": info_notes,
        "volatile_tokens": {
            "count": len(volatile_findings),
            "by_kind": {
                kind: sum(1 for f in volatile_findings if f["kind"] == kind)
                for kind in ("timestamp", "dynamic_counter", "uuid", "local_home_path")
            },
            "findings": volatile_findings,
        },
        "remediations": remediations,
    }


def render_prefix_audit_cli(report: Dict[str, Any]) -> str:
    """Render concise plain-Unicode terminal report for Turn-0 prefix & cache hygiene."""
    rules = report.get("rules") or {}
    skills = report.get("skills") or {}
    mcp = report.get("mcp") or {}
    budget = report.get("budget") or {}
    dups = report.get("duplicate_skills") or {}
    volatile = report.get("volatile_tokens") or {}
    info_notes = report.get("info_notes") or []
    remediations = report.get("remediations") or []

    lines = [
        f"── Turn-0 Prefix & KV-Cache Hygiene Audit [{report.get('status', 'PASS')}] ({report.get('elapsed_ms', 0.0):.1f}ms) ──",
        f"Workspace:     {report.get('workspace_dir', '')}",
        f"Rules:         {rules.get('count', 0)} file(s) · {rules.get('bytes', 0):,}B · ~{rules.get('estimated_tokens', 0):,} tok",
        f"Skills:        {skills.get('count', 0)} SKILL.md · {skills.get('frontmatter_bytes', 0):,}B frontmatter · ~{skills.get('estimated_tokens', 0):,} tok",
        f"MCP Servers:   {mcp.get('count', 0)} active · ~{mcp.get('estimated_tokens', 0):,} tok"
        + (f" (eager={len(mcp.get('eager_servers') or [])})" if mcp.get("eager_servers") else " (lazy)"),
        f"Budget (20k):  ~{budget.get('used_tokens', 0):,} / {budget.get('limit_tokens', CUSTOMIZATION_TOKEN_BUDGET):,} tok "
        f"({budget.get('utilization_pct', 0.0):.1f}%)"
        + (" [OVER BUDGET]" if budget.get("over_budget") else "")
        + (" [MCP PRIORITY CROWDING]" if budget.get("mcp_priority_crowding") else ""),
        f"Duplicates:    {dups.get('count', 0)} duplicate skill(s)"
        + (f" ({', '.join((dups.get('duplicates') or [])[:6])})" if dups.get("count") else ""),
        f"Volatile Toks: {volatile.get('count', 0)} finding(s)",
    ]

    for note in info_notes:
        msg = str(note.get("message") or "").strip()
        if msg:
            lines.append(f"INFO:          {msg}")

    for f in (volatile.get("findings") or [])[:8]:
        lines.append(f"  - [{f.get('kind')}] {f.get('file')}:{f.get('line')} -> {f.get('snippet')}")

    if remediations:
        lines.append("Remediations:")
        for tip in remediations:
            lines.append(f"  • {tip}")
    return "\n".join(lines)


def execute_prefix_audit_cli(
    workspace_root: Optional[Path | str] = None,
    *,
    config_dir: Optional[Path | str] = None,
    mcp_config_path: Optional[Path | str] = None,
    as_json: bool = False,
    token_budget: int = CUSTOMIZATION_TOKEN_BUDGET,
) -> int:
    """Execute Turn-0 prefix audit, print plain text or JSON, and return CLI exit code."""
    report = audit_turn0_prefix(
        workspace_root=workspace_root,
        config_dir=config_dir,
        mcp_config_path=mcp_config_path,
        token_budget=token_budget,
    )
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        print(render_prefix_audit_cli(report))
    return 1 if report.get("status") == "FAIL" else 0


__all__ = [
    "BUDGET_WARN_RATIO",
    "BYTES_PER_TOKEN",
    "CUSTOMIZATION_TOKEN_BUDGET",
    "MAX_SCANNED_RULE_FILES",
    "MAX_SCANNED_SKILL_FILES",
    "MAX_VOLATILE_FINDINGS",
    "MAX_VOLATILE_SCAN_BYTES",
    "MCP_CROWDING_TOKEN_FLOOR",
    "MCP_EAGER_EST_TOKENS_PER_SERVER",
    "MCP_LAZY_BASE_TOKENS_PER_SERVER",
    "audit_turn0_prefix",
    "execute_prefix_audit_cli",
    "render_prefix_audit_cli",
]
