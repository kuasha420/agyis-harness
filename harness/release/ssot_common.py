# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared pure-stdlib SSOT helpers for `harness.release` and `pipeline.sync_ssot`.

Kept free of intra-harness top-level imports so the package DAG remains
strictly acyclic (AFF 100.0/100) and ADR-014 product/project boundaries hold.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import tomllib
from typing import Any, Dict, Mapping, Optional, Tuple
import unittest

SEMVER_PATTERN = r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?"
FROZEN_HTML_MARKER = 'data-historical-freeze="true"'

ASSET_QUERY_VER_MATCH_RE = re.compile(
    rf'(?:href|src)=["\'][^"\']+\.(?:css|js)\?v=(?P<ver>{SEMVER_PATTERN})["\']'
)
ASSET_QUERY_VER_SUB_RE = re.compile(
    rf'((?:href|src)=["\'][^"\']+\.(?:css|js)\?v=){SEMVER_PATTERN}(["\'])'
)


def is_historically_frozen_html(
    rel_path: str,
    content: str = "",
    *,
    include_blog_posts_dir: bool = False,
) -> bool:
    """Return True for archived/frozen Field Notes exempt from live metric & prose checks."""
    norm = rel_path.replace("\\", "/").lstrip("./")
    if FROZEN_HTML_MARKER in content:
        return True
    if include_blog_posts_dir and norm.startswith("website/blog/posts/"):
        return True
    return norm.startswith("website/blog/") and norm != "website/blog/index.html" and norm.endswith("/index.html")


def read_json_safe(path: Path) -> Dict[str, Any]:
    """Read a JSON object from disk, returning `{}` if missing, malformed, or non-dict."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def read_pyproject_meta(root: Path, *, default_name: str = "agyis-harness") -> Tuple[Optional[str], str]:
    """Read `(version, name)` from `<root>/pyproject.toml` with regex fallback."""
    py_ver: Optional[str] = None
    py_name = default_name
    py_file = root / "pyproject.toml"
    if not py_file.is_file():
        return py_ver, py_name
    py_raw = py_file.read_text(encoding="utf-8", errors="replace")
    try:
        py_doc = tomllib.loads(py_raw)
        proj = py_doc.get("project") if isinstance(py_doc, dict) else None
        if isinstance(proj, dict):
            if isinstance(proj.get("version"), str) and proj["version"].strip():
                py_ver = proj["version"].strip()
            if isinstance(proj.get("name"), str) and proj["name"].strip():
                py_name = proj["name"].strip()
    except (tomllib.TOMLDecodeError, ValueError):
        match = re.search(r'^version\s*=\s*"([^"]+)"', py_raw, re.M)
        if match:
            py_ver = match.group(1).strip()
    return py_ver, py_name


def read_pyproject_version(root: Path) -> str:
    """Return `[project].version` from `<root>/pyproject.toml`, or `""` if absent."""
    ver, _ = read_pyproject_meta(root)
    return ver or ""


def read_pyproject_release_meta(
    root: Path,
    *,
    codename_by_minor: Optional[Mapping[str, str]] = None,
) -> Dict[str, str]:
    """Read release `version` and `codename` from `pyproject.toml` (with optional minor fallback)."""
    version = ""
    codename = ""
    py_file = root / "pyproject.toml"
    if py_file.is_file():
        raw = py_file.read_text(encoding="utf-8", errors="replace")
        try:
            doc = tomllib.loads(raw)
            proj = doc.get("project") if isinstance(doc, dict) else None
            if isinstance(proj, dict) and isinstance(proj.get("version"), str):
                version = proj["version"].strip()
            tool = doc.get("tool") if isinstance(doc, dict) else None
            agyis_cfg = tool.get("agyis") if isinstance(tool, dict) else None
            if isinstance(agyis_cfg, dict) and isinstance(agyis_cfg.get("codename"), str):
                codename = agyis_cfg["codename"].strip()
        except (tomllib.TOMLDecodeError, ValueError):
            match = re.search(r'^version\s*=\s*"([^"]+)"', raw, re.M)
            if match:
                version = match.group(1).strip()
    if not codename and version and codename_by_minor:
        parts = version.split(".")
        if len(parts) >= 2:
            codename = codename_by_minor.get(f"{parts[0]}.{parts[1]}", "")
    return {"version": version, "codename": codename}


def count_cli_subcommands() -> Tuple[int, int]:
    """Return `(cli_subparsers, cli_logical_subcommands)` via lazy parser registration."""
    from harness.cli_parsers_core import register_core_parsers
    from harness.cli_parsers_ops import register_ops_parsers
    from harness.commands.code import register_code_parser
    from harness.commands.fleet import register_fleet_parser

    parser = argparse.ArgumentParser(prog="agyis", add_help=False)
    subparsers = parser.add_subparsers(dest="command")
    register_core_parsers(subparsers)
    register_ops_parsers(subparsers)
    register_code_parser(subparsers)
    register_fleet_parser(subparsers)
    name_parser_map = getattr(subparsers, "_name_parser_map", {})
    cli_subparsers = len(name_parser_map)
    cli_logical_subcommands = len({id(p) for p in name_parser_map.values()})
    return cli_subparsers, cli_logical_subcommands


def count_cli_logical_subcommands_safe() -> Optional[int]:
    """Count registered logical CLI subcommands directly from leaf parsers (acyclic)."""
    try:
        _, logical = count_cli_subcommands()
        return logical
    except (ImportError, AttributeError, TypeError, ValueError, RuntimeError):
        return None


def count_live_tests_and_modules(tests_dir: Path, workspace_root: Path) -> Tuple[int, int]:
    """Discover exact live unittest cases and `test_*.py` module file count offline."""
    if not tests_dir.is_dir():
        return 0, 0
    mod_count = sum(1 for p in tests_dir.rglob("test_*.py") if p.is_file())
    top_dir = workspace_root if (tests_dir / "__init__.py").is_file() else tests_dir
    orig_path = list(sys.path)
    try:
        for p_ins in (str(top_dir), str(workspace_root)):
            if p_ins not in sys.path:
                sys.path.insert(0, p_ins)
        suite = unittest.TestLoader().discover(start_dir=str(tests_dir), top_level_dir=str(top_dir))
        return suite.countTestCases(), mod_count
    finally:
        sys.path[:] = orig_path


__all__ = [
    "ASSET_QUERY_VER_MATCH_RE",
    "ASSET_QUERY_VER_SUB_RE",
    "FROZEN_HTML_MARKER",
    "SEMVER_PATTERN",
    "count_cli_logical_subcommands_safe",
    "count_cli_subcommands",
    "count_live_tests_and_modules",
    "is_historically_frozen_html",
    "read_json_safe",
    "read_pyproject_meta",
    "read_pyproject_release_meta",
    "read_pyproject_version",
]
