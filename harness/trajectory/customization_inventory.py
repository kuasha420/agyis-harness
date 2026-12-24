# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Offline Customization Token Inventory Estimator (pure stdlib).

Estimates Turn-0 fixed customization overhead for v2.41.x+ Antigravity DBs that
omit `contextWindowMetadata.tokenBreakdown`:
- Active `SKILL.md` frontmatter bytes/tokens (symlink-deduplicated)
- Active `AGENTS.md` rule files (global + workspace, symlink-deduplicated)
- Lazy `<mcp_servers>` declarations from `mcp_config.json` (plus eager warnings)
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

BYTES_PER_TOKEN: float = 4.0
MCP_LAZY_BASE_TOKENS_PER_SERVER: int = 32


def _est_tokens(num_bytes: int) -> int:
    if num_bytes <= 0:
        return 0
    return max(1, int(round(num_bytes / BYTES_PER_TOKEN)))


def _extract_frontmatter_bytes(text: str) -> int:
    """Returns UTF-8 byte length of leading YAML frontmatter, or first 512 bytes if absent."""
    if text.startswith("---"):
        lines = text.splitlines(keepends=True)
        if lines and lines[0].strip() == "---":
            buf: List[str] = [lines[0]]
            for line in lines[1:]:
                buf.append(line)
                if line.strip() == "---":
                    return len("".join(buf).encode("utf-8"))
    return len(text[:512].encode("utf-8"))


def _plugin_skill_layout(skill_md: Path, root: Path) -> Tuple[int, Optional[Tuple[str, str]]]:
    """Classifies plugin SKILL.md layout: priority (0=canonical skills/, 1=other) and dedup key."""
    parts = skill_md.relative_to(root).parts
    if len(parts) == 4 and parts[1] == "skills":
        return (0, (parts[0], parts[2]))
    if len(parts) == 5 and parts[1] == "harness" and parts[2] == "skills":
        return (1, (parts[0], parts[3]))
    return (1, None)


def _scan_skills(roots: List[Tuple[str, Path]]) -> Dict[str, Any]:
    seen_real: Set[str] = set()
    seen_plugin_skills: Set[Tuple[str, str]] = set()
    entries: List[Dict[str, Any]] = []
    total_bytes = 0
    total_tokens = 0
    duplicates_skipped = 0

    for scope, root in roots:
        if not root.is_dir():
            continue
        if scope == "plugins":
            candidates = sorted(
                root.rglob("SKILL.md"),
                key=lambda p: (_plugin_skill_layout(p, root)[0], str(p)),
            )
        else:
            candidates = sorted(root.rglob("SKILL.md"))
        for skill_md in candidates:
            if not skill_md.is_file():
                continue
            plugin_key = _plugin_skill_layout(skill_md, root)[1] if scope == "plugins" else None
            real_key = os.path.realpath(str(skill_md))
            if real_key in seen_real or (plugin_key is not None and plugin_key in seen_plugin_skills):
                if plugin_key is not None:
                    seen_plugin_skills.add(plugin_key)
                duplicates_skipped += 1
                continue
            seen_real.add(real_key)
            if plugin_key is not None:
                seen_plugin_skills.add(plugin_key)
            try:
                content = skill_md.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            fm_bytes = _extract_frontmatter_bytes(content)
            fm_tokens = _est_tokens(fm_bytes)
            total_bytes += fm_bytes
            total_tokens += fm_tokens
            entries.append({
                "name": skill_md.parent.name,
                "scope": scope,
                "path": str(skill_md),
                "frontmatter_bytes": fm_bytes,
                "estimated_tokens": fm_tokens,
            })

    return {
        "count": len(entries),
        "duplicates_skipped": duplicates_skipped,
        "frontmatter_bytes": total_bytes,
        "estimated_tokens": total_tokens,
        "entries": entries,
    }


def _scan_rules(candidates: List[Tuple[str, Path]]) -> Dict[str, Any]:
    seen_real: Set[str] = set()
    entries: List[Dict[str, Any]] = []
    total_bytes = 0
    total_tokens = 0

    for scope, path in candidates:
        if not path.is_file():
            continue
        real_key = os.path.realpath(str(path))
        if real_key in seen_real:
            continue
        seen_real.add(real_key)
        try:
            raw_bytes = path.read_bytes()
        except OSError:
            continue
        n_bytes = len(raw_bytes)
        est_tok = _est_tokens(n_bytes)
        total_bytes += n_bytes
        total_tokens += est_tok
        entries.append({
            "scope": scope,
            "path": str(path),
            "bytes": n_bytes,
            "estimated_tokens": est_tok,
        })

    return {
        "count": len(entries),
        "bytes": total_bytes,
        "estimated_tokens": total_tokens,
        "entries": entries,
    }


def _scan_mcp_config(mcp_config_path: Path) -> Dict[str, Any]:
    servers_out: List[Dict[str, Any]] = []
    eager_warnings: List[str] = []
    total_tokens = 0

    if not mcp_config_path.is_file():
        return {
            "config_path": str(mcp_config_path),
            "present": False,
            "count": 0,
            "eager_servers": [],
            "estimated_tokens": 0,
            "servers": [],
        }

    try:
        payload = json.loads(mcp_config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "config_path": str(mcp_config_path),
            "present": True,
            "parse_error": True,
            "count": 0,
            "eager_servers": [],
            "estimated_tokens": 0,
            "servers": [],
        }

    mcp_map = payload.get("mcpServers") if isinstance(payload, dict) else None
    if not isinstance(mcp_map, dict):
        mcp_map = {}

    for srv_name in sorted(mcp_map.keys()):
        cfg = mcp_map.get(srv_name)
        cfg_dict = cfg if isinstance(cfg, dict) else {}
        is_eager = bool(cfg_dict.get("eager") is True)
        desc = str(cfg_dict.get("description") or "")
        decl_bytes = len(f"<mcp_server name='{srv_name}'>{desc}</mcp_server>".encode("utf-8"))
        est_tok = MCP_LAZY_BASE_TOKENS_PER_SERVER + _est_tokens(decl_bytes)
        total_tokens += est_tok
        if is_eager:
            eager_warnings.append(srv_name)
        servers_out.append({
            "name": srv_name,
            "eager": is_eager,
            "estimated_tokens": est_tok,
        })

    return {
        "config_path": str(mcp_config_path),
        "present": True,
        "count": len(servers_out),
        "eager_servers": eager_warnings,
        "estimated_tokens": total_tokens,
        "servers": servers_out,
    }


def estimate_customization_inventory(
    *,
    workspace_dir: Optional[Path] = None,
    config_dir: Optional[Path] = None,
    mcp_config_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Computes offline Turn-0 fixed customization token inventory across skills, rules, and MCP."""
    ws = Path(workspace_dir).expanduser().resolve() if workspace_dir is not None else Path.cwd().resolve()
    cfg_dir = (
        Path(config_dir).expanduser().resolve()
        if config_dir is not None
        else (Path.home() / ".gemini" / "config")
    )
    eff_mcp_cfg = (
        Path(mcp_config_path).expanduser().resolve()
        if mcp_config_path is not None
        else (cfg_dir / "mcp_config.json")
    )

    skill_roots: List[Tuple[str, Path]] = [
        ("workspace", ws / ".agents" / "skills"),
        ("global", cfg_dir / "skills"),
        ("plugins", cfg_dir / "plugins"),
    ]
    rule_candidates: List[Tuple[str, Path]] = [
        ("global", cfg_dir / "AGENTS.md"),
        ("global", cfg_dir.parent / "AGENTS.md"),
        ("workspace", ws / "AGENTS.md"),
        ("workspace", ws / ".agents" / "rules" / "AGENTS.md"),
    ]

    skills = _scan_skills(skill_roots)
    rules = _scan_rules(rule_candidates)
    mcp = _scan_mcp_config(eff_mcp_cfg)

    warnings: List[str] = []
    if mcp.get("eager_servers"):
        eager_list = ", ".join(mcp["eager_servers"])
        warnings.append(
            f"MCP eager loading enabled for: {eager_list} "
            "(increases Turn-0 fixed token overhead; prefer lazy loading)"
        )

    total_est = int(skills["estimated_tokens"]) + int(rules["estimated_tokens"]) + int(mcp["estimated_tokens"])
    return {
        "workspace_dir": str(ws),
        "config_dir": str(cfg_dir),
        "skills": skills,
        "rules": rules,
        "mcp": mcp,
        "total_estimated_tokens": total_est,
        "warnings": warnings,
    }


def render_customization_inventory_cli(report: Dict[str, Any]) -> str:
    """Renders crisp plain-Unicode CLI summary of offline customization token overhead."""
    skills = report.get("skills") or {}
    rules = report.get("rules") or {}
    mcp = report.get("mcp") or {}
    warnings = report.get("warnings") or []

    lines = [
        "── Offline Customization Token Inventory (Turn-0 Estimate) ──",
        f"Workspace:     {report.get('workspace_dir', '')}",
        f"Config Dir:    {report.get('config_dir', '')}",
        f"Skills:        {skills.get('count', 0)} active SKILL.md "
        f"({skills.get('frontmatter_bytes', 0):,}B frontmatter · ~{skills.get('estimated_tokens', 0):,} tok"
        + (f" · {skills.get('duplicates_skipped', 0)} dupes skipped" if skills.get("duplicates_skipped") else "")
        + ")",
        f"Rules:         {rules.get('count', 0)} AGENTS.md file(s) "
        f"({rules.get('bytes', 0):,}B · ~{rules.get('estimated_tokens', 0):,} tok)",
        f"MCP Servers:   {mcp.get('count', 0)} declared "
        f"(~{mcp.get('estimated_tokens', 0):,} lazy tok"
        + (f" · eager={len(mcp.get('eager_servers') or [])}" if mcp.get("eager_servers") else "")
        + ")",
        f"Total Est:     ~{report.get('total_estimated_tokens', 0):,} tokens (customizations only)",
    ]
    for w in warnings:
        lines.append(f"WARNING:       {w}")
    return "\n".join(lines)


__all__ = [
    "BYTES_PER_TOKEN",
    "MCP_LAZY_BASE_TOKENS_PER_SERVER",
    "estimate_customization_inventory",
    "render_customization_inventory_cli",
]
