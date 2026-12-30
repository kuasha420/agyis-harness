#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Single-Command Deterministic SSOT Fact & Partial Synchronizer (`pipeline.sync_ssot`).

Pure-stdlib engine synchronizing:
- Delimited fact markers: `<!-- agyis:fact:KEY -->value<!-- /agyis:fact -->`
- HTML static fallbacks: `<tag ... data-metric="KEY" ...>value</tag>`
- Asset cache-busters: `?v=<semver>` on `.css`/`.js` href/src attributes
- Shared partial blocks: `<!-- agyis:partial:NAME key="val" -->...<!-- /agyis:partial:NAME -->`
  reading from `website/_partials/{NAME}.html` when present

Strictly skips any file containing `data-historical-freeze="true"` or under
`website/blog/posts/` or `website/blog/<slug>/index.html`.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import tomllib
from typing import Any, Dict, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent

_SEMVER_RE = r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?"
_FACT_MARKER_RE = re.compile(
    r"(<!--\s*agyis:fact:(?P<key>[A-Za-z0-9_.-]+)\s*-->)(?P<val>.*?)(<!--\s*/agyis:fact\s*-->)",
    re.DOTALL,
)
_DATA_METRIC_RE = re.compile(
    r'(<(?P<tag>[A-Za-z][A-Za-z0-9]*)\b[^>]*\bdata-metric="(?P<key>[A-Za-z0-9_.-]+)"[^>]*>)(?P<val>[^<]*)(</(?P=tag)>)'
)
_ASSET_QUERY_VER_RE = re.compile(
    rf'((?:href|src)=["\'][^"\']+\.(?:css|js)\?v=){_SEMVER_RE}(["\'])'
)
_PARTIAL_BLOCK_RE = re.compile(
    r"(<!--\s*agyis:partial:(?P<name>[A-Za-z0-9_-]+)(?P<attrs>[^>]*)-->)(?P<body>.*?)(<!--\s*/agyis:partial:(?P=name)\s*-->)",
    re.DOTALL,
)
_ATTR_RE = re.compile(r'([A-Za-z0-9_-]+)\s*=\s*"([^"]*)"')
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_-]+)\s*\}\}")
_FROZEN_MARKER = 'data-historical-freeze="true"'

DEFAULT_DOC_TARGETS: Tuple[str, ...] = (
    "README.md",
    "INSTALL.md",
    "roadmap.md",
    "docs/taxonomy/project-ledger.md",
    "docs/taxonomy/empirical-baselines.md",
    "docs/runbooks/telemetry-and-fleet.md",
    "docs/official-specs/cli-palette.md",
    "docs/user_guide.md",
    "docs/developer_guide.md",
)


def _read_json_safe(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def _read_pyproject_version(root: Path) -> str:
    py_file = root / "pyproject.toml"
    if not py_file.is_file():
        return ""
    raw = py_file.read_text(encoding="utf-8", errors="replace")
    try:
        doc = tomllib.loads(raw)
        ver = doc.get("project", {}).get("version")
        if isinstance(ver, str):
            return ver.strip()
    except (tomllib.TOMLDecodeError, ValueError):
        pass
    m = re.search(r'^version\s*=\s*"([^"]+)"', raw, re.M)
    return m.group(1).strip() if m else ""


def _fmt_int(value: Any) -> Optional[str]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return f"{int(value):,}"


def _fmt_pct(value: Any, decimals: int = 2) -> Optional[str]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return f"{float(value):.{decimals}f}%"


def _load_facts_from_surfaces(surfaces: Dict[str, Any], facts: Dict[str, str]) -> None:
    rel = surfaces.get("release")
    if isinstance(rel, dict):
        if rel.get("version"):
            facts.setdefault("version", str(rel["version"]))
            facts.setdefault("version_tag", f"v{rel['version']}")
        if rel.get("codename"):
            facts["codename"] = str(rel["codename"])

    tests = surfaces.get("tests")
    if isinstance(tests, dict):
        if (lt := _fmt_int(tests.get("live_tests"))) is not None:
            facts["live_tests"] = lt
            facts["live_tests_raw"] = str(int(tests["live_tests"]))
        if (lm := _fmt_int(tests.get("live_modules"))) is not None:
            facts["live_modules"] = lm

    inv = surfaces.get("inventory")
    if isinstance(inv, dict):
        for key in (
            "skills_count",
            "roles_count",
            "agents_count",
            "hooks_count",
            "cli_subcommands",
            "fleet_mcp_tools",
            "re_subcommands",
            "themes_count",
            "sidecars_count",
        ):
            if (formatted := _fmt_int(inv.get(key))) is not None:
                facts[key] = formatted
        if isinstance(inv.get("aff"), (int, float)):
            facts["aff_score"] = f"{float(inv['aff']):.1f}/100"
            facts["aff_score_short"] = f"{float(inv['aff']):.1f}"


def _load_facts_from_overview(overview: Dict[str, Any], facts: Dict[str, str]) -> None:
    totals = overview.get("totals")
    if isinstance(totals, dict):
        for key in ("total_sessions", "total_steps", "total_tool_calls", "total_interventions", "titan_sessions"):
            if (formatted := _fmt_int(totals.get(key))) is not None:
                facts[key] = formatted
        if (pct := _fmt_pct(totals.get("overall_tool_error_rate_pct"))) is not None:
            facts["tool_error_rate_pct"] = pct
        if (pct := _fmt_pct(totals.get("adjusted_fail_rate_pct"))) is not None:
            facts["adjusted_fail_rate_pct"] = pct
        if isinstance(totals.get("overall_session_intervention_rate"), (int, float)):
            facts["overall_session_intervention_rate"] = f"{float(totals['overall_session_intervention_rate']):.2f}"

    inv = overview.get("workspace_inventory")
    if isinstance(inv, dict):
        aff = inv.get("aff")
        if isinstance(aff, dict) and isinstance(aff.get("score"), (int, float)):
            facts.setdefault("aff_score", f"{float(aff['score']):.1f}/100")
            facts.setdefault("aff_score_short", f"{float(aff['score']):.1f}")
            if (sf := _fmt_int(aff.get("scanned_files"))) is not None:
                facts.setdefault("aff_files", sf)
            if (sa := _fmt_int(aff.get("scanned_assets"))) is not None:
                facts.setdefault("aff_assets", sa)
        skills = inv.get("skills")
        if isinstance(skills, dict) and (sc := _fmt_int(skills.get("count"))) is not None:
            facts.setdefault("skills_count", sc)
        hooks = inv.get("hooks")
        if isinstance(hooks, dict) and (hc := _fmt_int(hooks.get("count"))) is not None:
            facts.setdefault("hooks_count", hc)


def _load_facts_from_xray(xray: Dict[str, Any], facts: Dict[str, str]) -> None:
    consts = xray.get("constants")
    if isinstance(consts, dict):
        if isinstance(consts.get("code_index_warm_ms"), (int, float)):
            facts["code_index_warm_ms"] = f"{float(consts['code_index_warm_ms']):.2f} ms"
        if (pw := _fmt_int(consts.get("peer_wakeup_latency_ms"))) is not None:
            facts["peer_wakeup_latency_ms"] = f"{pw} ms"
        if (fm := _fmt_int(consts.get("fleet_mcp_tools_count"))) is not None:
            facts.setdefault("fleet_mcp_tools", fm)

    comp = xray.get("compactor_benchmarks")
    if isinstance(comp, dict) and isinstance(comp.get("summary"), dict):
        summ = comp["summary"]
        for key in ("l3_saved_pct", "l2_saved_pct", "l1_saved_pct"):
            if (pct := _fmt_pct(summ.get(key))) is not None:
                facts[f"compactor_{key}"] = f"-{pct}"


def load_ssot_facts(repo_root: Path) -> Dict[str, str]:
    """Load canonical fact dictionary from pyproject.toml and website/data/*.json."""
    root = Path(repo_root).resolve()
    data_dir = root / "website" / "data"
    facts: Dict[str, str] = {}

    version = _read_pyproject_version(root)
    if version:
        facts["version"] = version
        facts["version_tag"] = f"v{version}"

    _load_facts_from_surfaces(_read_json_safe(data_dir / "surfaces.json"), facts)
    _load_facts_from_overview(_read_json_safe(data_dir / "overview.json"), facts)
    _load_facts_from_xray(_read_json_safe(data_dir / "xray.json"), facts)

    eras = _read_json_safe(data_dir / "eras.json")
    if isinstance(eras.get("eras"), list):
        facts["eras_count"] = str(len(eras["eras"]))

    return facts


def is_frozen_path(rel_posix: str, content: str) -> bool:
    """Return True for historical Field Notes and post source files that must never be mutated."""
    norm = rel_posix.replace("\\", "/").lstrip("./")
    if _FROZEN_MARKER in content:
        return True
    if norm.startswith("website/blog/posts/"):
        return True
    if norm.startswith("website/blog/") and norm != "website/blog/index.html" and norm.endswith("/index.html"):
        return True
    return False


_NAV_KEYS: Tuple[str, ...] = (
    "home",
    "regent",
    "xray",
    "telemetry",
    "cognitive",
    "hud_re",
    "blog",
    "brand",
)

_DEFAULT_ERA_SWITCHER_HTML = (
    '      <div class="footer-era-preview">\n'
    '        <span class="footer-era-label">Era preview</span>\n'
    '        <div class="era-switcher" data-era-switcher role="group" aria-label="Release era theme preview">\n'
    '          <button type="button" class="era-switcher-btn is-active" data-era-option="xray" aria-pressed="true">X-Ray</button>\n'
    '          <button type="button" class="era-switcher-btn" data-era-option="crimson" aria-pressed="false">Regent</button>\n'
    '          <button type="button" class="era-switcher-btn" data-era-option="aegis" aria-pressed="false">Aegis</button>\n'
    '        </div>\n'
    '      </div>\n'
)


def _render_partial(partials_dir: Path, name: str, attrs_raw: str, facts: Dict[str, str]) -> Optional[str]:
    partial_file = partials_dir / f"{name}.html"
    if not partial_file.is_file():
        return None
    template = partial_file.read_text(encoding="utf-8")
    ctx: Dict[str, str] = {
        "version": facts.get("version", ""),
        "version_tag": facts.get("version_tag", ""),
        "root": ".",
        "logo": "assets/logo.svg",
        "site_name": "Agyis",
        "footer_legal_extra": "",
        "era_switcher": _DEFAULT_ERA_SWITCHER_HTML,
    }
    for k, v in _ATTR_RE.findall(attrs_raw):
        ctx[k] = v

    if ctx.get("era_switcher", "true").lower() in ("false", "0", "none", "off"):
        ctx["era_switcher"] = ""
    elif ctx.get("era_switcher", "true").lower() in ("true", "1", "on"):
        ctx["era_switcher"] = _DEFAULT_ERA_SWITCHER_HTML

    active = ctx.get("active", "").replace("-", "_")
    for key in _NAV_KEYS:
        is_active = key == active
        ctx[f"active_{key}"] = ' aria-current="page"' if is_active else ""
        ctx[f"active_{key}_cls"] = " is-active" if is_active else ""
        ctx[f"active_{key}_aria"] = ' aria-current="page"' if is_active else ""

    rendered = _PLACEHOLDER_RE.sub(lambda match: ctx.get(match.group(1), ""), template)
    header_cls = ctx.get("header_class", "").strip()
    if name == "nav" and header_cls:
        rendered = rendered.replace('<header class="site-header">', f'<header class="site-header {header_cls}">', 1)
    return rendered


def sync_text(
    text: str,
    facts: Dict[str, str],
    *,
    is_html: bool,
    partials_dir: Optional[Path] = None,
) -> Tuple[str, int]:
    """Apply all deterministic SSOT substitutions to a single document text."""
    updated = text
    changes = 0

    def _fact_sub(match: re.Match[str]) -> str:
        nonlocal changes
        key = match.group("key")
        if key not in facts:
            return match.group(0)
        new_val = facts[key]
        if new_val != match.group("val"):
            changes += 1
        return f"{match.group(1)}{new_val}{match.group(4)}"

    updated = _FACT_MARKER_RE.sub(_fact_sub, updated)

    if is_html:
        def _metric_sub(match: re.Match[str]) -> str:
            nonlocal changes
            key = match.group("key")
            if key not in facts:
                return match.group(0)
            new_val = facts[key]
            if new_val != match.group("val"):
                changes += 1
            return f"{match.group(1)}{new_val}{match.group(5)}"

        updated = _DATA_METRIC_RE.sub(_metric_sub, updated)

        version = facts.get("version")
        if version:
            def _ver_sub(match: re.Match[str]) -> str:
                nonlocal changes
                repl = f"{match.group(1)}{version}{match.group(2)}"
                if repl != match.group(0):
                    changes += 1
                return repl

            updated = _ASSET_QUERY_VER_RE.sub(_ver_sub, updated)

        if partials_dir is not None and partials_dir.is_dir():
            def _partial_sub(match: re.Match[str]) -> str:
                nonlocal changes
                rendered = _render_partial(partials_dir, match.group("name"), match.group("attrs"), facts)
                if rendered is None:
                    return match.group(0)
                body = f"\n{rendered.strip()}\n"
                if body != match.group("body"):
                    changes += 1
                return f"{match.group(1)}{body}{match.group(5)}"

            updated = _PARTIAL_BLOCK_RE.sub(_partial_sub, updated)

    return updated, changes


def _collect_targets(root: Path, doc_targets: Sequence[str] = DEFAULT_DOC_TARGETS) -> List[Path]:
    targets: List[Path] = []
    website_dir = root / "website"
    if website_dir.is_dir():
        targets.extend(sorted(p for p in website_dir.rglob("*.html") if p.is_file()))
    for rel in doc_targets:
        candidate = root / rel
        if candidate.is_file():
            targets.append(candidate)
    return targets


def run_sync_ssot(
    repo_root: Path,
    *,
    apply: bool = False,
    doc_targets: Sequence[str] = DEFAULT_DOC_TARGETS,
) -> Dict[str, Any]:
    """Check or apply deterministic SSOT synchronization across live HTML and docs."""
    root = Path(repo_root).resolve()
    facts = load_ssot_facts(root)
    partials_dir = root / "website" / "_partials"
    drifted: List[Dict[str, Any]] = []
    skipped_frozen: List[str] = []
    written: List[str] = []

    for path in _collect_targets(root, doc_targets=doc_targets):
        rel_posix = path.relative_to(root).as_posix()
        orig = path.read_text(encoding="utf-8")
        if is_frozen_path(rel_posix, orig):
            skipped_frozen.append(rel_posix)
            continue
        is_html = path.suffix.lower() == ".html"
        updated, changes = sync_text(orig, facts, is_html=is_html, partials_dir=partials_dir)
        if updated != orig:
            first_line = next(
                (i + 1 for i, (a, b) in enumerate(zip(orig.splitlines(), updated.splitlines())) if a != b),
                1,
            )
            drifted.append({"path": rel_posix, "changes": changes, "first_diff_line": first_line})
            if apply:
                path.write_text(updated, encoding="utf-8", newline="\n")
                written.append(rel_posix)

    status = "SYNCED" if (apply or not drifted) else "DRIFT"
    return {
        "status": status,
        "apply": apply,
        "facts_count": len(facts),
        "drifted": drifted,
        "written": written,
        "skipped_frozen": skipped_frozen,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Synchronize SSOT facts, HTML fallbacks, cache-busters, and partials.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Report drift and exit non-zero if out of sync (default)")
    mode.add_argument("--apply", action="store_true", help="Rewrite drifted managed files atomically")
    parser.add_argument("--root", default=str(REPO_ROOT), help="Repository root path")
    parser.add_argument("--json", action="store_true", help="Emit JSON report")
    args = parser.parse_args(argv)

    result = run_sync_ssot(Path(args.root), apply=bool(args.apply))
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        if result["status"] == "SYNCED":
            action = f"wrote {len(result['written'])} file(s)" if result["apply"] else "zero drift detected"
            print(f"SSOT Sync OK: {action} (skipped {len(result['skipped_frozen'])} frozen historical file(s)).")
        else:
            print(f"SSOT Drift Detected in {len(result['drifted'])} file(s):")
            for item in result["drifted"]:
                print(f"  - {item['path']}:{item['first_diff_line']} ({item['changes']} change(s))")
    return 0 if result["status"] == "SYNCED" else 1


if __name__ == "__main__":
    sys.exit(main())
