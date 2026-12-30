# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Packaging and copy installation engine for Agyis harness (ADR-014, ADR-030).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Callable, List, Optional

from harness.runtime.tool_checks_common import find_hermetic_uv_python, find_uv_binary
from harness.utils.fs_links import is_link_or_junction, unlink_link_or_junction

_logger = logging.getLogger(__name__)


def build_frozen_wheel(source_dir: Path, output_dir: Path) -> Path:
    """Builds a binary wheel distribution using uv build (with pip fallback)."""
    if not (source_dir / "pyproject.toml").is_file():
        raise RuntimeError(
            f"Cannot build frozen wheel: pyproject.toml not found in {source_dir}. "
            "Use --copy mode when installing from a packaged wheel."
        )
    pip_cmd = [
        sys.executable,
        "-m",
        "pip",
        "wheel",
        "--no-deps",
        "-w",
        str(output_dir),
        str(source_dir),
    ]
    uv_bin = find_uv_binary()
    if uv_bin:
        cmd = [uv_bin, "build", "--wheel", "--out-dir", str(output_dir)]
    else:
        cmd = pip_cmd

    res = subprocess.run(
        cmd,
        cwd=str(source_dir),
        capture_output=True,
        text=True,
    )
    if res.returncode != 0 and uv_bin and "pyenv:" in (res.stderr or ""):
        res = subprocess.run(
            pip_cmd,
            cwd=str(source_dir),
            capture_output=True,
            text=True,
        )
    if res.returncode != 0:
        raise RuntimeError(
            f"Release wheel build failed (exit code {res.returncode}): {res.stderr or res.stdout}"
        )
    wheels = list(output_dir.glob("*.whl"))
    if not wheels:
        raise RuntimeError(f"No wheel artifact found in build output directory {output_dir}")
    return wheels[0]


def _remove_existing_path(dst: Path) -> None:
    """Safely remove an existing file, symlink, NTFS junction, or directory tree without following links."""
    if is_link_or_junction(dst):
        unlink_link_or_junction(dst)
    elif dst.is_dir():
        shutil.rmtree(dst)
    elif dst.exists():
        dst.unlink()


def _copy_tree_replace(src: Path, dst: Path, *, ignore: Optional[Callable[..., Any]] = None) -> None:
    """Replace ``dst`` directory tree with ``src``, falling back to in-place overlay on Windows file locks."""
    try:
        _remove_existing_path(dst)
        shutil.copytree(src, dst, ignore=ignore)
    except PermissionError:
        if sys.platform != "win32":
            raise
        shutil.copytree(src, dst, ignore=ignore, dirs_exist_ok=True)


_POSIX_HOOK_CMD_RE = re.compile(
    r"python3?\s+-m\s+harness\.hooks\.runner\s+([A-Za-z0-9_.-]+)"
)


def _resolve_windows_python_executable() -> str:
    """Pick a stable Windows Python 3.12+ interpreter path (hermetic uv Python -> current exe -> python)."""
    uv_py = find_hermetic_uv_python()
    if uv_py is not None and uv_py.is_file():
        return str(uv_py.resolve())
    if sys.executable and Path(sys.executable).is_file():
        return str(Path(sys.executable).resolve())
    found = shutil.which("python")
    return found or "python"


def _rewrite_windows_hook_entry(entry: Any, py: str, runner_script: Path) -> bool:
    """Rewrite a single hook entry dict from POSIX PYTHONPATH invocation to direct Windows Python."""
    if not isinstance(entry, dict):
        return False
    cmd = str(entry.get("command") or "")
    m = _POSIX_HOOK_CMD_RE.search(cmd)
    if not m:
        return False
    entry["command"] = f'"{py}" "{runner_script}" {m.group(1)}'
    return True


def _adapt_windows_installed_configs(target: Path, python_exe: Optional[str] = None) -> None:
    """Rewrite installed hooks.json, mcp_config.json, and sidecar.json for native Windows execution."""
    py = python_exe or _resolve_windows_python_executable()
    runner_script = (target / "harness" / "hooks" / "runner.py").resolve()

    hooks_dst = target / "hooks.json"
    if hooks_dst.is_file():
        try:
            data = json.loads(hooks_dst.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                changed = False
                for group in data.values():
                    if not isinstance(group, dict):
                        continue
                    for event_entries in group.values():
                        if not isinstance(event_entries, list):
                            continue
                        for matcher_block in event_entries:
                            if not isinstance(matcher_block, dict):
                                continue
                            if "command" in matcher_block and _rewrite_windows_hook_entry(
                                matcher_block, py, runner_script
                            ):
                                changed = True
                            nested_hooks = matcher_block.get("hooks")
                            if isinstance(nested_hooks, list):
                                for hook in nested_hooks:
                                    if _rewrite_windows_hook_entry(hook, py, runner_script):
                                        changed = True
                if changed:
                    hooks_dst.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            _logger.warning("Failed to adapt Windows hooks config %s: %s", hooks_dst, exc)

    mcp_dst = target / "mcp_config.json"
    if mcp_dst.is_file():
        try:
            data = json.loads(mcp_dst.read_text(encoding="utf-8"))
            servers = data.get("mcpServers") if isinstance(data, dict) else None
            if isinstance(servers, dict):
                changed = False
                for srv in servers.values():
                    if isinstance(srv, dict) and srv.get("command") == "python3":
                        srv["command"] = py
                        changed = True
                if changed:
                    mcp_dst.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            _logger.warning("Failed to adapt Windows MCP config %s: %s", mcp_dst, exc)

    sidecars_dir = target / "sidecars"
    if sidecars_dir.is_dir():
        for sc_json in sidecars_dir.glob("*/sidecar.json"):
            try:
                data = json.loads(sc_json.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("command") == "python3":
                    data["command"] = py
                    sc_json.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                _logger.warning("Failed to adapt Windows sidecar config %s: %s", sc_json, exc)


def copy_distributable_tree(
    source_dir: Path,
    target: Path,
    find_distributable_item: Callable[[str], Optional[Path]],
    skip_harness_package: bool = False,
) -> List[str]:
    """Copies distributable plugin assets from source to target directory."""
    installed_items: List[str] = []

    # 1. plugin.json
    plugin_src = find_distributable_item("plugin.json")
    if plugin_src and plugin_src.is_file():
        plugin_dst = target / "plugin.json"
        _remove_existing_path(plugin_dst)
        shutil.copy2(plugin_src, plugin_dst)
        installed_items.append("plugin.json")

    # 1b. assets/
    assets_src = find_distributable_item("assets")
    if assets_src and assets_src.is_dir():
        assets_dst = target / "assets"
        _copy_tree_replace(
            assets_src,
            assets_dst,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        installed_items.append("assets")

    # 1c. themes/
    themes_src = find_distributable_item("themes")
    if themes_src and themes_src.is_dir():
        themes_dst = target / "themes"
        _copy_tree_replace(
            themes_src,
            themes_dst,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        installed_items.append("themes")

    # 2. harness/ package directory
    if not skip_harness_package:
        harness_src = source_dir / "harness"
        if harness_src.is_dir():
            harness_dst = target / "harness"
            _copy_tree_replace(
                harness_src,
                harness_dst,
                ignore=shutil.ignore_patterns(
                    "__pycache__", "*.pyc", "*.pyo", "*.db*", "telemetry.db"
                ),
            )
            installed_items.append("harness")

    # 3. matrix.json
    matrix_src = find_distributable_item("matrix.json")
    if matrix_src and matrix_src.is_file():
        matrix_dst = target / "matrix.json"
        _remove_existing_path(matrix_dst)
        shutil.copy2(matrix_src, matrix_dst)
        installed_items.append("matrix.json")

    # 4. hooks.json
    hooks_src = find_distributable_item("hooks.json")
    if hooks_src and hooks_src.is_file():
        hooks_dst = target / "hooks.json"
        _remove_existing_path(hooks_dst)
        shutil.copy2(hooks_src, hooks_dst)
        installed_items.append("hooks.json")

    # 4b. mcp_config.json (owner-only 0600 per Antigravity CLI 1.5.29+ / 1.5.31+ credential hardening)
    mcp_src = find_distributable_item("mcp_config.json")
    if mcp_src and mcp_src.is_file():
        mcp_dst = target / "mcp_config.json"
        _remove_existing_path(mcp_dst)
        shutil.copy2(mcp_src, mcp_dst)
        try:
            os.chmod(mcp_dst, 0o600)
        except OSError:
            pass
        installed_items.append("mcp_config.json")

    # 5. skills/
    skills_src = find_distributable_item("skills")
    if skills_src and skills_src.is_dir():
        skills_dst = target / "skills"
        _copy_tree_replace(
            skills_src,
            skills_dst,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        installed_items.append("skills")

    # 5b. sidecars/ (preserve executable modes; skip cleanly when absent in source tree)
    sidecars_src = find_distributable_item("sidecars")
    if sidecars_src and sidecars_src.is_dir():
        sidecars_dst = target / "sidecars"
        _copy_tree_replace(
            sidecars_src,
            sidecars_dst,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        )
        installed_items.append("sidecars")

    # 6. Prune legacy custom agents directory from installed target (Zero-Custom-Agent migration)
    stale_agents_dir = target / "agents"
    if stale_agents_dir.exists() or stale_agents_dir.is_symlink():
        _remove_existing_path(stale_agents_dir)
    target_pkg_agents = target / "harness" / "agents"
    if target_pkg_agents.is_dir():
        for stale_md in target_pkg_agents.glob("*.md"):
            if stale_md.is_file() or stale_md.is_symlink():
                _remove_existing_path(stale_md)

    # 7. rules/
    rules_src = find_distributable_item("rules")
    global_candidates = [
        source_dir / "GLOBAL_AGENTS.md",
        source_dir / "harness" / "GLOBAL_AGENTS.md",
    ]
    if rules_src and rules_src.is_dir():
        global_candidates.append(rules_src / "GLOBAL_AGENTS.md")
    global_candidates.append(source_dir / "harness" / "rules" / "GLOBAL_AGENTS.md")
    global_rules_src = next((p for p in global_candidates if p.exists()), None)

    if (rules_src and rules_src.is_dir()) or global_rules_src is not None:
        rules_dst = target / "rules"
        _remove_existing_path(rules_dst)
        rules_dst.mkdir(parents=True, exist_ok=True)

        # Copy auxiliary markdown rules excluding repo-internal AGENTS.md
        if rules_src and rules_src.is_dir():
            for f in rules_src.glob("*.md"):
                if f.name not in ("AGENTS.md", "GLOBAL_AGENTS.md"):
                    shutil.copy2(f, rules_dst / f.name)

        # Scoped rule isolation: install GLOBAL_AGENTS.md into rules/AGENTS.md (Issue #53)
        if global_rules_src is not None:
            shutil.copy2(global_rules_src, rules_dst / "AGENTS.md")

        installed_items.append("rules")

    # Prune stale wheel artifacts (dist/, *.dist-info/) and removed entries in COPY mode (Issue #119)
    if not skip_harness_package and target.is_dir():
        installed_names = set(installed_items)
        for existing in list(target.iterdir()):
            if existing.name not in installed_names:
                _remove_existing_path(existing)

    if sys.platform == "win32":
        _adapt_windows_installed_configs(target)

    return installed_items
