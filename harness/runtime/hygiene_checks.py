# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Workspace and configuration hygiene audits for PSL Harness (ADR-014 / ADR-016).
"""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from harness.runtime.readiness_checks import (
    _detect_node_pm,
    _python_pkg_importable,
    check_database_port_conflicts,
    check_workspace_readiness,
)
from harness.utils.jsonc import loads_jsonc

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def check_duplicate_agents(config_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Audit ~/.gemini/config/agents/*.md and ~/.gemini/config/plugins/*/agents/*.md for duplicates (Issue #30)."""
    cfg = Path(config_dir).resolve() if config_dir is not None else Path.home() / ".gemini" / "config"
    agents_dir = cfg / "agents"
    plugins_dir = cfg / "plugins"

    standalone_agents: Dict[str, Path] = {}
    if agents_dir.is_dir():
        for f in sorted(agents_dir.glob("*.md")):
            if f.is_file() or f.is_symlink():
                standalone_agents[f.name] = f

    plugin_agents: Dict[str, List[Path]] = {}
    if plugins_dir.is_dir():
        for f in sorted(plugins_dir.glob("*/agents/*.md")):
            if f.is_file() or f.is_symlink():
                plugin_agents.setdefault(f.name, []).append(f)

    duplicate_names = sorted(set(standalone_agents.keys()) & set(plugin_agents.keys()))

    if duplicate_names:
        dups_info = []
        for name in duplicate_names:
            plugin_paths = [str(p) for p in plugin_agents[name]]
            dups_info.append({
                "agent": name,
                "standalone": str(standalone_agents[name]),
                "plugin_sources": plugin_paths,
            })
        return {
            "status": "WARNING",
            "duplicates": duplicate_names,
            "details": f"Duplicate agent definitions detected across standalone config and plugins: {', '.join(duplicate_names)}",
            "duplicate_items": dups_info,
            "remediation": (
                "Remove duplicate standalone agent files in ~/.gemini/config/agents/ "
                "or run 'python3 -m harness.cli install' to enforce single-source plugin delivery."
            ),
        }

    return {
        "status": "OK",
        "duplicates": [],
        "details": "No duplicate agent definitions detected between standalone config and plugins.",
        "duplicate_items": [],
        "remediation": None,
    }


def check_duplicate_skills(
    workspace_root: Optional[Path | str] = None,
    config_dir: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """Audit ~/.gemini/config/skills/, ~/.gemini/config/plugins/*/skills/, and <workspace>/.agents/skills/ for duplicate skills (Issue #52)."""
    cfg = Path(config_dir).resolve() if config_dir is not None else Path.home() / ".gemini" / "config"
    ws = Path(workspace_root).resolve() if workspace_root is not None else Path.cwd().resolve()

    standalone_skills: Dict[str, Path] = {}
    standalone_dir = cfg / "skills"
    if standalone_dir.is_dir():
        for item in sorted(standalone_dir.iterdir()):
            if item.is_dir() and not item.name.startswith("."):
                if (item / "SKILL.md").is_file() or any(item.glob("*.md")):
                    standalone_skills[item.name] = item

    plugin_skills: Dict[str, List[Path]] = {}
    plugins_dir = cfg / "plugins"
    if plugins_dir.is_dir():
        from harness.utils.workspace import is_harness_workspace
        ws_is_harness = is_harness_workspace(ws)
        ws_plugin_names: Set[str] = set()
        if ws_is_harness:
            ws_plugin_names.update(["psl-agy-harness", "agyis-harness"])
        ws_plugin_json = ws / "plugin.json"
        if ws_plugin_json.is_file():
            try:
                pdata = loads_jsonc(ws_plugin_json.read_text(encoding="utf-8"))
                if isinstance(pdata, dict) and pdata.get("name"):
                    ws_plugin_names.add(str(pdata["name"]))
            except (OSError, json.JSONDecodeError, ValueError):
                pass

        for plugin in sorted(plugins_dir.iterdir()):
            if plugin.is_dir() and not plugin.name.startswith("."):
                # Safety guard: ignore self-symlink or installed copy when workspace is the source repository
                try:
                    if plugin.resolve() == ws.resolve():
                        continue
                    if plugin.name in ws_plugin_names:
                        continue
                except OSError:
                    pass
                p_skills = plugin / "skills"
                if p_skills.is_dir():
                    for item in sorted(p_skills.iterdir()):
                        if item.is_dir() and not item.name.startswith("."):
                            if (item / "SKILL.md").is_file() or any(item.glob("*.md")):
                                plugin_skills.setdefault(item.name, []).append(item)

    workspace_skills: Dict[str, Path] = {}
    ws_skills_dir = ws / ".agents" / "skills"
    if ws_skills_dir.is_dir():
        for item in sorted(ws_skills_dir.iterdir()):
            if item.is_dir() and not item.name.startswith("."):
                if (item / "SKILL.md").is_file() or any(item.glob("*.md")):
                    workspace_skills[item.name] = item

    all_skill_names = sorted(set(standalone_skills.keys()) | set(plugin_skills.keys()) | set(workspace_skills.keys()))
    duplicate_names: List[str] = []
    dups_info: List[Dict[str, Any]] = []

    for name in all_skill_names:
        sources: List[Dict[str, str]] = []
        if name in standalone_skills:
            sources.append({"type": "standalone", "path": str(standalone_skills[name])})
        if name in plugin_skills:
            for p in plugin_skills[name]:
                sources.append({"type": "plugin", "path": str(p)})
        if name in workspace_skills:
            sources.append({"type": "workspace", "path": str(workspace_skills[name])})

        if len(sources) > 1:
            duplicate_names.append(name)
            dups_info.append({
                "skill": name,
                "sources": sources,
            })

    if duplicate_names:
        return {
            "status": "WARNING",
            "duplicates": duplicate_names,
            "details": f"Duplicate skill definitions detected across workspace, plugin, or config: {', '.join(duplicate_names)}",
            "duplicate_items": dups_info,
            "remediation": (
                "Prune redundant workspace skills with 'agyis skills --prune-duplicates' "
                "or run 'python3 -m harness.cli install' to enforce single-source plugin delivery."
            ),
        }

    return {
        "status": "PASS",
        "duplicates": [],
        "details": "No duplicate skill registrations detected across workspace, plugin, or config.",
        "duplicate_items": [],
        "remediation": None,
    }


def check_node_script_hygiene(workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """
    In packages with 'type': 'module', check .js files for CommonJS syntax (Issue #17).
    Audits .js files for require(, module.exports, or exports., recommending .cjs or ESM syntax.
    """
    ws = Path(workspace_root).resolve() if workspace_root is not None else Path.cwd().resolve()
    pkg_json = ws / "package.json"

    if not pkg_json.is_file():
        return {
            "status": "OK",
            "is_esm": False,
            "violations": [],
            "details": "No package.json found at workspace root.",
            "remediation": None,
        }

    try:
        data = json.loads(pkg_json.read_text(encoding="utf-8", errors="replace"))
    except (json.JSONDecodeError, OSError):
        return {
            "status": "OK",
            "is_esm": False,
            "violations": [],
            "details": "Malformed or unreadable package.json.",
            "remediation": None,
        }

    if not isinstance(data, dict) or data.get("type") != "module":
        return {
            "status": "OK",
            "is_esm": False,
            "violations": [],
            "details": "Package does not specify 'type': 'module' (CommonJS default).",
            "remediation": None,
        }

    ignored_dir_names = {
        "node_modules", ".git", ".venv", "venv", "dist", "dist-scripts", "build",
        "public", "coverage", ".cache", ".next", "__pycache__", ".agents", ".psl",
        ".agyis", "scratch", ".dirtyroom", "target", ".turbo", "out", ".out",
        ".svelte-kit", ".nuxt",
    }

    cjs_patterns = [
        (re.compile(r"\brequire\s*\("), "require("),
        (re.compile(r"\bmodule\.exports\b"), "module.exports"),
        (re.compile(r"\bexports\.[a-zA-Z0-9_$]+"), "exports."),
    ]

    candidate_js: List[Path] = []
    for root_dir, dirs, files in os.walk(ws):
        dirs[:] = [d for d in dirs if d not in ignored_dir_names]

        for fname in files:
            if fname.endswith(".js") and not fname.endswith(".min.js"):
                candidate_js.append(Path(root_dir) / fname)

    if candidate_js:
        from harness.runtime.aff import filter_gitignored_paths

        candidate_js = filter_gitignored_paths(ws, candidate_js)

    violations: List[Dict[str, Any]] = []
    for fpath in candidate_js:
        try:
            content = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        matched_patterns = []
        for regex, pat_label in cjs_patterns:
            if regex.search(content):
                matched_patterns.append(pat_label)

        if matched_patterns:
            try:
                rel = str(fpath.relative_to(ws))
            except ValueError:
                rel = str(fpath)
            violations.append({
                "file": rel,
                "patterns": matched_patterns,
            })

    if violations:
        violation_files = [v["file"] for v in violations]
        return {
            "status": "WARNING",
            "is_esm": True,
            "violations": violations,
            "details": (
                f"CommonJS syntax detected in {len(violations)} .js file(s) under 'type': 'module' package: "
                f"{', '.join(violation_files[:5])}{'...' if len(violation_files) > 5 else ''}"
            ),
            "remediation": (
                "Rename CommonJS scripts from '.js' to '.cjs' or convert to ES module "
                "syntax ('import' / 'export'). Under 'type': 'module', Node rejects CommonJS in '.js' files."
            ),
        }

    return {
        "status": "OK",
        "is_esm": True,
        "violations": [],
        "details": "Node script module hygiene verified: all .js files adhere to ESM syntax.",
        "remediation": None,
    }


def _collect_hooks_targets(hooks_path: Optional[Path]) -> List[Path]:
    """Return deduplicated hooks.json target paths to audit."""
    if hooks_path is not None:
        p = Path(hooks_path)
        return [p] if p.exists() else []
    candidates = (
        Path.cwd() / "hooks.json",
        Path.home() / ".gemini" / "config" / "hooks.json",
        Path.home() / ".gemini" / "config" / "plugins" / "agyis-harness" / "hooks.json",
        REPO_ROOT / "hooks.json",
        REPO_ROOT / "harness" / "hooks" / "hooks.json",
    )
    seen: Set[Path] = set()
    targets: List[Path] = []
    for cand in candidates:
        if cand.is_file():
            try:
                resolved = cand.resolve()
            except OSError:
                resolved = cand
            if resolved not in seen:
                seen.add(resolved)
                targets.append(cand)
    return targets


def _extract_direct_script_token(tokens: List[str]) -> Optional[str]:
    """Detect Format C direct Python script hook commands (e.g. `python3 /path/to/script.py`)."""
    if not tokens:
        return None
    head = Path(tokens[0]).name.lower()
    if head.endswith(".py"):
        return tokens[0]
    if re.match(r"^python(?:\d+(?:\.\d+)*)?$", head):
        for tok in tokens[1:]:
            if tok in ("-c", "-m"):
                return None
            if tok.startswith("-"):
                continue
            if tok.endswith(".py"):
                return tok
            return None
    return None


def _get_hook_module_resolver() -> Callable[[str], str]:
    """Return resolve_hook_module callable from runner or leaf fallback."""
    try:
        from harness.hooks.runner import resolve_hook_module
        return resolve_hook_module
    except ImportError:
        hook_modules = {
            "anti-drift": "harness.hooks.anti_drift_hook",
            "anti-loop": "harness.hooks.anti_loop_hook",
            "command-safety": "harness.hooks.command_safety_hook",
            "compactor": "harness.hooks.output_compactor_hook",
            "verification-fence": "harness.hooks.completion_fence_hook",
            "token-proximity": "harness.hooks.token_proximity_guard",
            "pre-invocation": "harness.hooks.pre_invocation_hook",
            "post-invocation": "harness.hooks.post_invocation_hook",
        }
        aliases = {
            "compaction-advisory": "pre-invocation",
            "compaction_advisory": "pre-invocation",
            "pre-invocation": "pre-invocation",
            "pre_invocation": "pre-invocation",
            "preinvocation": "pre-invocation",
            "post-invocation": "post-invocation",
            "post_invocation": "post-invocation",
            "postinvocation": "post-invocation",
            "session-start": "pre-invocation",
            "session_start": "pre-invocation",
            "sessionstart": "pre-invocation",
            "token-proximity-guard": "token-proximity",
        }

        def _fallback_resolve(name: str) -> str:
            clean = aliases.get((name or "").strip().lower().replace("_", "-"), (name or "").strip().lower().replace("_", "-"))
            if clean in hook_modules:
                return hook_modules[clean]
            raise ValueError(f"Unknown hook '{name}'. Supported hooks: {', '.join(sorted(hook_modules.keys()))}")

        return _fallback_resolve


def _extract_hook_commands(node: Any, out: List[str]) -> None:
    """Recursively collect non-empty hook command strings from hooks.json tree."""
    if isinstance(node, dict):
        cmd_val = node.get("command")
        if isinstance(cmd_val, str) and cmd_val.strip():
            out.append(cmd_val)
        for val in node.values():
            _extract_hook_commands(val, out)
    elif isinstance(node, list):
        for elem in node:
            _extract_hook_commands(elem, out)


def _classify_hook_command(
    cmd: str,
    target_path: Path,
    resolve_hook_module: Callable[[str], str],
    hooks_to_verify: Dict[str, str],
    scripts_to_verify: Dict[str, Path],
    failures: List[str],
) -> None:
    """Classify a single hooks.json command into module or script verification maps."""
    tokens = shlex.split(cmd.strip())
    if not tokens:
        return

    hook_name: Optional[str] = None
    for i, tok in enumerate(tokens):
        if tok in ("harness.hooks.runner", "runner") and i + 1 < len(tokens):
            hook_name = tokens[i + 1]
            break
        if tok == "hook" and i > 0 and ("cli" in tokens[i - 1] or Path(tokens[i - 1]).name in ("agyis", "psl")) and i + 1 < len(tokens):
            hook_name = tokens[i + 1]
            break

    if hook_name:
        try:
            hooks_to_verify[hook_name] = resolve_hook_module(hook_name)
            from harness.hooks.composite_dispatch import expand_hook_members

            for member_name in expand_hook_members(hook_name):
                hooks_to_verify[member_name] = resolve_hook_module(member_name)
        except (ValueError, ImportError, SyntaxError, OSError) as exc:
            failures.append(str(exc))
        return

    for i, tok in enumerate(tokens):
        if tok == "-m" and i + 1 < len(tokens):
            hooks_to_verify[tokens[i + 1]] = tokens[i + 1]
            return

    script_tok = _extract_direct_script_token(tokens)
    if script_tok:
        raw_script = Path(script_tok).expanduser()
        resolved_script = raw_script
        if not raw_script.is_absolute():
            for base_dir in (target_path.parent, Path.cwd(), REPO_ROOT):
                cand_script = base_dir / raw_script
                if cand_script.is_file():
                    resolved_script = cand_script
                    break
            else:
                resolved_script = target_path.parent / raw_script
        scripts_to_verify[script_tok] = resolved_script
        return

    failures.append(f"Could not resolve hook module from command: '{cmd}'")


def _verify_hooks_and_scripts(
    hooks_to_verify: Dict[str, str],
    scripts_to_verify: Dict[str, Path],
    failures: List[str],
) -> List[str]:
    """Verify imported hook modules expose main() and Python hook scripts compile cleanly."""
    checked_hooks: List[str] = []
    for hook_name, module_path in sorted(hooks_to_verify.items()):
        try:
            mod = importlib.import_module(module_path)
            if not hasattr(mod, "main") or not callable(getattr(mod, "main")):
                failures.append(f"Hook module '{module_path}' for '{hook_name}' does not expose callable main()")
            else:
                checked_hooks.append(hook_name)
        except Exception as exc:
            failures.append(f"Failed to load hook module '{module_path}' for '{hook_name}': {exc}")
        except SystemExit as se:
            failures.append(f"Hook module '{module_path}' exited on load with status: {se}")

    for script_label, script_path in sorted(scripts_to_verify.items()):
        if not script_path.is_file():
            failures.append(f"Hook script not found: '{script_path}'")
            continue
        try:
            compile(script_path.read_text(encoding="utf-8"), str(script_path), "exec")
            checked_hooks.append(script_label)
        except (OSError, SyntaxError, ValueError) as exc:
            failures.append(f"Invalid Python hook script '{script_path}': {exc}")
    return checked_hooks


def check_hooks_health(hooks_path: Optional[Path] = None) -> Dict[str, Any]:
    """
    Audits hooks.json targets (canonical, user config, plugin, and workspace),
    verifies every registered hook module exposes callable main() or every
    direct Python script target exists and compiles cleanly.
    (Issue #31 / ADR-016 / Task 1.2C.5)
    """
    legacy_failures: List[str] = []
    legacy_cli_hooks = Path.home() / ".gemini" / "antigravity-cli" / "hooks.json"
    if hooks_path is None and legacy_cli_hooks.exists() and not legacy_cli_hooks.is_symlink():
        legacy_failures.append(
            f"Legacy non-symlinked {legacy_cli_hooks} conflicts with canonical ~/.gemini/config/hooks.json."
        )

    targets = _collect_hooks_targets(hooks_path)
    if not targets:
        missing_path = str(hooks_path) if hooks_path is not None else str(REPO_ROOT / "hooks.json")
        return {
            "status": "WARNING",
            "hooks_path": missing_path,
            "audited_paths": [],
            "checked_hooks": [],
            "failures": legacy_failures + [f"hooks.json not found at {missing_path}."],
            "remediation": (
                "Run 'agyis doctor --heal' or symlink ~/.gemini/antigravity-cli/hooks.json to ~/.gemini/config/hooks.json, "
                "and restore hooks.json at workspace root or harness/hooks/hooks.json."
                if legacy_failures
                else "Create hooks.json at workspace root or restore harness/hooks/hooks.json."
            ),
        }

    resolve_hook_module = _get_hook_module_resolver()
    failures: List[str] = list(legacy_failures)
    hooks_to_verify: Dict[str, str] = {}
    scripts_to_verify: Dict[str, Path] = {}

    for target_path in targets:
        try:
            data = json.loads(target_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            failures.append(f"Malformed hooks.json at {target_path}: {exc}")
            continue
        file_commands: List[str] = []
        _extract_hook_commands(data, file_commands)
        if not file_commands:
            failures.append(f"No hook commands found in hooks.json at {target_path}.")
            continue
        for cmd in file_commands:
            _classify_hook_command(cmd, target_path, resolve_hook_module, hooks_to_verify, scripts_to_verify, failures)

    checked_hooks = _verify_hooks_and_scripts(hooks_to_verify, scripts_to_verify, failures)
    remediation = (
        "Fix hook module entrypoints or definitions in hooks.json:\n  - " + "\n  - ".join(failures)
        if failures
        else None
    )
    return {
        "status": "OK" if not failures else "WARNING",
        "hooks_path": str(targets[0]),
        "audited_paths": [str(p) for p in targets],
        "checked_hooks": sorted(set(checked_hooks)),
        "failures": failures,
        "remediation": remediation,
    }


def check_in_tree_skills_symlinks(
    workspace_root: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """
    Automated verification gate for in-tree skills deduplication.
    Enforces that any skills present in <workspace>/.agents/skills/ that mirror
    <workspace>/harness/skills/ MUST be symlinks pointing to ../../harness/skills/<name>
    and cannot be independent directory copies (Issue #52, GA Hardening).
    """
    ws = Path(workspace_root).resolve() if workspace_root is not None else Path.cwd().resolve()
    harness_skills_dir = ws / "harness" / "skills"
    agents_skills_dir = ws / ".agents" / "skills"

    if not harness_skills_dir.is_dir() or not agents_skills_dir.is_dir():
        return {
            "status": "PASS",
            "checked": 0,
            "violations": [],
            "details": "Workspace is not an in-tree harness development repository (no harness/skills or .agents/skills).",
            "remediation": None,
        }

    harness_skills = {
        item.name: item
        for item in harness_skills_dir.iterdir()
        if item.is_dir() and not item.name.startswith(".") and (item / "SKILL.md").is_file()
    }

    violations: List[Dict[str, str]] = []
    checked = 0

    for agent_skill in sorted(agents_skills_dir.iterdir()):
        if not agent_skill.is_dir() and not agent_skill.is_symlink():
            continue
        if agent_skill.name.startswith("."):
            continue

        skill_name = agent_skill.name
        if skill_name in harness_skills:
            checked += 1
            if not agent_skill.is_symlink():
                violations.append({
                    "skill": skill_name,
                    "path": str(agent_skill),
                    "reason": f"Skill directory is a physical copy instead of a symlink pointing to ../../harness/skills/{skill_name}",
                })
            else:
                target = os.readlink(agent_skill)
                expected_relative = f"../../harness/skills/{skill_name}"
                if target != expected_relative:
                    violations.append({
                        "skill": skill_name,
                        "path": str(agent_skill),
                        "target": target,
                        "reason": f"Symlink points to '{target}' instead of '{expected_relative}'",
                    })
                elif not agent_skill.is_dir():
                    violations.append({
                        "skill": skill_name,
                        "path": str(agent_skill),
                        "target": target,
                        "reason": f"Symlink points to '{target}' but target directory does not exist or is broken",
                    })

    if violations:
        violation_names = [v["skill"] for v in violations]
        return {
            "status": "FAIL",
            "checked": checked,
            "violations": violations,
            "details": f"In-tree skill duplication detected! {len(violations)} skill(s) in .agents/skills/ are not proper symlinks to harness/skills/: {', '.join(violation_names)}",
            "remediation": (
                "Replace duplicated skill directories in .agents/skills/ with relative symlinks to ../../harness/skills/<name> "
                "or run 'python3 -m harness.cli skills --prune-duplicates' to restore single-source hygiene."
            ),
        }

    return {
        "status": "PASS",
        "checked": checked,
        "violations": [],
        "details": f"All {checked} in-tree mirrored skills in .agents/skills/ are verified symlinks to harness/skills/.",
        "remediation": None,
    }


def _inspect_cloned_plugin(plugin_dir: Path, *, fetch: bool = False) -> Dict[str, Any]:
    """Inspect a single git-cloned plugin directory read-only."""
    def _git(*args: str, timeout: float = 5.0) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(plugin_dir), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    dirty = False
    branch = "unknown"
    upstream: Optional[str] = None
    ahead = 0
    behind = 0
    fetch_error: Optional[str] = None

    try:
        st_proc = _git("status", "--porcelain")
        dirty = bool(st_proc.stdout.strip()) if st_proc.returncode == 0 else False
        br_proc = _git("rev-parse", "--abbrev-ref", "HEAD")
        if br_proc.returncode == 0 and br_proc.stdout.strip():
            branch = br_proc.stdout.strip()
        up_proc = _git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
        if up_proc.returncode == 0 and up_proc.stdout.strip():
            upstream = up_proc.stdout.strip()
        if fetch and upstream:
            f_proc = _git("fetch", "--quiet", timeout=10.0)
            if f_proc.returncode != 0:
                fetch_error = (f_proc.stderr or f_proc.stdout or "git fetch failed").strip()
        if upstream:
            cnt_proc = _git("rev-list", "--left-right", "--count", f"HEAD...{upstream}")
            if cnt_proc.returncode == 0:
                parts = cnt_proc.stdout.strip().split()
                if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                    ahead, behind = int(parts[0]), int(parts[1])
    except (subprocess.SubprocessError, OSError) as exc:
        fetch_error = str(exc)

    state = "behind" if behind > 0 else ("dirty" if dirty else ("up_to_date" if upstream else "no_upstream"))
    return {
        "name": plugin_dir.name,
        "path": str(plugin_dir),
        "branch": branch,
        "upstream": upstream,
        "dirty": dirty,
        "ahead": ahead,
        "behind": behind,
        "state": state,
        "fetch_error": fetch_error,
    }


def check_cloned_plugins(
    config_dir: Optional[Path | str] = None,
    *,
    fetch: bool = False,
) -> Dict[str, Any]:
    """Audit non-marketplace git-cloned plugins under <config_dir>/plugins/*."""
    from harness.utils.context import get_config_dir

    cfg_root = get_config_dir(config_dir)
    plugins_dir = cfg_root / "plugins"
    entries: List[Dict[str, Any]] = []
    if plugins_dir.is_dir():
        for cand in sorted(plugins_dir.iterdir()):
            if cand.name.startswith(".") or cand.name in ("agyis-harness", "psl-agy-harness"):
                continue
            if cand.is_dir() and (cand / ".git").exists():
                entries.append(_inspect_cloned_plugin(cand, fetch=fetch))

    behind_names = [e["name"] for e in entries if e["behind"] > 0]
    dirty_names = [e["name"] for e in entries if e["dirty"]]
    if behind_names:
        status = "WARNING"
        details = f"{len(behind_names)} git-cloned plugin(s) behind upstream: {', '.join(behind_names)}"
        remediation: Optional[str] = "Run 'agyis upgrade --plugins' to update clean git-cloned plugins."
    elif entries:
        status = "OK"
        dirty_note = f" ({len(dirty_names)} dirty)" if dirty_names else ""
        details = f"{len(entries)} git-cloned plugin(s) up to date{dirty_note}."
        remediation = None
    else:
        status = "OK"
        details = "No non-marketplace git-cloned plugins detected."
        remediation = None

    return {
        "status": status,
        "plugins_dir": str(plugins_dir),
        "plugins": entries,
        "cloned_count": len(entries),
        "behind_count": len(behind_names),
        "dirty_count": len(dirty_names),
        "details": details,
        "remediation": remediation,
    }


__all__ = [
    "_detect_node_pm",
    "_python_pkg_importable",
    "check_cloned_plugins",
    "check_database_port_conflicts",
    "check_duplicate_agents",
    "check_duplicate_skills",
    "check_hooks_health",
    "check_in_tree_skills_symlinks",
    "check_node_script_hygiene",
    "check_workspace_readiness",
]
