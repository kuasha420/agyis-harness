# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Ring 4 Cloud Remote Agent Onboarding (`agyis onboard --remote-agent`, D10-D11).

1. Runs the Hard Cloud Cleanroom Quarantine Gate (`check_cloud_cleanroom`) FIRST;
   exits non-zero without writing files if any violation is present.
2. Audits `.agents/` rules & skills for cloud-safety (<=24 KiB budget, flags
   hardcoded local home paths and `stdio` MCP servers).
3. Generates `.agents/environment.json` auto-detecting project toolchains
   (Python / Node / Rust / Go) + pure-stdlib `agyis` CLI bootstrap.
4. Optionally emits Surface 4B `.agents/hooks.json` (`--emit-4b-hooks`) using
   snake_case `pre_tool_execution` / `post_tool_execution` targeting container
   tool names (`code_execution|view_file|write_to_file|replace_file_content|list_dir|delete_file`).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Tuple, Union

from harness.fleet.cloud import CliRunner, check_cloud_cleanroom
from harness.policy.loader import load_policy_safe
from harness.policy.models import AgyisPolicy
from harness.utils import theme
from harness.utils.frontmatter import parse_frontmatter
from harness.utils.state import atomic_write_json

CLOUD_RULES_BUDGET_BYTES = 24 * 1024  # 24 KiB Remote Agent rules/skills prompt budget
_MAX_AUDIT_READ_BYTES = 256 * 1024  # Bounded per-file read cap for cloud rules/skills audit
_MAX_MCP_CONFIG_BYTES = 64 * 1024
SURFACE_4B_TOOL_MATCHER = (
    "code_execution|view_file|write_to_file|replace_file_content|list_dir|delete_file"
)
_LOCAL_HOME_PATH_RE = re.compile(
    r"(?:/home/[A-Za-z0-9_.-]+|/Users/[A-Za-z0-9_.-]+|[A-Za-z]:\\Users\\[A-Za-z0-9_.-]+)"
)
_MCP_CONFIG_CANDIDATES = (
    ".agents/mcp.json",
    ".mcp.json",
    "mcp.json",
    ".gemini/settings.json",
)


def register_onboard_remote_flags(p_onboard: argparse.ArgumentParser) -> None:
    """Attach Ring 4 `--remote-agent` and `--emit-4b-hooks` flags to the `onboard` subparser."""
    p_onboard.add_argument(
        "--remote-agent",
        action="store_true",
        default=False,
        help="Configure repository for Ring 4 Antigravity Cloud Remote Agents (.agents/environment.json + cleanroom gate)",
    )
    p_onboard.add_argument(
        "--emit-4b-hooks",
        action="store_true",
        default=False,
        help="With --remote-agent, also emit Surface 4B snake_case .agents/hooks.json for managed cloud sandboxes",
    )


def detect_project_toolchains(workspace_root: Path) -> List[str]:
    """Auto-detect project toolchains (python, node, rust, go) present in workspace_root."""
    found: List[str] = []
    if any((workspace_root / f).is_file() for f in ("pyproject.toml", "requirements.txt", "setup.py", "uv.lock")):
        found.append("python")
    if (workspace_root / "package.json").is_file():
        found.append("node")
    if (workspace_root / "Cargo.toml").is_file():
        found.append("rust")
    if (workspace_root / "go.mod").is_file():
        found.append("go")
    return found


def _extract_frontmatter_bytes(text: str) -> int:
    """Return UTF-8 byte length of leading YAML frontmatter, or capped 512 UTF-8 bytes if absent."""
    clean = text.lstrip("\ufeff")
    if clean.startswith("---"):
        lines = clean.splitlines(keepends=True)
        if lines and lines[0].strip() == "---":
            buf: List[str] = [lines[0]]
            for line in lines[1:]:
                buf.append(line)
                if line.strip() == "---":
                    return len("".join(buf).encode("utf-8"))
    return min(512, len(clean.encode("utf-8")))


def _is_within_workspace(path: Path, ws_resolved: Path) -> bool:
    """Return True only when `path` (following any symlinks) resolves inside `ws_resolved`."""
    try:
        return path.resolve().is_relative_to(ws_resolved)
    except OSError:
        return False


def _extract_rule_trigger(text: str) -> str:
    clean = text.lstrip("\ufeff")
    if not clean.startswith("---"):
        return "always_on"
    fm, _ = parse_frontmatter(clean[:2048])
    raw = fm.get("trigger")
    if isinstance(raw, str) and raw.strip():
        return raw.strip().lower()
    return "always_on"


def _package_json_has_dependencies(pkg_path: Path) -> bool:
    """Return True if package.json declares any runtime/dev/workspace dependencies."""
    try:
        parsed = json.loads(pkg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return True
    if not isinstance(parsed, dict):
        return True
    for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies", "workspaces"):
        val = parsed.get(key)
        if isinstance(val, (dict, list)) and len(val) > 0:
            return True
    return False


def audit_cloud_rules_and_skills(
    workspace_root: Path,
    *,
    budget_bytes: int = CLOUD_RULES_BUDGET_BYTES,
) -> Dict[str, Any]:
    """Audit `.agents/` Turn-0 rules + skill frontmatter for <=24 KiB budget, home paths, and stdio MCPs."""
    ws_resolved = workspace_root.resolve()
    scanned_files: List[Dict[str, Any]] = []
    rules_bytes = 0
    skill_frontmatter_bytes = 0
    total_skill_body_bytes = 0
    hardcoded_paths: List[Dict[str, Any]] = []
    stdio_mcps: List[Dict[str, Any]] = []
    external_symlinks: List[Dict[str, Any]] = []

    candidates: List[Tuple[str, Path]] = []
    for top in ("AGENTS.md", "GEMINI.md"):
        p = workspace_root / top
        if p.is_file():
            candidates.append(("rule", p))
    rules_dir = workspace_root / ".agents" / "rules"
    if rules_dir.is_dir():
        candidates.extend(("rule", p) for p in sorted(rules_dir.glob("*.md"))[:100])
    skills_dir = workspace_root / ".agents" / "skills"
    if skills_dir.is_dir():
        candidates.extend(("skill", p) for p in sorted(skills_dir.glob("*/SKILL.md"))[:100])

    for kind, path in candidates:
        rel = path.relative_to(workspace_root).as_posix()
        if not _is_within_workspace(path, ws_resolved):
            external_symlinks.append(
                {
                    "path": rel,
                    "remediation": "Replace symlinks pointing outside the repository root with in-repo files for Ring 4 cloud sandboxes.",
                }
            )
            continue
        try:
            file_size = path.stat().st_size
            with path.open("rb") as fh:
                raw = fh.read(_MAX_AUDIT_READ_BYTES)
        except OSError:
            continue
        size = max(file_size, len(raw))
        text = raw.decode("utf-8", errors="replace")

        if kind == "skill":
            fm_bytes = _extract_frontmatter_bytes(text)
            skill_frontmatter_bytes += fm_bytes
            total_skill_body_bytes += size
            scanned_files.append(
                {
                    "path": rel,
                    "kind": "skill",
                    "bytes": fm_bytes,
                    "frontmatter_bytes": fm_bytes,
                    "full_bytes": size,
                }
            )
        else:
            trigger = _extract_rule_trigger(text)
            turn0_bytes = 0 if trigger == "manual" else (
                _extract_frontmatter_bytes(text) if trigger == "model_decision" else size
            )
            rules_bytes += turn0_bytes
            scanned_files.append(
                {
                    "path": rel,
                    "kind": "rule",
                    "trigger": trigger,
                    "bytes": turn0_bytes,
                    "full_bytes": size,
                }
            )

        for line_no, line in enumerate(text.splitlines(), start=1):
            for match in _LOCAL_HOME_PATH_RE.finditer(line):
                hardcoded_paths.append(
                    {
                        "path": rel,
                        "line": line_no,
                        "match": match.group(0),
                        "remediation": "Replace hardcoded user home path with relative path or environment variable.",
                    }
                )

    for rel_mcp in _MCP_CONFIG_CANDIDATES:
        cfg_path = workspace_root / rel_mcp
        if not cfg_path.is_file():
            continue
        if not _is_within_workspace(cfg_path, ws_resolved):
            external_symlinks.append(
                {
                    "path": rel_mcp,
                    "remediation": "Replace external MCP config symlink with an in-repo configuration.",
                }
            )
            continue
        try:
            with cfg_path.open("rb") as fh:
                parsed = json.loads(fh.read(_MAX_MCP_CONFIG_BYTES).decode("utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        if not isinstance(parsed, dict):
            continue
        servers = parsed.get("mcpServers") or parsed.get("servers") or {}
        if not isinstance(servers, dict):
            continue
        for srv_name, srv_cfg in servers.items():
            if not isinstance(srv_cfg, dict):
                continue
            transport = str(srv_cfg.get("transport") or srv_cfg.get("type") or "").strip().lower()
            has_cmd = bool(srv_cfg.get("command"))
            has_url = bool(srv_cfg.get("url") or srv_cfg.get("httpUrl"))
            if transport == "stdio" or (has_cmd and not has_url):
                stdio_mcps.append(
                    {
                        "file": rel_mcp,
                        "server": str(srv_name),
                        "remediation": "Cloud Remote Agents cannot run local stdio MCP servers; use OAuth/HTTP MCP or disable in cloud.",
                    }
                )

    total_bytes = rules_bytes + skill_frontmatter_bytes
    warnings: List[str] = []
    within_budget = total_bytes <= budget_bytes
    if not within_budget:
        warnings.append(
            f"Combined Turn-0 rules + skill frontmatter ({total_bytes} bytes) exceeds 24 KiB ({budget_bytes} bytes) cloud budget."
        )
    if hardcoded_paths:
        warnings.append(
            f"Detected {len(hardcoded_paths)} hardcoded local home path reference(s) in cloud rules/skills."
        )
    if stdio_mcps:
        warnings.append(
            f"Detected {len(stdio_mcps)} local stdio MCP server(s) incompatible with Ring 4 cloud sandboxes."
        )
    if external_symlinks:
        warnings.append(
            f"Skipped {len(external_symlinks)} symlink(s) resolving outside workspace root (unsafe/missing in Ring 4 cloud sandboxes)."
        )

    return {
        "total_bytes": total_bytes,
        "rules_bytes": rules_bytes,
        "skill_frontmatter_bytes": skill_frontmatter_bytes,
        "total_skill_body_bytes": total_skill_body_bytes,
        "budget_bytes": budget_bytes,
        "within_budget": within_budget,
        "scanned_files": scanned_files,
        "hardcoded_paths": hardcoded_paths,
        "stdio_mcps": stdio_mcps,
        "external_symlinks": external_symlinks,
        "warnings": warnings,
        "cloud_safe": within_budget and not hardcoded_paths and not stdio_mcps and not external_symlinks,
    }


def build_environment_json(
    workspace_root: Path,
    *,
    toolchains: List[str],
    bootstrap_agyis_cli: bool = True,
) -> Dict[str, Any]:
    """Build Antigravity `.agents/environment.json` with toolchain setup and pure-stdlib `agyis` CLI bootstrap."""
    install_steps: List[str] = []
    terminals: List[Dict[str, str]] = []

    if "python" in toolchains:
        if (workspace_root / "uv.lock").is_file():
            install_steps.append("if command -v uv >/dev/null 2>&1; then { uv sync --frozen || true; }; fi")
        elif (workspace_root / "requirements.txt").is_file():
            install_steps.append("python3 -m pip install -r requirements.txt")
        elif (workspace_root / "pyproject.toml").is_file():
            install_steps.append("{ python3 -m pip install -e . || true; }")

    if "node" in toolchains:
        if (workspace_root / "pnpm-lock.yaml").is_file():
            install_steps.append("pnpm install --frozen-lockfile")
        elif (workspace_root / "yarn.lock").is_file():
            install_steps.append("yarn install --frozen-lockfile")
        elif (workspace_root / "package-lock.json").is_file() or _package_json_has_dependencies(workspace_root / "package.json"):
            install_steps.append("{ npm ci || npm install; }")
        else:
            install_steps.append("if command -v npm >/dev/null 2>&1; then { npm ci || npm install; }; fi")

    if "rust" in toolchains:
        install_steps.append("cargo fetch")

    if "go" in toolchains:
        install_steps.append("go mod download")

    if bootstrap_agyis_cli:
        is_self_repo = (workspace_root / "harness" / "cli.py").is_file()
        if is_self_repo:
            install_steps.append("python3 -m pip install --no-deps --no-build-isolation -e .")
        else:
            install_steps.append(
                "{ python3 -m pip install --no-deps agyis-harness || true; }"
            )
        terminals.append({"name": "agyis-fitness", "command": "agyis audit aff --tests"})
        terminals.append({"name": "agyis-verify", "command": "agyis verify --anti-synthetic"})

    if not terminals:
        terminals.append({"name": "workspace-status", "command": "git status --short"})

    install_cmd = " && ".join(install_steps) if install_steps else "true"
    return {
        "install": install_cmd,
        "terminals": terminals,
    }


def build_surface_4b_hooks_json() -> Dict[str, Any]:
    """Build Surface 4B `.agents/hooks.json` with snake_case events targeting container tool names."""
    return {
        "schema_version": "surface_4b.hooks.v1",
        "hooks": {
            "pre_tool_execution": [
                {
                    "matcher": SURFACE_4B_TOOL_MATCHER,
                    "hooks": [
                        {
                            "type": "command",
                            "command": "agyis hook pre-tool-use",
                            "timeout_seconds": 10,
                        }
                    ],
                }
            ],
            "post_tool_execution": [
                {
                    "matcher": SURFACE_4B_TOOL_MATCHER,
                    "hooks": [
                        {
                            "type": "command",
                            "command": "agyis hook post-tool-use",
                            "timeout_seconds": 10,
                        }
                    ],
                }
            ],
        },
    }


def run_onboard_remote(
    workspace_root: Union[str, Path],
    *,
    emit_4b_hooks: bool = False,
    dry_run: bool = False,
    policy: Optional[AgyisPolicy] = None,
    git_runner: Optional[CliRunner] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Run Ring 4 remote-agent onboarding returning `(exit_code, result_dict)`."""
    ws = Path(workspace_root).resolve()
    if not ws.is_dir():
        return 1, {"ok": False, "error": f"Workspace directory does not exist: {ws}"}

    eff_policy = policy if policy is not None else load_policy_safe(workspace_root=ws)
    cleanroom = check_cloud_cleanroom(ws, policy=eff_policy, git_runner=git_runner)
    if not cleanroom.allowed:
        return 1, {
            "ok": False,
            "blocked": True,
            "workspace": str(ws),
            "error": "Hard Cloud Cleanroom Quarantine Gate blocked --remote-agent onboarding.",
            "cleanroom": cleanroom.to_dict(),
        }

    audit = audit_cloud_rules_and_skills(ws)
    toolchains = detect_project_toolchains(ws)
    env_cfg = build_environment_json(
        ws,
        toolchains=toolchains,
        bootstrap_agyis_cli=bool(eff_policy.cloud.bootstrap_agyis_cli),
    )

    env_path = ws / ".agents" / "environment.json"
    written_files: List[str] = []
    if not dry_run:
        atomic_write_json(env_path, env_cfg, indent=2, trailing_newline=True)
        written_files.append(str(env_path))

    hooks_cfg: Optional[Dict[str, Any]] = None
    hooks_path: Optional[Path] = None
    if emit_4b_hooks:
        hooks_cfg = build_surface_4b_hooks_json()
        hooks_path = ws / ".agents" / "hooks.json"
        if not dry_run:
            atomic_write_json(hooks_path, hooks_cfg, indent=2, trailing_newline=True)
            written_files.append(str(hooks_path))

    return 0, {
        "ok": True,
        "blocked": False,
        "dry_run": dry_run,
        "workspace": str(ws),
        "toolchains": toolchains,
        "bootstrap_agyis_cli": bool(eff_policy.cloud.bootstrap_agyis_cli),
        "cleanroom": cleanroom.to_dict(),
        "cloud_audit": audit,
        "environment_path": str(env_path),
        "environment": env_cfg,
        "hooks_4b_path": str(hooks_path) if hooks_path else None,
        "hooks_4b": hooks_cfg,
        "written_files": written_files,
    }


def cmd_onboard_remote(
    workspace: Union[Path, str, argparse.Namespace] = Path.cwd(),
    *,
    emit_4b_hooks: bool = False,
    dry_run: bool = False,
    json_output: bool = False,
) -> int:
    """CLI handler invoked when `agyis onboard --remote-agent` is executed."""
    if isinstance(workspace, argparse.Namespace):
        ws_raw = getattr(workspace, "path", None) or getattr(workspace, "workspace", None) or Path.cwd()
        ws = Path(ws_raw)
        emit_4b_hooks = bool(getattr(workspace, "emit_4b_hooks", emit_4b_hooks))
        dry_run = bool(getattr(workspace, "dry_run", dry_run))
        json_output = bool(getattr(workspace, "json", json_output))
    else:
        ws = Path(workspace)

    rc, result = run_onboard_remote(ws, emit_4b_hooks=emit_4b_hooks, dry_run=dry_run)
    if json_output:
        print(json.dumps(result, indent=2))
        return rc

    if rc != 0:
        sys.stderr.write(theme.badge("FAIL", str(result.get("error") or "Remote agent onboarding blocked."), stream=sys.stderr) + "\n")
        cleanroom = result.get("cleanroom") or {}
        for v in cleanroom.get("violations", []):
            sys.stderr.write(f"  - [{v['code']}] {v['path']}: {v['message']}\n")
            sys.stderr.write(f"    Fix: {v['remediation']}\n")
        return rc

    prefix = "[DRY-RUN] " if dry_run else ""
    print(theme.badge("PASS", f"{prefix}Ring 4 Cloud Remote Agent onboarding ready for {result['workspace']}"))
    print(f"  Toolchains: {', '.join(result['toolchains']) or 'generic'}")
    print(f"  Environment: {result['environment_path']}")
    if result.get("hooks_4b_path"):
        print(f"  Surface 4B Hooks: {result['hooks_4b_path']}")
    audit = result["cloud_audit"]
    print(
        f"  Rules/Skills Turn-0 Budget: {audit['total_bytes']} / {audit['budget_bytes']} bytes "
        f"(rules={audit.get('rules_bytes', 0)}B, skill_frontmatter={audit.get('skill_frontmatter_bytes', 0)}B, "
        f"skill_bodies={audit.get('total_skill_body_bytes', 0)}B; "
        f"{'OK' if audit['within_budget'] else 'OVER BUDGET'})"
    )
    for warn in audit.get("warnings", []):
        print(f"  {theme.badge('WARN')} {warn}")
    return 0


__all__ = [
    "CLOUD_RULES_BUDGET_BYTES",
    "SURFACE_4B_TOOL_MATCHER",
    "audit_cloud_rules_and_skills",
    "build_environment_json",
    "build_surface_4b_hooks_json",
    "cmd_onboard_remote",
    "detect_project_toolchains",
    "register_onboard_remote_flags",
    "run_onboard_remote",
]
