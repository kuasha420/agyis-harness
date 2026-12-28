# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Packaging and copy installation engine for Agyis harness (ADR-014, ADR-030).
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Callable, List, Optional

from harness.runtime.tool_checks_common import find_uv_binary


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
    """Safely remove an existing file, symlink, or directory tree without following symlinks."""
    if dst.is_symlink():
        dst.unlink()
    elif dst.is_dir():
        shutil.rmtree(dst)
    elif dst.exists():
        dst.unlink()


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
        _remove_existing_path(assets_dst)
        shutil.copytree(
            assets_src,
            assets_dst,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        installed_items.append("assets")

    # 1c. themes/
    themes_src = find_distributable_item("themes")
    if themes_src and themes_src.is_dir():
        themes_dst = target / "themes"
        _remove_existing_path(themes_dst)
        shutil.copytree(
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
            _remove_existing_path(harness_dst)
            shutil.copytree(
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
        _remove_existing_path(skills_dst)
        shutil.copytree(
            skills_src,
            skills_dst,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        installed_items.append("skills")

    # 5b. sidecars/ (preserve executable modes; skip cleanly when absent in source tree)
    sidecars_src = find_distributable_item("sidecars")
    if sidecars_src and sidecars_src.is_dir():
        sidecars_dst = target / "sidecars"
        _remove_existing_path(sidecars_dst)
        shutil.copytree(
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

    return installed_items
