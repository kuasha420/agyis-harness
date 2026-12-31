# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Workspace SSOT Documentation, Manifest, Tool-Registry & Telemetry Sync Validator (Task 1.2D).

Pure `harness.release` validator with zero coupling to `pipeline/` (lazily imports `register_code_parser` and `register_fleet_parser` from `harness.commands`).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import tomllib
import unittest
from typing import Any, Dict, List, Optional, Tuple

from harness.subagents.roles import CANONICAL_ROLES
from harness.cli_parsers_core import register_core_parsers
from harness.cli_parsers_ops import register_ops_parsers
from harness.subagents.tool_registry import (
    ANTIGRAVITY_PLATFORM_TOOLS,
    CANONICAL_PLATFORM_TOOLS,
    LEGACY_PLATFORM_TOOL_ALIASES,
    MAX_AGENT_TOOLS,
    ROOT_PLAN_MODE_TOOLS,
    SWARM_RUNTIME_TOOLS,
)
from harness.utils import theme

_TEST_PARITY_DOCS: Tuple[str, ...] = (
    "README.md",
    "roadmap.md",
    "docs/taxonomy/project-ledger.md",
    "docs/official-specs/testing-contracts.md",
    "docs/official-specs/cli-palette.md",
    "docs/adr/README.md",
    "harness/rules/AGENTS.md",
)

_SKILL_PURITY_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("hardcoded repo test count", re.compile(r"\b\d,\d{3}\s+(?:hermetic\s+|automated\s+|unit\s+)?tests\b", re.I)),
    ("repo-local './agyis test' invocation", re.compile(r"\./agyis\s+test\b")),
    ("repo-local 'python3 -m harness.cli' invocation", re.compile(r"python3\s+-m\s+harness\.cli\b")),
    ("repo-local 'harness.cli ' reference", re.compile(r"\bharness\.cli\s+")),
)

_TOTAL_TEST_RE = re.compile(
    r"(?:Tests-(?P<badge>\d+)_Hermetic_Passing"
    r"|All\s+\*\*(?P<bold>\d[\d,]*)\*\*\s+unit,\s+integration"
    r"|\b(?P<count>\d[\d,]{3,})\s*(?:\*\*\s*)?(?:hermetic\s+|automated\s+|unit\s+|and\s+contract\s+|native\s+)*tests?\b)",
    re.I,
)
_MODULE_COUNT_RE = re.compile(
    r"(?:(?<![\d.])(?P<mods>\d{3})[`*]*\s+(?:total\s+)?(?:recursive\s+`[^`]+`\s+modules\b|test\s+(?:files|modules)\b)"
    r"|\bacross\s+[`*]*(?P<across>\d{3})[`*]*\s+(?:(?:recursive|total|hermetic)\s+)?(?:`[^`]+`\s+)?(?:test\s+)?(?:files|modules)\b"
    r"|(?:=|\()\s*[`*]*(?P<tot>\d{3})[`*]*\s+total\b)",
    re.I,
)
_HISTORICAL_LINE_MARKERS = (
    "Phases 1",
    "historical baseline",
    "pre-hardening baseline",
)
_HISTORICAL_ROW_VER_RE = re.compile(r"^\|\s*\*\*`v(?P<ver>[^`]+)`")

_SURFACE_PARITY_DOCS: Tuple[str, ...] = (
    "README.md",
    "roadmap.md",
    "docs/user_guide.md",
    "docs/developer_guide.md",
    "docs/adr/README.md",
    "docs/taxonomy/project-ledger.md",
    "docs/official-specs/cli-palette.md",
    "docs/official-specs/platform-surface-mapping.md",
    "docs/official-specs/lifecycle-hooks.md",
)
_SKILL_COUNT_RE = re.compile(
    r"(?:\*\*)?(?P<count>\d{2})\s+(?:modular\s+|product\s+|built-in\s+|shipped\s+)?skills(?:\*\*)?\b",
    re.I,
)
_LOGICAL_CLI_RE = re.compile(
    r"(?:\*\*)?(?P<count>\d{2})\s+logical\s+(?:CLI\s+)?(?:subcommands|commands)(?:\*\*)?\b",
    re.I,
)
_SUBPARSER_COUNT_RE = re.compile(
    r"(?:\*\*)?(?P<count>\d{2})\s+(?:CLI\s+)?subparsers?(?:\s+entries)?(?:\*\*)?\b",
    re.I,
)
_HOOK_BLOCK_COUNT_RE = re.compile(
    r"(?:\*\*)?(?P<count>\d+)\s+(?:hooks\.json\s+|hook\s+)blocks(?:\*\*)?\b",
    re.I,
)
_GLOBAL_AGENTS_LEAK_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("repo-local './agyis test' invocation", re.compile(r"\./agyis\s+test\b")),
    ("repo-local 'harness.cli test' invocation", re.compile(r"\bharness\.cli\s+test\b")),
    ("repo-local 'python3 -m harness.cli' invocation", re.compile(r"python3\s+-m\s+harness\.cli\b")),
)


def _is_historical_line(line: str, current_ver: Optional[str]) -> bool:
    if any(marker in line for marker in _HISTORICAL_LINE_MARKERS):
        return True
    row_match = _HISTORICAL_ROW_VER_RE.match(line)
    if row_match:
        row_ver = row_match.group("ver").strip()
        if not current_ver or row_ver != current_ver:
            return True
    return False
_SEMVER_PATTERN = r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?"
_OG_OVERLAY_VER_RE = re.compile(rf"\bVersion\s+(?P<ver>{_SEMVER_PATTERN})\b")
_ASSET_QUERY_VER_RE = re.compile(
    rf'(?:href|src)=["\'][^"\']+\.(?:css|js)\?v=(?P<ver>{_SEMVER_PATTERN})["\']'
)
_FROZEN_MARKER = 'data-historical-freeze="true"'
_SITE_RELEASE_VERSION_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("title/brand release version", re.compile(rf"\bAgyis(?:\s+Harness)?\s+(?P<ver>{_SEMVER_PATTERN})\b")),
    ("release tag URL", re.compile(rf"/releases/tag/v(?P<ver>{_SEMVER_PATTERN})\b")),
    ("install CTA version", re.compile(rf"\bInstall\s+v(?P<ver>{_SEMVER_PATTERN})\b")),
    ("verification ledger version", re.compile(rf"\bVersion\s+(?P<ver>{_SEMVER_PATTERN})\s+verification ledger\b")),
    ("wheel install version", re.compile(rf"\bfrozen\s+v(?P<ver>{_SEMVER_PATTERN})\s+wheel\b")),
    ("release link CTA version", re.compile(rf"\bView\s+v(?P<ver>{_SEMVER_PATTERN})\s+release\b")),
    ("brand card release version", re.compile(rf"\bfor\s+v(?P<ver>{_SEMVER_PATTERN})\s+release\s+links\b")),
)
_FLEET_MCP_CLAIM_RE = re.compile(r"(?:\*\*)?(?P<count>\d+)(?:\*\*)?\s+`?fleet_\*`?(?:\s+MCP)?\s+tools?\b", re.I)
_RE_CMD_CLAIM_RE = re.compile(r"(?:\*\*)?(?P<count>\d+)(?:\*\*)?\s+(?:RE|`agyis\s+re`)\s+(?:sub)?commands?\b", re.I)


def is_historically_frozen_html(rel_html: str, content: str) -> bool:
    """Return True for archived/frozen Field Notes exempt from live metric & prose checks."""
    norm = rel_html.replace("\\", "/").lstrip("./")
    if _FROZEN_MARKER in content:
        return True
    if norm.startswith("website/blog/") and norm != "website/blog/index.html" and norm.endswith("/index.html"):
        return True
    return False


def count_live_tests_and_modules(tests_dir: Path, workspace_root: Path) -> Tuple[int, int]:
    """Discover exact live unittest cases and test_*.py module file count."""
    if not tests_dir.is_dir():
        return 0, 0
    mod_count = sum(1 for p in tests_dir.rglob("test_*.py") if p.is_file())
    top_dir = workspace_root if (tests_dir / "__init__.py").is_file() else tests_dir
    orig_path = list(sys.path)
    try:
        for p_ins in (str(top_dir), str(workspace_root)):
            if p_ins not in sys.path:
                sys.path.insert(0, p_ins)
        loader = unittest.TestLoader()
        suite = loader.discover(start_dir=str(tests_dir), top_level_dir=str(top_dir))
        return suite.countTestCases(), mod_count
    finally:
        sys.path[:] = orig_path


def count_surface_inventory(workspace_root: Path) -> Dict[str, int]:
    """Count product skills, agent specs, hooks.json blocks, and registered CLI subparsers."""
    skills_dir = workspace_root / "harness" / "skills"
    agents_dir = workspace_root / "harness" / "agents"
    hooks_file = workspace_root / "harness" / "hooks" / "hooks.json"

    skills = sum(1 for p in skills_dir.glob("*/SKILL.md") if p.is_file()) if skills_dir.is_dir() else 0
    agents = sum(1 for p in agents_dir.glob("*.md") if p.is_file()) if agents_dir.is_dir() else 0
    hooks = 0
    if hooks_file.is_file():
        try:
            hdata = json.loads(hooks_file.read_text(encoding="utf-8"))
            if isinstance(hdata, dict):
                hooks = len(hdata)
        except (OSError, json.JSONDecodeError, ValueError):
            hooks = 0

    parser = argparse.ArgumentParser(prog="agyis", add_help=False)
    subparsers = parser.add_subparsers(dest="command")
    register_core_parsers(subparsers)
    register_ops_parsers(subparsers)
    from harness.commands.code import register_code_parser
    from harness.commands.fleet import register_fleet_parser

    register_code_parser(subparsers)
    register_fleet_parser(subparsers)
    name_parser_map = getattr(subparsers, "_name_parser_map", {})
    cli_subparsers = len(name_parser_map)
    cli_logical_subcommands = len({id(p) for p in name_parser_map.values()})
    return {
        "skills": skills,
        "agents": agents,
        "roles": len(CANONICAL_ROLES),
        "hooks": hooks,
        "cli_subparsers": cli_subparsers,
        "cli_logical_subcommands": cli_logical_subcommands,
    }


def _normalize_pep440_version(ver: str) -> str:
    """Canonicalize SemVer pre-release identifiers to PEP 440 form for uv.lock comparison."""
    s = ver.strip().lower()
    s = re.sub(r"[-.]?(?:alpha|a)\.?(\d+)", r"a\1", s)
    s = re.sub(r"[-.]?(?:beta|b)\.?(\d+)", r"b\1", s)
    s = re.sub(r"[-.]?(?:rc|c)\.?(\d+)", r"rc\1", s)
    s = re.sub(r"[-.]?dev\.?(\d+)", r".dev\1", s)
    return s


def _read_pyproject_meta(root: Path) -> Tuple[Optional[str], str]:
    """Read project version and name from pyproject.toml."""
    py_ver: Optional[str] = None
    py_name: str = "agyis-harness"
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
        m = re.search(r'^version\s*=\s*"([^"]+)"', py_raw, re.M)
        if m:
            py_ver = m.group(1).strip()
    return py_ver, py_name


def _check_plugin_manifests(root: Path, py_ver: Optional[str], mismatches: List[str]) -> Optional[str]:
    """Verify plugin.json variants match pyproject.toml version."""
    plugin_ver: Optional[str] = None
    for cand_rel in ("plugin.json", ".agents/plugin.json", ".claude-plugin/plugin.json"):
        p_file = root / cand_rel
        if not p_file.is_file():
            continue
        try:
            pdata = json.loads(p_file.read_text(encoding="utf-8"))
            ver = str(pdata.get("version") or "").strip() if isinstance(pdata, dict) else ""
            if cand_rel == "plugin.json":
                plugin_ver = ver or None
            if py_ver and ver and ver != py_ver:
                mismatches.append(f"Manifest version mismatch: pyproject.toml={py_ver} != {cand_rel}={ver}")
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            mismatches.append(f"Malformed manifest {cand_rel}: {exc}")
    if py_ver and not plugin_ver and (root / "plugin.json").is_file():
        mismatches.append("Missing version field in plugin.json")
    return plugin_ver


def _check_init_and_package_json(
    root: Path, py_ver: Optional[str], mismatches: List[str]
) -> Tuple[Optional[str], Optional[str]]:
    """Verify harness/__init__.py and package.json versions match pyproject.toml."""
    harness_init_ver: Optional[str] = None
    package_json_ver: Optional[str] = None

    init_file = root / "harness" / "__init__.py"
    if init_file.is_file():
        init_raw = init_file.read_text(encoding="utf-8", errors="replace")
        m_init = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', init_raw, re.M)
        if m_init:
            harness_init_ver = m_init.group(1).strip()
            if py_ver and harness_init_ver != py_ver:
                mismatches.append(
                    f"Manifest version mismatch: pyproject.toml={py_ver} != harness/__init__.py={harness_init_ver}"
                )
        elif py_ver:
            mismatches.append("Missing __version__ declaration in harness/__init__.py")

    pkg_json_file = root / "package.json"
    if pkg_json_file.is_file():
        try:
            pkg_data = json.loads(pkg_json_file.read_text(encoding="utf-8"))
            ver = str(pkg_data.get("version") or "").strip() if isinstance(pkg_data, dict) else ""
            package_json_ver = ver or None
            if py_ver and ver and ver != py_ver:
                mismatches.append(f"Manifest version mismatch: pyproject.toml={py_ver} != package.json={ver}")
            elif py_ver and not ver:
                mismatches.append("Missing version field in package.json")
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            mismatches.append(f"Malformed manifest package.json: {exc}")

    return harness_init_ver, package_json_ver


def _check_uv_lock_and_og_svg(
    root: Path, py_ver: Optional[str], py_name: str, mismatches: List[str]
) -> Tuple[Optional[str], Optional[str]]:
    """Verify uv.lock package version and og-overlay.svg banner match pyproject.toml."""
    uv_lock_ver: Optional[str] = None
    og_overlay_ver: Optional[str] = None

    uv_lock_file = root / "uv.lock"
    if uv_lock_file.is_file():
        try:
            lock_doc = tomllib.loads(uv_lock_file.read_text(encoding="utf-8", errors="replace"))
            packages = lock_doc.get("package") if isinstance(lock_doc, dict) else None
            if isinstance(packages, list):
                for pkg in packages:
                    if isinstance(pkg, dict) and pkg.get("name") in (py_name, "agyis-harness"):
                        ver = str(pkg.get("version") or "").strip()
                        if ver:
                            uv_lock_ver = ver
                            break
            if py_ver and uv_lock_ver and _normalize_pep440_version(uv_lock_ver) != _normalize_pep440_version(py_ver):
                mismatches.append(f"Manifest version mismatch: pyproject.toml={py_ver} != uv.lock={uv_lock_ver}")
            elif py_ver and not uv_lock_ver:
                mismatches.append(f"Missing package version entry for '{py_name}' in uv.lock")
        except (OSError, tomllib.TOMLDecodeError, ValueError) as exc:
            mismatches.append(f"Malformed lockfile uv.lock: {exc}")

    og_svg_file = root / "website" / "brand" / "svg" / "og-overlay.svg"
    if og_svg_file.is_file():
        og_raw = og_svg_file.read_text(encoding="utf-8", errors="replace")
        m_og = _OG_OVERLAY_VER_RE.search(og_raw)
        if m_og:
            og_overlay_ver = m_og.group("ver").strip()
            if py_ver and og_overlay_ver != py_ver:
                mismatches.append(
                    f"Manifest version mismatch: pyproject.toml={py_ver} != website/brand/svg/og-overlay.svg={og_overlay_ver}"
                )
        elif py_ver:
            mismatches.append("Missing 'Version <semver>' text in website/brand/svg/og-overlay.svg")

    return uv_lock_ver, og_overlay_ver


def _check_manifests(root: Path, mismatches: List[str]) -> Dict[str, Optional[str]]:
    """Verify pyproject.toml agrees with plugin.json, harness/__init__.py, package.json, uv.lock, and og-overlay.svg."""
    py_ver, py_name = _read_pyproject_meta(root)
    plugin_ver = _check_plugin_manifests(root, py_ver, mismatches)
    harness_init_ver, package_json_ver = _check_init_and_package_json(root, py_ver, mismatches)
    uv_lock_ver, og_overlay_ver = _check_uv_lock_and_og_svg(root, py_ver, py_name, mismatches)

    return {
        "pyproject_version": py_ver,
        "plugin_version": plugin_ver,
        "harness_init_version": harness_init_ver,
        "package_json_version": package_json_ver,
        "uv_lock_version": uv_lock_ver,
        "og_overlay_version": og_overlay_ver,
    }


def _check_tool_registry(root: Path, mismatches: List[str]) -> Dict[str, int]:
    """Verify Antigravity tool registry counts and SSOT specification doc parity."""
    counts = {
        "canonical": len(CANONICAL_PLATFORM_TOOLS),
        "max_agent_tools": MAX_AGENT_TOOLS,
        "swarm_runtime": len(SWARM_RUNTIME_TOOLS),
        "root_plan_mode": len(ROOT_PLAN_MODE_TOOLS),
        "legacy_aliases": len(LEGACY_PLATFORM_TOOL_ALIASES),
        "antigravity_platform_total": len(ANTIGRAVITY_PLATFORM_TOOLS),
    }
    if counts["canonical"] > MAX_AGENT_TOOLS:
        mismatches.append(f"CANONICAL_PLATFORM_TOOLS ({counts['canonical']}) exceeds MAX_AGENT_TOOLS ({MAX_AGENT_TOOLS})")
    overlap = CANONICAL_PLATFORM_TOOLS & ROOT_PLAN_MODE_TOOLS
    if overlap:
        mismatches.append(f"ROOT_PLAN_MODE_TOOLS overlaps CANONICAL_PLATFORM_TOOLS: {sorted(overlap)}")

    custom_agents_doc = root / "docs" / "official-specs" / "custom-agents.md"
    if custom_agents_doc.is_file():
        text = custom_agents_doc.read_text(encoding="utf-8", errors="replace")
        if re.search(r"\b(?:16|20)\b\s*canonical", text, re.I) or "totaling **32** entries" in text:
            mismatches.append("docs/official-specs/custom-agents.md still lists outdated canonical/total tool counts")

    adr_readme = root / "docs" / "adr" / "README.md"
    if adr_readme.is_file():
        text = adr_readme.read_text(encoding="utf-8", errors="replace")
        if re.search(r"\b16\s+canonical\b|\b28-tool\b|\b28\s+tools\b", text, re.I):
            mismatches.append("docs/adr/README.md still cites outdated 16 canonical or 28 tools figure")

    agent_builder_skill = root / "harness" / "skills" / "agent-builder" / "SKILL.md"
    if agent_builder_skill.is_file():
        text = agent_builder_skill.read_text(encoding="utf-8", errors="replace")
        if re.search(r"obsolete v1 names\s*\([^)]*manage_subagents", text, re.I):
            mismatches.append("harness/skills/agent-builder/SKILL.md still classifies canonical 'manage_subagents' as obsolete v1")
    return counts


def _check_doc_test_parity(
    root: Path,
    live_tests: int,
    live_modules: int,
    py_ver: Optional[str],
    mismatches: List[str],
) -> None:
    """Verify SSOT docs claim the live discovered test and module counts."""
    if live_tests <= 0:
        return
    for rel_path in _TEST_PARITY_DOCS:
        fpath = root / rel_path
        if not fpath.is_file():
            continue
        for idx, line in enumerate(fpath.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if _is_historical_line(line, py_ver):
                continue
            for tm in _TOTAL_TEST_RE.finditer(line):
                raw_num = (tm.group("badge") or tm.group("bold") or tm.group("count") or "").replace(",", "")
                if raw_num.isdigit():
                    claimed = int(raw_num)
                    if claimed >= 1500 and claimed != live_tests:
                        mismatches.append(f"{rel_path}:{idx} claims {claimed:,} tests (live discovered: {live_tests:,})")
            for mm in _MODULE_COUNT_RE.finditer(line):
                raw_mod = (mm.group("mods") or mm.group("across") or mm.group("tot") or "").strip()
                if raw_mod.isdigit() and int(raw_mod) >= 50 and int(raw_mod) != live_modules:
                    mismatches.append(f"{rel_path}:{idx} claims {raw_mod} test modules (live discovered: {live_modules})")


def _check_empirical_json_baselines(
    root: Path,
    surface: Dict[str, int],
    mismatches: List[str],
) -> Dict[str, Any]:
    """Verify Gate 0 empirical overview.json and eras.json parity against docs."""
    empirical: Dict[str, Any] = {}
    data_dir = root / "website" / "data"
    overview_file = data_dir / "overview.json"
    eras_file = data_dir / "eras.json"
    if overview_file.is_file():
        try:
            ov = json.loads(overview_file.read_text(encoding="utf-8"))
            if isinstance(ov, dict):
                totals = ov.get("totals") if isinstance(ov.get("totals"), dict) else ov
                inv = ov.get("workspace_inventory") if isinstance(ov.get("workspace_inventory"), dict) else ov
                sessions = totals.get("total_sessions")
                empirical["total_sessions"] = sessions
                for key_surf, surf_label in (("skills", "skills"), ("agents", "agents"), ("hooks", "hooks")):
                    node = inv.get(key_surf)
                    if isinstance(node, dict) and isinstance(node.get("count"), int) and surface.get(surf_label) is not None:
                        if node["count"] != surface[surf_label]:
                            mismatches.append(
                                f"website/data/overview.json {key_surf}.count={node['count']} != live {surface[surf_label]}"
                            )
                if sessions is not None:
                    sessions_fmt = f"{int(sessions):,}"
                    for rel_doc in ("docs/taxonomy/empirical-baselines.md", "README.md"):
                        df = root / rel_doc
                        if df.is_file() and sessions_fmt not in df.read_text(encoding="utf-8", errors="replace"):
                            mismatches.append(
                                f"{rel_doc} missing Gate 0 baseline '{sessions_fmt}' sessions from website/data/overview.json"
                            )
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            mismatches.append(f"Failed parsing website/data/overview.json: {exc}")

    if eras_file.is_file():
        try:
            er = json.loads(eras_file.read_text(encoding="utf-8"))
            era_list = er.get("eras") if isinstance(er, dict) else None
            if isinstance(era_list, list):
                empirical["eras_count"] = len(era_list)
                eb_doc = root / "docs" / "taxonomy" / "empirical-baselines.md"
                if eb_doc.is_file() and f"{len(era_list)} eras" not in eb_doc.read_text(encoding="utf-8", errors="replace"):
                    mismatches.append(
                        f"docs/taxonomy/empirical-baselines.md missing '{len(era_list)} eras' baseline from website/data/eras.json"
                    )
        except (OSError, json.JSONDecodeError, ValueError):
            pass
    return empirical


def _check_site_html_parity(
    root: Path,
    live_tests: int,
    py_ver: Optional[str],
    mismatches: List[str],
    *,
    check_asset_versions: bool = False,
) -> None:
    """Verify static website HTML routes match live test count, version, and `?v=` cache-busters."""
    site_dir = root / "website"
    if not site_dir.is_dir():
        return
    for html_file in sorted(site_dir.rglob("*.html")):
        rel_html = html_file.relative_to(root).as_posix()
        htxt = html_file.read_text(encoding="utf-8", errors="replace")
        frozen = is_historically_frozen_html(rel_html, htxt)
        for idx, line in enumerate(htxt.splitlines(), 1):
            if py_ver and check_asset_versions:
                for am in _ASSET_QUERY_VER_RE.finditer(line):
                    found_av = am.group("ver").strip()
                    if found_av != py_ver:
                        mismatches.append(
                            f"{rel_html}:{idx} asset query '?v={found_av}' != pyproject.toml '{py_ver}'"
                        )
            if frozen or _is_historical_line(line, py_ver):
                continue
            if live_tests > 0:
                for tm in _TOTAL_TEST_RE.finditer(line):
                    raw_num = (tm.group("badge") or tm.group("bold") or tm.group("count") or "").replace(",", "")
                    if raw_num.isdigit() and int(raw_num) >= 1500 and int(raw_num) != live_tests:
                        mismatches.append(f"{rel_html}:{idx} claims {int(raw_num):,} tests (live: {live_tests:,})")
            if py_ver:
                for label, pattern in _SITE_RELEASE_VERSION_PATTERNS:
                    for vm in pattern.finditer(line):
                        found_ver = vm.group("ver").strip()
                        if found_ver != py_ver:
                            mismatches.append(
                                f"{rel_html}:{idx} {label} '{found_ver}' != pyproject.toml '{py_ver}'"
                            )


def _check_extended_tool_and_re_parity(
    root: Path,
    py_ver: Optional[str],
    mismatches: List[str],
) -> None:
    """Verify SSOT docs match live `FLEET_MCP_TOOL_NAMES` and `agyis re` subcommand counts."""
    from harness.release.sync_check_site import count_fleet_mcp_tools, extract_re_commands

    live_fleet_tools = count_fleet_mcp_tools()
    live_re_cmds = len(extract_re_commands())
    for rel_path in _SURFACE_PARITY_DOCS:
        fpath = root / rel_path
        if not fpath.is_file():
            continue
        for idx, line in enumerate(fpath.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if _is_historical_line(line, py_ver):
                continue
            for fm in _FLEET_MCP_CLAIM_RE.finditer(line):
                claimed = int(fm.group("count"))
                if claimed != live_fleet_tools:
                    mismatches.append(
                        f"{rel_path}:{idx} claims {claimed} fleet_* MCP tools (live: {live_fleet_tools})"
                    )
            for rm in _RE_CMD_CLAIM_RE.finditer(line):
                claimed = int(rm.group("count"))
                if claimed >= 10 and claimed != live_re_cmds:
                    mismatches.append(
                        f"{rel_path}:{idx} claims {claimed} RE commands (live: {live_re_cmds})"
                    )


def _surfaces_has_release_schema(root: Path) -> bool:
    """Return True once website/data/surfaces.json adopts the v2.2 expanded schema (`release`)."""
    surfaces_file = root / "website" / "data" / "surfaces.json"
    if not surfaces_file.is_file():
        return False
    try:
        data = json.loads(surfaces_file.read_text(encoding="utf-8"))
        return isinstance(data, dict) and "release" in data
    except (OSError, json.JSONDecodeError, ValueError):
        return False


def _check_test_and_empirical_parity(
    root: Path,
    live_tests: int,
    live_modules: int,
    surface: Dict[str, int],
    include_site: bool,
    mismatches: List[str],
    py_ver: Optional[str] = None,
    *,
    strict_v22: Optional[bool] = None,
) -> Dict[str, Any]:
    """Verify SSOT docs against live test counts and Gate 0 empirical telemetry JSON bundles."""
    _check_doc_test_parity(root, live_tests, live_modules, py_ver, mismatches)
    empirical = _check_empirical_json_baselines(root, surface, mismatches)
    enforce_v22 = _surfaces_has_release_schema(root) if strict_v22 is None else bool(strict_v22)
    if enforce_v22:
        _check_extended_tool_and_re_parity(root, py_ver, mismatches)
    if include_site:
        _check_site_html_parity(
            root, live_tests, py_ver, mismatches, check_asset_versions=enforce_v22
        )
    return empirical


def _check_skill_purity(root: Path, mismatches: List[str]) -> None:
    """Enforce ADR-014 / PSL-INV-008 Product-Skill Purity across harness/skills/**/*.md."""
    skills_dir = root / "harness" / "skills"
    if not skills_dir.is_dir():
        return
    for md_file in sorted(skills_dir.rglob("*.md")):
        rel_path = md_file.relative_to(root).as_posix()
        text = md_file.read_text(encoding="utf-8", errors="replace")
        for idx, line in enumerate(text.splitlines(), 1):
            for label, pattern in _SKILL_PURITY_PATTERNS:
                if pattern.search(line):
                    mismatches.append(f"{rel_path}:{idx} violates Product-Skill Purity ({label})")


def _check_doc_surface_parity(
    root: Path,
    surface: Dict[str, int],
    py_ver: Optional[str],
    mismatches: List[str],
) -> None:
    """Verify doc surface-count parity (skills, logical CLI commands, subparsers, hook blocks)."""
    live_skills = surface.get("skills", 0)
    live_logical = surface.get("cli_logical_subcommands", 0)
    live_subparsers = surface.get("cli_subparsers", 0)
    live_hooks = surface.get("hooks", 0)

    for rel_path in _SURFACE_PARITY_DOCS:
        fpath = root / rel_path
        if not fpath.is_file():
            continue
        for idx, line in enumerate(fpath.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if _is_historical_line(line, py_ver):
                continue
            if live_skills > 0:
                for m in _SKILL_COUNT_RE.finditer(line):
                    claimed = int(m.group("count"))
                    if claimed >= 20 and claimed != live_skills:
                        mismatches.append(f"{rel_path}:{idx} claims {claimed} skills (live: {live_skills})")
            if live_logical > 0:
                for m in _LOGICAL_CLI_RE.finditer(line):
                    claimed = int(m.group("count"))
                    if claimed >= 20 and claimed != live_logical:
                        mismatches.append(
                            f"{rel_path}:{idx} claims {claimed} logical CLI commands (live: {live_logical})"
                        )
            if live_subparsers > 0:
                for m in _SUBPARSER_COUNT_RE.finditer(line):
                    claimed = int(m.group("count"))
                    if claimed >= 20 and claimed != live_subparsers:
                        mismatches.append(
                            f"{rel_path}:{idx} claims {claimed} CLI subparsers (live: {live_subparsers})"
                        )
            if live_hooks > 0:
                for m in _HOOK_BLOCK_COUNT_RE.finditer(line):
                    claimed = int(m.group("count"))
                    if claimed != live_hooks:
                        mismatches.append(f"{rel_path}:{idx} claims {claimed} hook blocks (live: {live_hooks})")


def _check_global_agents_ssot(root: Path, mismatches: List[str]) -> None:
    """Enforce GLOBAL_AGENTS.md SSOT at harness/rules/GLOBAL_AGENTS.md with zero repo-local CLI leaks."""
    canonical = root / "harness" / "rules" / "GLOBAL_AGENTS.md"
    stale_root = root / "GLOBAL_AGENTS.md"
    if stale_root.is_file() and canonical.is_file():
        mismatches.append(
            "Stale root GLOBAL_AGENTS.md exists alongside harness/rules/GLOBAL_AGENTS.md (SSOT violation)"
        )
    if canonical.is_file():
        text = canonical.read_text(encoding="utf-8", errors="replace")
        for idx, line in enumerate(text.splitlines(), 1):
            for label, pattern in _GLOBAL_AGENTS_LEAK_PATTERNS:
                if pattern.search(line):
                    mismatches.append(f"harness/rules/GLOBAL_AGENTS.md:{idx} leaks {label}")


def run_sync_check(
    workspace_root: Optional[Path] = None,
    *,
    include_site: bool = False,
    strict_v22: Optional[bool] = None,
) -> Dict[str, Any]:
    """Run all Wave 1.2 SSOT parity checks and return a structured report."""
    root = Path(workspace_root).resolve() if workspace_root is not None else Path.cwd().resolve()
    mismatches: List[str] = []

    manifests = _check_manifests(root, mismatches)
    tool_registry = _check_tool_registry(root, mismatches)
    _check_skill_purity(root, mismatches)
    _check_global_agents_ssot(root, mismatches)
    surface = count_surface_inventory(root)
    _check_doc_surface_parity(root, surface, manifests.get("pyproject_version"), mismatches)
    live_tests, live_modules = count_live_tests_and_modules(root / "tests", root)
    empirical = _check_test_and_empirical_parity(
        root,
        live_tests,
        live_modules,
        surface,
        include_site,
        mismatches,
        py_ver=manifests.get("pyproject_version"),
        strict_v22=strict_v22,
    )
    if include_site:
        from harness.release.sync_check_site import check_website_bundles

        check_website_bundles(root, mismatches, live_tests=live_tests, live_modules=live_modules)

    return {
        "status": "PASS" if not mismatches else "FAIL",
        "workspace": str(root),
        "include_site": include_site,
        "manifest": manifests,
        "tool_registry": tool_registry,
        "surface_inventory": surface,
        "tests": {
            "live_tests": live_tests,
            "live_modules": live_modules,
        },
        "empirical_baselines": empirical,
        "mismatches": mismatches,
    }


def format_sync_check_report(report: Dict[str, Any]) -> str:
    """Format human-readable terminal summary for `agyis audit sync-check`."""
    status_val = str(report.get("status", "FAIL"))
    badge_kind = "PASS" if status_val == "PASS" else "FAIL"
    lines = [
        theme.banner("Agyis SSOT Sync Check", badge_label=status_val, status=badge_kind),
        f" Manifest:    pyproject={report['manifest'].get('pyproject_version')} plugin={report['manifest'].get('plugin_version')}",
        (
            " Tools:       "
            f"canonical={report['tool_registry'].get('canonical')}/"
            f"{report['tool_registry'].get('max_agent_tools')}, "
            f"root_plan={report['tool_registry'].get('root_plan_mode')}, "
            f"legacy={report['tool_registry'].get('legacy_aliases')}, "
            f"total={report['tool_registry'].get('antigravity_platform_total')}"
        ),
        (
            " Surfaces:    "
            f"skills={report['surface_inventory'].get('skills')}, "
            f"agents={report['surface_inventory'].get('agents')}, "
            f"hooks={report['surface_inventory'].get('hooks')}, "
            f"cli_subparsers={report['surface_inventory'].get('cli_subparsers')} "
            f"({report['surface_inventory'].get('cli_logical_subcommands', report['surface_inventory'].get('cli_subparsers'))} logical)"
        ),
        f" Tests:       {report['tests'].get('live_tests'):,} live across {report['tests'].get('live_modules')} modules",
        f" IncludeSite: {report.get('include_site')}",
        theme.rule(),
    ]
    mismatches = report.get("mismatches") or []
    if not mismatches:
        lines.append(" " + theme.badge("PASS", "PASS: Zero SSOT drift detected."))
    else:
        lines.append(" " + theme.badge("FAIL", f"FAIL: {len(mismatches)} mismatch(es) detected:"))
        for item in mismatches:
            lines.append(f"  - {item}")
    lines.append(theme.rule("━"))
    return "\n".join(lines)
