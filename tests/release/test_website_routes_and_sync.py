# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic verification suite for the 15-route Crimson Regent website and SSOT parity."""

from __future__ import annotations

import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import urlsplit

from harness.release import sync_check
from harness.release.sync_check_site import build_website_surfaces_payload

REPO_ROOT = Path(__file__).resolve().parents[2]
WEBSITE_DIR = REPO_ROOT / "website"
DATA_DIR = WEBSITE_DIR / "data"
PAGES_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "pages.yml"

PRIMARY_NAV_ROUTES: Tuple[str, ...] = (
    "index.html",
    "xray/index.html",
    "hud-re/index.html",
    "telemetry/index.html",
    "blog/index.html",
)

TOP_LEVEL_SECTION_ROUTES: Tuple[str, ...] = (
    *PRIMARY_NAV_ROUTES,
    "regent/index.html",
    "cognitive/index.html",
    "brand/index.html",
)

EXPECTED_ROUTES: Tuple[str, ...] = (
    *TOP_LEVEL_SECTION_ROUTES,
    "blog/xray-v2-2-field-note/index.html",
    "blog/agyis-v2-0-ga/index.html",
    "blog/self-rehab-v1-to-v2/index.html",
    "blog/nextjs-production-rescue/index.html",
    "blog/project-immortal-cleanroom-re/index.html",
    "blog/regent-v2-1-field-note/index.html",
    "blog/regent-990m-field-study/index.html",
    "blog/antigravity-quota-telemetry-benchmark/index.html",
    "blog/fleet-five-days-five-machines/index.html",
    "blog/guardrails-said-no-274-times/index.html",
    "blog/steering-1164-agent-hours/index.html",
    "blog/immortal-4-77b-fleet-qa/index.html",
)

EXTERNAL_SCHEMES: Tuple[str, ...] = (
    "http://",
    "https://",
    "mailto:",
    "tel:",
    "data:",
    "javascript:",
)

_HOME_PATH_RE = re.compile(r"(?:/home/|/Users/)[A-Za-z0-9._-]+")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_RAW_SECRET_PREFIX_RE = re.compile(
    r"(?:ghp_|github_pat_|AKIA|\bsk-|AIza|-----BEGIN)"
)
_HTML_SECRET_TOKEN_RE = re.compile(
    r"(?:ghp_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,}|AKIA[0-9A-Z]{12,}"
    r"|\bsk-[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{15,}"
    r"|-----BEGIN\s+[A-Z ]*PRIVATE KEY-----)"
)


_HTML_VOID_TAGS: Set[str] = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}


class _RouteDocumentParser(HTMLParser):
    """Collects head metadata, IDs, local references, primary nav links, and footer text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.charset_utf8: bool = False
        self.has_viewport: bool = False
        self.title_parts: List[str] = []
        self._in_title: bool = False
        self.body_attrs: Dict[str, str] = {}
        self.ids: Set[str] = set()
        self.local_refs: List[Tuple[str, str, str]] = []  # (tag, attr, raw_url)
        self.has_site_nav: bool = False
        self._nav_depth: int = 0
        self.site_nav_hrefs: List[str] = []
        self._footer_depth: int = 0
        self.footer_text_parts: List[str] = []
        self.footer_hrefs: List[str] = []
        self.input_attrs_by_id: Dict[str, Dict[str, Optional[str]]] = {}
        self._capture_tabpanel_id: Optional[str] = None
        self._tabpanel_depth: int = 0
        self.tabpanels_by_labelledby: Dict[str, List[str]] = {}
        self.color_scheme_meta_content: Optional[str] = None
        self._expect_fouc_script: bool = False
        self._in_fouc_script: bool = False
        self._fouc_script_parts: List[str] = []
        self.fouc_script_after_meta: str = ""
        self._nav_actions_div_depth: int = 0
        self.has_theme_toggle_in_nav_actions: bool = False
        self.img_attrs: List[Dict[str, Optional[str]]] = []
        self.videos: List[Dict[str, object]] = []
        self._current_video: Optional[Dict[str, object]] = None
        self._video_depth: int = 0

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr_map: Dict[str, Optional[str]] = {k.lower(): v for k, v in attrs}
        if self._expect_fouc_script:
            self._expect_fouc_script = False
            if tag == "script" and "src" not in attr_map:
                self._in_fouc_script = True

        elem_id = attr_map.get("id")
        if elem_id:
            self.ids.add(elem_id)

        if tag == "meta":
            charset = (attr_map.get("charset") or "").strip().lower()
            if charset == "utf-8":
                self.charset_utf8 = True
            meta_name = (attr_map.get("name") or "").strip().lower()
            meta_content = (attr_map.get("content") or "").strip()
            if meta_name == "viewport" and meta_content:
                self.has_viewport = True
            if meta_name == "color-scheme":
                self.color_scheme_meta_content = meta_content
                if meta_content == "light dark":
                    self._expect_fouc_script = True
        elif tag == "title":
            self._in_title = True
        elif tag == "body":
            self.body_attrs = {k: (v or "") for k, v in attr_map.items()}
        elif tag == "input" and elem_id:
            self.input_attrs_by_id[elem_id] = attr_map
        elif tag == "img":
            self.img_attrs.append(attr_map)

        if tag == "div":
            if self._nav_actions_div_depth > 0:
                self._nav_actions_div_depth += 1
            elif "nav-actions" in (attr_map.get("class") or "").split():
                self._nav_actions_div_depth = 1
        if self._nav_actions_div_depth > 0 and elem_id == "theme-toggle":
            self.has_theme_toggle_in_nav_actions = True

        if tag == "nav":
            if elem_id == "site-nav":
                self.has_site_nav = True
                self._nav_depth = 1
            elif self._nav_depth > 0:
                self._nav_depth += 1

        if tag == "footer":
            self._footer_depth += 1

        if tag == "video":
            if self._current_video is None:
                self._current_video = {"attrs": attr_map, "sources": []}
                self._video_depth = 1
                self.videos.append(self._current_video)
            else:
                self._video_depth += 1
        elif tag == "source" and self._current_video is not None:
            src_val = (attr_map.get("src") or "").strip()
            if src_val:
                sources = self._current_video["sources"]
                assert isinstance(sources, list)
                sources.append(src_val)

        if self._capture_tabpanel_id is not None:
            if tag not in _HTML_VOID_TAGS:
                self._tabpanel_depth += 1
        elif tag == "div" and attr_map.get("role") == "tabpanel":
            labelled = attr_map.get("aria-labelledby")
            if labelled:
                self._capture_tabpanel_id = labelled
                self._tabpanel_depth = 1
                self.tabpanels_by_labelledby.setdefault(labelled, [])

        if self._nav_depth > 0 and tag == "a":
            href = (attr_map.get("href") or "").strip()
            if href:
                self.site_nav_hrefs.append(href)

        if self._footer_depth > 0 and tag == "a":
            href = (attr_map.get("href") or "").strip()
            if href:
                self.footer_hrefs.append(href)

        for ref_attr in ("href", "src", "poster"):
            val = (attr_map.get(ref_attr) or "").strip()
            if val:
                self.local_refs.append((tag, ref_attr, val))

        srcset = (attr_map.get("srcset") or "").strip()
        if srcset:
            for candidate in srcset.split(","):
                url_part = candidate.strip().split()[0] if candidate.strip() else ""
                if url_part:
                    self.local_refs.append((tag, "srcset", url_part))

    def handle_startendtag(
        self, tag: str, attrs: List[Tuple[str, Optional[str]]]
    ) -> None:
        self.handle_starttag(tag, attrs)
        if (
            tag in ("nav", "footer", "video")
            or self._capture_tabpanel_id is not None
            or (tag == "div" and self._nav_actions_div_depth > 0)
            or (tag == "script" and self._in_fouc_script)
        ):
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag != "meta":
            self._expect_fouc_script = False
        if tag == "script" and self._in_fouc_script:
            self._in_fouc_script = False
            self.fouc_script_after_meta = "".join(self._fouc_script_parts).strip()
        if tag == "title":
            self._in_title = False
        if tag == "div" and self._nav_actions_div_depth > 0:
            self._nav_actions_div_depth -= 1
        if tag == "nav" and self._nav_depth > 0:
            self._nav_depth -= 1
        if tag == "footer" and self._footer_depth > 0:
            self._footer_depth -= 1
        if tag == "video" and self._video_depth > 0:
            self._video_depth -= 1
            if self._video_depth <= 0:
                self._current_video = None
        if self._capture_tabpanel_id is not None:
            self._tabpanel_depth -= 1
            if self._tabpanel_depth <= 0:
                self._capture_tabpanel_id = None
                self._tabpanel_depth = 0

    def handle_data(self, data: str) -> None:
        if self._in_fouc_script:
            self._fouc_script_parts.append(data)
        elif self._expect_fouc_script and data.strip():
            self._expect_fouc_script = False
        if self._in_title:
            self.title_parts.append(data)
        if self._footer_depth > 0:
            self.footer_text_parts.append(data)
        if self._capture_tabpanel_id is not None:
            self.tabpanels_by_labelledby[self._capture_tabpanel_id].append(data)

    @property
    def title(self) -> str:
        return "".join(self.title_parts).strip()

    @property
    def footer_text(self) -> str:
        return " ".join("".join(self.footer_text_parts).split())


def _parse_route(rel_route: str) -> _RouteDocumentParser:
    path = WEBSITE_DIR / rel_route
    parser = _RouteDocumentParser()
    parser.feed(path.read_text(encoding="utf-8"))
    parser.close()
    return parser


def _resolve_relative_target(source_html: Path, raw_url: str) -> Tuple[Path, str]:
    """Resolve a non-external relative href/src to an on-disk path and optional fragment."""
    parts = urlsplit(raw_url)
    rel_path = parts.path
    fragment = parts.fragment
    if not rel_path:
        return source_html.resolve(), fragment
    candidate = (source_html.parent / rel_path).resolve()
    if candidate.is_dir():
        candidate = (candidate / "index.html").resolve()
    return candidate, fragment


class TestWebsiteRoutesAndSync(unittest.TestCase):
    """Hermetic verification for all 5 static routes, JSON data bundles, CI, and SSOT sync."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.parsed_routes: Dict[str, _RouteDocumentParser] = {}
        cls.ids_by_resolved_html: Dict[Path, Set[str]] = {}
        cls.text_cache: Dict[Path, str] = {}
        for rel_route in EXPECTED_ROUTES:
            html_path = (WEBSITE_DIR / rel_route).resolve()
            if html_path.is_file():
                text = html_path.read_text(encoding="utf-8")
                cls.text_cache[html_path] = text
                parser = _RouteDocumentParser()
                parser.feed(text)
                parser.close()
                cls.parsed_routes[rel_route] = parser
                cls.ids_by_resolved_html[html_path] = parser.ids

    @classmethod
    def _read_cached(cls, path: Path) -> str:
        resolved = path.resolve()
        if resolved not in cls.text_cache:
            cls.text_cache[resolved] = resolved.read_text(encoding="utf-8")
        return cls.text_cache[resolved]

    def test_five_routes_exist_and_parse_with_required_head_metadata(self) -> None:
        for rel_route in EXPECTED_ROUTES:
            html_path = WEBSITE_DIR / rel_route
            self.assertTrue(html_path.is_file(), f"Missing route HTML: {rel_route}")
            parsed = self.parsed_routes[rel_route]
            self.assertTrue(parsed.charset_utf8, f"{rel_route} missing <meta charset='utf-8'>")
            self.assertTrue(parsed.title, f"{rel_route} missing non-empty <title>")
            self.assertTrue(parsed.has_viewport, f"{rel_route} missing <meta name='viewport'>")
            self.assertTrue(parsed.has_site_nav, f"{rel_route} missing <nav id='site-nav'>")
            data_root = parsed.body_attrs.get("data-data-root", "")
            self.assertTrue(data_root, f"{rel_route} missing body[data-data-root]")
            self.assertFalse(
                data_root.startswith("/"),
                f"{rel_route} uses root-absolute data-data-root={data_root!r}",
            )
            resolved_data = (html_path.parent / data_root).resolve()
            self.assertEqual(
                resolved_data,
                DATA_DIR.resolve(),
                f"{rel_route} data-data-root does not resolve to website/data/",
            )

    def test_primary_site_nav_links_to_all_five_routes_via_relative_paths(self) -> None:
        expected_targets = {(WEBSITE_DIR / r).resolve() for r in PRIMARY_NAV_ROUTES}
        expected_footer_targets = {(WEBSITE_DIR / r).resolve() for r in TOP_LEVEL_SECTION_ROUTES}
        for rel_route in EXPECTED_ROUTES:
            source_html = WEBSITE_DIR / rel_route
            parsed = self.parsed_routes[rel_route]
            resolved_nav_targets: Set[Path] = set()
            for href in parsed.site_nav_hrefs:
                if href.startswith(EXTERNAL_SCHEMES):
                    continue
                self.assertFalse(
                    href.startswith("/"),
                    f"{rel_route} <nav id='site-nav'> contains root-absolute href={href!r}",
                )
                target, _fragment = _resolve_relative_target(source_html, href)
                resolved_nav_targets.add(target)
            missing = expected_targets - resolved_nav_targets
            self.assertEqual(
                missing,
                set(),
                f"{rel_route} <nav id='site-nav'> missing route links: {sorted(str(p) for p in missing)}",
            )

            resolved_footer_targets: Set[Path] = set()
            for href in parsed.footer_hrefs:
                if href.startswith(EXTERNAL_SCHEMES):
                    continue
                target, _fragment = _resolve_relative_target(source_html, href)
                resolved_footer_targets.add(target)
            missing_footer = expected_footer_targets - resolved_footer_targets
            self.assertEqual(
                missing_footer,
                set(),
                f"{rel_route} <footer> missing top-level section links: {sorted(str(p) for p in missing_footer)}",
            )

    def test_all_local_links_assets_and_fragments_resolve_without_root_absolute_paths(self) -> None:
        website_root = WEBSITE_DIR.resolve()
        for rel_route in EXPECTED_ROUTES:
            source_html = WEBSITE_DIR / rel_route
            parsed = self.parsed_routes[rel_route]
            for tag, attr, raw_url in parsed.local_refs:
                if raw_url.startswith(EXTERNAL_SCHEMES):
                    continue
                self.assertFalse(
                    raw_url.startswith("/"),
                    f"{rel_route} <{tag} {attr}='{raw_url}'> uses forbidden root-absolute path",
                )
                target, fragment = _resolve_relative_target(source_html, raw_url)
                try:
                    target.relative_to(website_root)
                except ValueError as exc:
                    self.fail(
                        f"{rel_route} <{tag} {attr}='{raw_url}'> escapes website/ root: {exc}"
                    )
                self.assertTrue(
                    target.is_file(),
                    f"{rel_route} broken local reference <{tag} {attr}='{raw_url}'> -> {target}",
                )
                if fragment:
                    target_ids = self.ids_by_resolved_html.get(target)
                    self.assertIsNotNone(
                        target_ids,
                        f"{rel_route} fragment #{fragment} points to non-indexed file {target}",
                    )
                    self.assertIn(
                        fragment,
                        target_ids or set(),
                        f"{rel_route} broken fragment anchor <{tag} {attr}='{raw_url}'> (#{fragment} missing in {target.relative_to(website_root)})",
                    )

    def test_required_site_assets_scripts_and_brand_files_exist(self) -> None:
        required_files = (
            "styles.css",
            "app.js",
            "telemetry/telemetry.js",
            "cognitive/cognitive.js",
            "hud-re/hud-re.js",
            "regent/regent.js",
            "xray/xray.css",
            "xray/xray.js",
            "blog/blog.js",
            "assets/studio/hero-desk-dark.webp",
            "assets/studio/hero-desk-dark.jpg",
            "assets/studio/hero-desk-light.webp",
            "assets/studio/hero-desk-light.jpg",
            "assets/studio/fleet-workstation-dark.webp",
            "assets/studio/fleet-workstation-dark.jpg",
            "assets/studio/fleet-workstation-light.webp",
            "assets/studio/fleet-workstation-light.jpg",
            "assets/studio/pilot-desk-dark.webp",
            "assets/studio/pilot-desk-dark.jpg",
            "assets/studio/pilot-desk-light.webp",
            "assets/studio/pilot-desk-light.jpg",
            "assets/studio/regent-forge-dark.webp",
            "assets/studio/regent-forge-dark.jpg",
            "assets/studio/regent-forge-light.webp",
            "assets/studio/regent-forge-light.jpg",
            "assets/studio/regent-endurance-dark.webp",
            "assets/studio/regent-endurance-dark.jpg",
            "assets/studio/regent-endurance-light.webp",
            "assets/studio/regent-endurance-light.jpg",
            "assets/studio/rehab-before.webp",
            "assets/studio/rehab-after.webp",
            "assets/studio/rescue-before.webp",
            "assets/studio/rescue-after.webp",
            "assets/studio/cover-guardrails-274.webp",
            "assets/studio/cover-human-steering.webp",
            "assets/ui/fleet-board-overview-dark.webp",
            "assets/ui/fleet-board-overview-light.webp",
            "assets/ui/fleet-board-board-dark.webp",
            "assets/ui/fleet-board-board-light.webp",
            "assets/ui/fleet-board-members-dark.webp",
            "assets/ui/fleet-board-members-light.webp",
            "assets/ui/fleet-board-topology-dark.webp",
            "assets/ui/fleet-board-topology-light.webp",
            "assets/ui/hud-real-overview.webp",
            "assets/ui/hud-real-bars.webp",
            "assets/media/hero-studio-loop.mp4",
            "assets/media/hero-studio-loop.webm",
            "assets/media/fleet-overhead-loop.mp4",
            "assets/media/fleet-overhead-loop.webm",
            "assets/media/fleet-board-demo-dark.mp4",
            "assets/media/fleet-board-demo-dark.webm",
            "assets/media/fleet-board-demo-light.mp4",
            "assets/media/fleet-board-demo-light.webm",
            "assets/art/og-backdrop-1-0.png",
            "data/manifest.json",
            "data/overview.json",
            "data/surfaces.json",
            "data/eras.json",
            "data/models.json",
            "data/fleet_and_team.json",
            "data/deep_metrics.json",
            "data/regent.json",
            "data/xray.json",
        )
        for rel_asset in required_files:
            asset_path = WEBSITE_DIR / rel_asset
            self.assertTrue(asset_path.is_file(), f"Missing required website asset: {rel_asset}")
            self.assertGreater(
                asset_path.stat().st_size,
                0,
                f"Website asset is empty: {rel_asset}",
            )

        svg_assets = sorted((WEBSITE_DIR / "brand" / "svg").glob("*.svg"))
        raster_assets = sorted((WEBSITE_DIR / "brand" / "raster").glob("*"))
        self.assertGreater(len(svg_assets), 0, "website/brand/svg/ must contain SVG assets")
        self.assertGreater(len(raster_assets), 0, "website/brand/raster/ must contain raster assets")

        with self.subTest("no_orphaned_art_files"):
            art_dir = WEBSITE_DIR / "assets" / "art"
            # Consumed by harness/release/release_bump.py for OG card recomposition.
            allowlisted_art = {"og-backdrop-1-0.png"}
            site_sources = (
                *sorted(WEBSITE_DIR.rglob("*.html")),
                *sorted(WEBSITE_DIR.rglob("*.js")),
                *sorted(WEBSITE_DIR.rglob("*.css")),
            )
            corpus = "\n".join(self._read_cached(src) for src in site_sources)
            orphans = [
                p.name
                for p in sorted(art_dir.iterdir())
                if p.is_file()
                and p.name not in allowlisted_art
                and not re.search(
                    rf"(?<![A-Za-z0-9._-]){re.escape(p.name)}(?![A-Za-z0-9._-])",
                    corpus,
                )
            ]
            self.assertEqual(
                orphans,
                [],
                f"Orphaned unreferenced files in website/assets/art/: {orphans}",
            )
            art_refs = re.findall(r"assets/art/[A-Za-z0-9._-]+", corpus)
            prism_refs = [ref for ref in art_refs if ref != "assets/art/og-backdrop-1-0.png"]
            self.assertEqual(
                prism_refs,
                [],
                f"Forbidden legacy assets/art/ prism refs found in website/: {prism_refs}",
            )

        with self.subTest("video_media_integrity"):
            total_videos = 0
            for rel_route in EXPECTED_ROUTES:
                source_html = WEBSITE_DIR / rel_route
                for vid in self.parsed_routes[rel_route].videos:
                    total_videos += 1
                    attrs = vid["attrs"]
                    assert isinstance(attrs, dict)
                    for dim in ("width", "height"):
                        raw_dim = (attrs.get(dim) or "").strip()
                        self.assertTrue(
                            raw_dim.isdigit() and int(raw_dim) > 0,
                            f"{rel_route} <video> missing positive integer {dim}={raw_dim!r}",
                        )
                    poster = (attrs.get("poster") or "").strip()
                    self.assertTrue(poster, f"{rel_route} <video> missing poster attribute")
                    poster_path, _ = _resolve_relative_target(source_html, poster)
                    self.assertTrue(
                        poster_path.is_file(),
                        f"{rel_route} <video poster='{poster}'> does not exist: {poster_path}",
                    )
                    sources = vid["sources"]
                    assert isinstance(sources, list)
                    self.assertGreater(len(sources), 0, f"{rel_route} <video> has no <source> children")
                    for src_url in sources:
                        src_path, _ = _resolve_relative_target(source_html, src_url)
                        self.assertTrue(
                            src_path.is_file(),
                            f"{rel_route} <video> <source src='{src_url}'> does not exist: {src_path}",
                        )
            self.assertGreater(total_videos, 0, "Expected at least one <video> across EXPECTED_ROUTES")

    def test_json_bundles_schema_and_manifest_integrity(self) -> None:
        manifest = json.loads((DATA_DIR / "manifest.json").read_text(encoding="utf-8"))
        self.assertIn("schema_version", manifest)
        self.assertIn("bundles", manifest)
        privacy = manifest["privacy_audit"]
        self.assertIs(privacy["raw_prompts_included"], False)
        self.assertIs(privacy["emails_redacted"], True)
        self.assertIs(privacy["secrets_stripped"], True)
        self.assertIs(privacy["home_paths_anonymized"], True)
        self.assertIs(privacy["leak_checks_passed"], True)

        expected_bundle_names = {
            "overview.json",
            "surfaces.json",
            "eras.json",
            "models.json",
            "fleet_and_team.json",
            "deep_metrics.json",
            "regent.json",
            "xray.json",
        }
        self.assertEqual(set(manifest["bundles"].keys()), expected_bundle_names)
        for bundle_name, meta in manifest["bundles"].items():
            # Exporter hashes exact raw UTF-8 JSON bytes (LF-normalized for Windows CRLF checkouts)
            canonical_bytes = (DATA_DIR / bundle_name).read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual(
                len(canonical_bytes),
                meta["bytes"],
                f"Byte size mismatch for {bundle_name}",
            )
            self.assertEqual(
                hashlib.sha256(canonical_bytes).hexdigest(),
                meta["sha256"],
                f"SHA-256 mismatch for {bundle_name}",
            )

        overview = json.loads((DATA_DIR / "overview.json").read_text(encoding="utf-8"))
        self.assertIsInstance(overview["totals"]["total_sessions"], int)
        self.assertGreater(overview["totals"]["total_sessions"], 0)
        self.assertIn("compaction_highlights", overview)
        inv = overview["workspace_inventory"]
        for key in ("skills", "agents", "hooks", "aff"):
            self.assertIn(key, inv)
        live_skills_count = sum(
            1 for p in (REPO_ROOT / "harness" / "skills").glob("*/SKILL.md") if p.is_file()
        )
        self.assertEqual(inv["skills"]["count"], live_skills_count)
        self.assertGreater(inv["aff"]["scanned_files"], 0)
        self.assertGreaterEqual(inv["aff"]["scanned_assets"], 0)
        sidecar_manifests = sorted((REPO_ROOT / "sidecars").glob("*/sidecar.json"))
        self.assertGreaterEqual(len(sidecar_manifests), 1)

        eras = json.loads((DATA_DIR / "eras.json").read_text(encoding="utf-8"))
        self.assertIsInstance(eras["eras"], list)
        self.assertEqual(len(eras["eras"]), 16)
        self.assertIn("model_controlled_comparison", eras)
        self.assertIn("summary", eras)

        models = json.loads((DATA_DIR / "models.json").read_text(encoding="utf-8"))
        rt = models["reasoning_tiers"]
        for key in ("tiers", "canonical_models", "isolated_unattributed", "summary"):
            self.assertIn(key, rt)
        self.assertIn("canonical_models", models)
        self.assertIn("model_profiles", models)

        fleet = json.loads((DATA_DIR / "fleet_and_team.json").read_text(encoding="utf-8"))
        for dev in ("kuasha420", "local", "contributor-b7b2be88"):
            self.assertIn(dev, fleet["developers"])
        for surf in ("ide", "cli"):
            self.assertIn(surf, fleet["client_surfaces"])
        self.assertIn("source_kinds", fleet)

        deep = json.loads((DATA_DIR / "deep_metrics.json").read_text(encoding="utf-8"))
        for key in (
            "volume_summary",
            "compactor_simulations",
            "tool_distributions",
            "exit_code_1_breakdown",
            "context_dynamics",
            "titan_sessions",
        ):
            self.assertIn(key, deep)
        self.assertIn("macro_summary", deep["titan_sessions"])
        self.assertIn("sessions", deep["titan_sessions"])

        regent = json.loads((DATA_DIR / "regent.json").read_text(encoding="utf-8"))
        llm_roles = regent["cockpit_and_governance"]["local_llm_roles"]
        self.assertIsInstance(llm_roles, list)
        self.assertGreater(len(llm_roles), 0)
        for role_item in llm_roles:
            self.assertIsInstance(role_item.get("cli"), str)
            self.assertTrue(role_item["cli"].strip(), f"Empty cli field in local_llm_roles: {role_item}")

        regent = json.loads((DATA_DIR / "regent.json").read_text(encoding="utf-8"))
        for key in (
            "mcp_pruning",
            "re_tiers",
            "overlay_and_hydration",
            "cockpit_and_governance",
        ):
            self.assertIn(key, regent)

    def test_zero_secret_email_or_home_path_leaks_across_data_and_html(self) -> None:
        surfaces = json.loads((DATA_DIR / "surfaces.json").read_text(encoding="utf-8"))
        for section in ("tool_taxonomy", "canonical_routes", "presets", "roles", "skills", "codex_invariant_ids"):
            self.assertIn(section, surfaces)
        self.assertEqual(len(surfaces["canonical_routes"]), 12)
        self.assertEqual(len(surfaces["roles"]), 9)
        live_skills_count = sum(
            1 for p in (REPO_ROOT / "harness" / "skills").glob("*/SKILL.md") if p.is_file()
        )
        self.assertEqual(len(surfaces["skills"]), live_skills_count)

        json_files = sorted(DATA_DIR.glob("*.json"))
        self.assertEqual(len(json_files), 9)
        for jpath in json_files:
            content = jpath.read_text(encoding="utf-8")
            self.assertIsNone(
                _HOME_PATH_RE.search(content),
                f"Leaked /home/ path in {jpath.name}",
            )
            self.assertIsNone(
                _EMAIL_RE.search(content),
                f"Leaked email pattern in {jpath.name}",
            )
            self.assertIsNone(
                _RAW_SECRET_PREFIX_RE.search(content),
                f"Leaked secret prefix in {jpath.name}",
            )

        html_files = sorted(WEBSITE_DIR.rglob("*.html"))
        route_html_files = [p for p in html_files if "_partials" not in p.parts]
        self.assertEqual(len(route_html_files), len(EXPECTED_ROUTES))
        js_files = sorted(WEBSITE_DIR.rglob("*.js"))
        self.assertEqual(len(js_files), 7)
        for asset_path in (*html_files, *js_files):
            content = self._read_cached(asset_path)
            rel = asset_path.relative_to(WEBSITE_DIR)
            self.assertIsNone(
                _HOME_PATH_RE.search(content),
                f"Leaked local home path in website/{rel}",
            )
            self.assertIsNone(
                _EMAIL_RE.search(content),
                f"Leaked email pattern in website/{rel}",
            )
            self.assertIsNone(
                _HTML_SECRET_TOKEN_RE.search(content),
                f"Leaked secret token in website/{rel}",
            )

    def test_landing_page_wave13_and_wave14_ground_truth(self) -> None:
        index_text = self._read_cached(WEBSITE_DIR / "index.html")
        self.assertIn("[... AGYIS Compactor:", index_text)
        self.assertIn('"decision": "continue"', index_text)
        self.assertNotIn("[... PSL Compactor:", index_text)
        self.assertIsNone(
            re.search(r"\b16\s+vs\.?\s+4\b", index_text, re.I),
            "website/index.html contains stale '16 vs 4' canonical tool claim",
        )
        self.assertIsNone(
            re.search(r"\bepochs?\b", index_text, re.I),
            "website/index.html contains stray 'epoch' terminology instead of 'checkpoint'",
        )

        parsed_index = self.parsed_routes["index.html"]
        anti_loop_panel = "".join(parsed_index.tabpanels_by_labelledby.get("wb-tab-loop", []))
        self.assertTrue(anti_loop_panel, "Missing Anti-Loop workbench tabpanel (wb-tab-loop)")
        self.assertIn('"decision": "deny"', anti_loop_panel)
        self.assertNotIn(
            '"hook":',
            anti_loop_panel,
            "Anti-Loop workbench snippet must not include forbidden 'hook' wire key",
        )

    def test_telemetry_observatory_provenance_and_legacy_filter_contract(self) -> None:
        telemetry_html = (WEBSITE_DIR / "telemetry" / "index.html").read_text(encoding="utf-8")
        telemetry_js = (WEBSITE_DIR / "telemetry" / "telemetry.js").read_text(encoding="utf-8")

        self.assertIn("@kuasha420", telemetry_html)
        self.assertIn("Purrfect Software Limited (PSL)", telemetry_html)
        self.assertIn("voluntary", telemetry_html.lower())
        self.assertIn("server/", telemetry_html)
        self.assertIn("POST /api/v1/auth/verify", telemetry_html)

        parsed_telemetry = self.parsed_routes["telemetry/index.html"]
        legacy_input = parsed_telemetry.input_attrs_by_id.get("include-legacy-toggle")
        self.assertIsNotNone(legacy_input, "Missing #include-legacy-toggle checkbox in telemetry/index.html")
        self.assertNotIn(
            "checked",
            legacy_input or {},
            "#include-legacy-toggle must default to unchecked (OFF) in HTML",
        )
        self.assertIn("legacyToggle.checked = false", telemetry_js)
        self.assertIn("unattributed_legacy", telemetry_js)

    def test_all_five_route_footers_contain_stewardship_and_trademark_notice(self) -> None:
        for rel_route in EXPECTED_ROUTES:
            footer = self.parsed_routes[rel_route].footer_text
            self.assertIn(
                "Copyright (c) 2026 Arafat Zahan (@kuasha420)",
                footer,
                f"{rel_route} footer missing founder copyright",
            )
            self.assertIn(
                "Purrfect Software Limited (PSL)",
                footer,
                f"{rel_route} footer missing PSL stewardship notice",
            )
            self.assertIn(
                "ICARO-42/b",
                footer,
                f"{rel_route} footer missing ICARO-42/b governance reference",
            )
            self.assertIn(
                "Google Antigravity",
                footer,
                f"{rel_route} footer missing Google Antigravity trademark notice",
            )
            self.assertIn(
                "trademark of Google LLC",
                footer,
                f"{rel_route} footer missing Google LLC trademark disclaimer",
            )

    def test_pages_ci_workflow_declares_race_free_build_and_deploy_jobs(self) -> None:
        self.assertTrue(PAGES_WORKFLOW.is_file(), "Missing .github/workflows/pages.yml")
        wf = PAGES_WORKFLOW.read_text(encoding="utf-8")
        build_idx = wf.find("\n  build:")
        deploy_idx = wf.find("\n  deploy:")
        self.assertGreater(build_idx, 0, "pages.yml missing 'build' job")
        self.assertGreater(deploy_idx, build_idx, "pages.yml missing 'deploy' job after 'build'")

        build_block = wf[build_idx:deploy_idx]
        deploy_block = wf[deploy_idx:]
        self.assertRegex(build_block, r"actions/upload-pages-artifact@v\d+")
        self.assertIn("cp -a website/. _site/", build_block)
        self.assertNotIn("_v2_checkout", build_block)
        self.assertNotIn("ref: develop", build_block)
        self.assertIn("_site/v2/index.html", build_block)
        self.assertIn('<meta http-equiv="refresh" content="0; url=../">', build_block)
        self.assertIn('<link rel="canonical" href="../">', build_block)
        self.assertIn("window.location.replace('../')", build_block)
        self.assertIn('<a href="../">', build_block)
        self.assertIn("needs: build", deploy_block)
        self.assertRegex(deploy_block, r"actions/deploy-pages@v\d+")

    def test_light_dark_theme_and_polarity_adaptive_chart_contract(self) -> None:
        for rel_route in EXPECTED_ROUTES:
            parsed = self.parsed_routes[rel_route]
            self.assertEqual(
                parsed.color_scheme_meta_content,
                "light dark",
                f"{rel_route} missing <meta name='color-scheme' content='light dark'>",
            )
            self.assertIn(
                'localStorage.getItem("color-scheme")',
                parsed.fouc_script_after_meta,
                f"{rel_route} missing immediate inline FOUC-prevention script after color-scheme meta",
            )
            self.assertTrue(
                parsed.has_theme_toggle_in_nav_actions,
                f"{rel_route} missing #theme-toggle inside .nav-actions",
            )

        styles_text = (WEBSITE_DIR / "styles.css").read_text(encoding="utf-8")
        for required_css in (
            "color-scheme: light dark;",
            ':has(> head > meta[name="color-scheme"][content="dark"])',
            "@supports (color: light-dark(white, black))",
            "--chart-grid: light-dark(",
            "--chart-ink: light-dark(",
        ):
            self.assertIn(required_css, styles_text, f"website/styles.css missing {required_css!r}")

        telemetry_js = (WEBSITE_DIR / "telemetry" / "telemetry.js").read_text(encoding="utf-8")
        for chart_var in (
            "var(--chart-grid)",
            "var(--chart-axis)",
            "var(--chart-ink)",
            "var(--chart-line)",
            "var(--chart-bar)",
            "var(--chart-bar-strong)",
            "var(--chart-dot-fill)",
        ):
            self.assertIn(chart_var, telemetry_js, f"telemetry.js missing polarity-adaptive token {chart_var}")
        telemetry_js_lower = telemetry_js.lower()
        for legacy_hex in ("#9aa8be", "#1e2c47"):
            self.assertNotIn(
                legacy_hex,
                telemetry_js_lower,
                f"telemetry.js still contains dark-only hardcoded color {legacy_hex}",
            )

        for rel_route, image_name in (
            ("index.html", "hero-desk-dark.jpg"),
            ("regent/index.html", "regent-forge-dark.jpg"),
            ("xray/index.html", "fleet-workstation-dark.jpg"),
            ("telemetry/index.html", "rehab-after.jpg"),
            ("cognitive/index.html", "pilot-desk-dark.jpg"),
            ("hud-re/index.html", "hud-real-overview.jpg"),
        ):
            img_matches = [
                attrs
                for attrs in self.parsed_routes[rel_route].img_attrs
                if (attrs.get("src") or "").endswith(image_name)
            ]
            self.assertGreater(
                len(img_matches),
                0,
                f"{rel_route} missing primary v2.0 visual {image_name}",
            )
            for attrs in img_matches:
                self.assertEqual(
                    (attrs.get("fetchpriority") or "").strip().lower(),
                    "high",
                    f"{rel_route} primary visual {image_name} must declare fetchpriority='high'",
                )
                self.assertNotEqual(
                    (attrs.get("loading") or "").strip().lower(),
                    "lazy",
                    f"{rel_route} primary visual {image_name} must not carry loading='lazy'",
                )

    def test_website_index_and_workspace_sync_check_parity(self) -> None:
        # Mechanism-only test on a synthetic workspace (live REPO_ROOT parity runs via
        # `agyis audit sync-check --include-site` / `pipeline/sync_ssot.py --check`).
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "harness").mkdir(parents=True)
            (root / "tests").mkdir(parents=True)
            data_dir = root / "website" / "data"
            data_dir.mkdir(parents=True)

            (root / "pyproject.toml").write_text(
                '[project]\nname = "agyis-harness"\nversion = "2.3.0"\n',
                encoding="utf-8",
            )
            (root / "plugin.json").write_text(
                json.dumps({"name": "agyis-harness", "version": "2.3.0"}),
                encoding="utf-8",
            )
            (root / "harness" / "__init__.py").write_text(
                '__version__ = "2.3.0"\n',
                encoding="utf-8",
            )
            (root / "package.json").write_text(
                json.dumps({"name": "agyis-harness", "version": "2.3.0"}),
                encoding="utf-8",
            )
            (root / "tests" / "test_sample_parity.py").write_text(
                "import unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_one(self): pass\n"
                "    def test_two(self): pass\n",
                encoding="utf-8",
            )
            (root / "README.md").write_text(
                "# Demo\nVersion 2.3.0\n",
                encoding="utf-8",
            )
            (root / "website" / "index.html").write_text(
                '<!DOCTYPE html><html><head>'
                '<title>Agyis Harness 2.3.0</title>'
                '<link rel="stylesheet" href="./styles.css?v=2.3.0">'
                '</head><body><span data-metric="live_tests">2</span></body></html>\n',
                encoding="utf-8",
            )

            surfaces_payload = build_website_surfaces_payload(
                root,
                live_tests=2,
                live_modules=1,
                include_extended=True,
            )
            surfaces_bytes = (json.dumps(surfaces_payload, indent=2) + "\n").encode("utf-8")
            (data_dir / "surfaces.json").write_bytes(surfaces_bytes)
            (data_dir / "manifest.json").write_text(
                json.dumps({
                    "bundles": {
                        "surfaces.json": {
                            "bytes": len(surfaces_bytes),
                            "sha256": hashlib.sha256(surfaces_bytes).hexdigest(),
                        }
                    }
                }),
                encoding="utf-8",
            )

            report_ok = sync_check.run_sync_check(root, include_site=True)
            self.assertEqual(
                report_ok["mismatches"],
                [],
                f"Expected synthetic SSOT parity pass, got: {report_ok['mismatches']}",
            )
            self.assertEqual(report_ok["status"], "PASS")
            self.assertEqual(report_ok["tests"], {"live_tests": 2, "live_modules": 1})

            # Negative drift detection: version, doc test count, surfaces.json, and asset ?v=
            (root / "plugin.json").write_text(
                json.dumps({"name": "agyis-harness", "version": "1.9.9"}),
                encoding="utf-8",
            )
            (root / "README.md").write_text(
                "# Demo\nAll **9,999** unit, integration tests passing.\n",
                encoding="utf-8",
            )
            (root / "website" / "index.html").write_text(
                '<!DOCTYPE html><html><head>'
                '<title>Agyis Harness 2.3.0</title>'
                '<link rel="stylesheet" href="./styles.css?v=1.0.0">'
                '</head><body><span data-metric="live_tests">2</span></body></html>\n',
                encoding="utf-8",
            )
            tampered_surfaces = dict(surfaces_payload)
            tampered_surfaces["tests"] = {"live_tests": 9999, "live_modules": 1}
            tampered_bytes = (json.dumps(tampered_surfaces, indent=2) + "\n").encode("utf-8")
            (data_dir / "surfaces.json").write_bytes(tampered_bytes)
            (data_dir / "manifest.json").write_text(
                json.dumps({
                    "bundles": {
                        "surfaces.json": {
                            "bytes": len(tampered_bytes),
                            "sha256": hashlib.sha256(tampered_bytes).hexdigest(),
                        }
                    }
                }),
                encoding="utf-8",
            )

            report_drift = sync_check.run_sync_check(root, include_site=True)
            self.assertEqual(report_drift["status"], "FAIL")
            joined = "\n".join(report_drift["mismatches"])
            self.assertIn("plugin.json=1.9.9", joined)
            self.assertIn("README.md:2 claims 9,999 tests (live discovered: 2)", joined)
            self.assertIn("website/index.html:1 asset query '?v=1.0.0'", joined)
            self.assertIn("surfaces.json section 'tests'", joined)

    def test_hero_architecture_notice_and_cta_links(self) -> None:
        index_text = self._read_cached(WEBSITE_DIR / "index.html")
        hud_re_text = self._read_cached(WEBSITE_DIR / "hud-re" / "index.html")
        hud_re_js = self._read_cached(WEBSITE_DIR / "hud-re" / "hud-re.js")

        for required_home in (
            "Cockpit Director",
            "./cognitive/",
            "35 hours",
            "agyis-harness",
            "opencode-connector",
            "opencode-zero",
            "knot-mesh",
        ):
            self.assertIn(
                required_home,
                index_text,
                f"website/index.html missing v2.0 GA marker {required_home!r}",
            )

        self.assertIn(
            "interactive_cockpit_mcp",
            hud_re_text,
            "website/hud-re/index.html must document interactive_cockpit_mcp opt-in flag",
        )
        self.assertRegex(
            hud_re_js,
            r'name:\s*"scan"',
            "website/hud-re/hud-re.js must include the 'scan' agyis re subcommand",
        )

        html_files = tuple(WEBSITE_DIR / rel for rel in EXPECTED_ROUTES)
        js_files = (
            WEBSITE_DIR / "app.js",
            WEBSITE_DIR / "regent" / "regent.js",
            WEBSITE_DIR / "xray" / "xray.js",
            WEBSITE_DIR / "telemetry" / "telemetry.js",
            WEBSITE_DIR / "cognitive" / "cognitive.js",
            WEBSITE_DIR / "hud-re" / "hud-re.js",
            WEBSITE_DIR / "blog" / "blog.js",
        )
        for hpath in html_files:
            content = self._read_cached(hpath)
            self.assertTrue(
                content.startswith("<!DOCTYPE html>"),
                f"{hpath.relative_to(REPO_ROOT)} must begin cleanly with <!DOCTYPE html> on line 1",
            )
            self.assertIsNone(
                re.search(r"<style\b", content, re.I),
                f"Inline <style> tag forbidden in {hpath.relative_to(REPO_ROOT)}",
            )

        forbidden_editorial = (
            ".v2-preview-banner",
            "Pre-Release Preview",
            "neon-generated",
            "Wtc",
            "xtc",
            "ytc",
            "ztc",
            "\u2014",
            "&mdash;",
            " \u2013 ",
            " &ndash; ",
        )
        stale_markers = ("1x Quota", "1x Standard", "2.6\u20134x", "2.6-4x")
        for fpath in html_files + js_files:
            content = self._read_cached(fpath)
            rel = fpath.relative_to(REPO_ROOT)
            for token in forbidden_editorial:
                self.assertNotIn(
                    token,
                    content,
                    f"Forbidden v2.0 GA editorial/jargon token {token!r} found in {rel}",
                )
            lower_content = content.lower()
            for marker in stale_markers:
                self.assertNotIn(
                    marker.lower(),
                    lower_content,
                    f"Stale custom-agent quota marker {marker!r} found in {rel}",
                )

        # Structural privacy/IP fence checks across all 10 HTML + 5 JS files (zero confidential literals)
        allowed_external_prefixes = (
            "https://antigravity.google",
            "https://deepmind.google",
            "https://github.com/purrfectsoft",
            "https://github.com/kuasha420",
            "https://github.com/agyis-labs",
            "https://github.com/project-immortal",
            "https://kuasha420.github.io/agyis-harness",
            "https://fonts.googleapis.com",
            "https://fonts.gstatic.com",
            "http://www.w3.org/2000/svg",
            "https://www.w3.org/2000/svg",
        )
        binary_artifact_re = re.compile(r"\b[A-Za-z0-9_.-]+\.(?:exe|dll|so|dylib|pdb)\b", re.I)
        ipv4_re = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")
        long_hex_addr_re = re.compile(r"\b0x[0-9a-f]{7,}\b", re.I)
        allowed_hex_placeholders = {"0x140042a10"}

        for fpath in html_files + js_files:
            content = self._read_cached(fpath)
            rel = fpath.relative_to(REPO_ROOT)

            for match in re.finditer(r'https?://[^\s"\'<>`]+', content):
                url = match.group(0)
                self.assertTrue(
                    url.startswith(allowed_external_prefixes),
                    f"Unauthorized external URL {url!r} found in {rel}",
                )

            bin_match = binary_artifact_re.search(content)
            self.assertIsNone(
                bin_match,
                f"Binary artifact filename {bin_match.group(0)!r} found in {rel}" if bin_match else "",
            )

            ip_match = ipv4_re.search(content)
            self.assertIsNone(
                ip_match,
                f"Raw IPv4 address {ip_match.group(0)!r} found in {rel}" if ip_match else "",
            )

            for hex_match in long_hex_addr_re.finditer(content):
                addr = hex_match.group(0).lower()
                self.assertIn(
                    addr,
                    allowed_hex_placeholders,
                    f"Unauthorized hex memory address {addr!r} found in {rel}",
                )

        with self.subTest("regent_990m_field_study_and_immortal_relic"):
            study_route = "blog/regent-990m-field-study/index.html"
            study_text = self._read_cached(WEBSITE_DIR / study_route)
            for marker in (
                "990.4M Tokens in 24 Hours: Agyis Regent in Action",
                "1.341B",
                "990,427,815",
                "1,001,392,065",
                "regent-endurance-dark.webp",
                "regent-endurance-light.webp",
                "burn-curve-svg",
                "Hi-Rez Studios / Evil Mojo Games",
            ):
                self.assertIn(marker, study_text, f"{study_route} missing expected marker {marker!r}")

            blog_index = self._read_cached(WEBSITE_DIR / "blog" / "index.html")
            self.assertIn("./xray-v2-2-field-note/", blog_index)
            self.assertIn("./regent-990m-field-study/", blog_index)
            self.assertIn("./antigravity-quota-telemetry-benchmark/", blog_index)
            self.assertIn("./immortal-4-77b-fleet-qa/", blog_index)
            self.assertRegex(blog_index, r"Showing all \d+ field notes")

            quota_route = "blog/antigravity-quota-telemetry-benchmark/index.html"
            quota_text = self._read_cached(WEBSITE_DIR / quota_route)
            for qmarker in (
                "Antigravity Quota &amp; Caching Decoded: Full 5-Tier Empirical Baseline",
                "$600 / $2,400",
                "$25 / $50",
                "95.56%",
                "Unbenchmarked",
                "Inferred",
                "Measured",
                "AGYIS_QUOTA_TIER=ultra_20x",
            ):
                self.assertIn(qmarker, quota_text, f"{quota_route} missing expected marker {qmarker!r}")

            brand_html = self._read_cached(WEBSITE_DIR / "brand" / "index.html")
            self.assertIn("Endurance chronometer", brand_html)
            self.assertIn("regent-endurance-light.jpg", brand_html)

            pages_wf = PAGES_WORKFLOW.read_text(encoding="utf-8")
            self.assertIn("test -f website/xray/index.html", pages_wf)
            self.assertIn("test -f website/blog/regent-990m-field-study/index.html", pages_wf)
            self.assertIn("test -f website/blog/antigravity-quota-telemetry-benchmark/index.html", pages_wf)

            relic_routes = (
                "regent/index.html",
                "blog/regent-990m-field-study/index.html",
                "blog/regent-v2-1-field-note/index.html",
                "blog/project-immortal-cleanroom-re/index.html",
            )
            for rel_route in relic_routes:
                parsed = self.parsed_routes[rel_route]
                self.assertEqual(
                    parsed.body_attrs.get("data-immortal-relic"),
                    "on",
                    f"{rel_route} missing body[data-immortal-relic='on']",
                )
                html_text = self._read_cached(WEBSITE_DIR / rel_route)
                self.assertIn("immortal-relic-pill", html_text, f"{rel_route} missing .immortal-relic-pill")
                self.assertIn("Standby Relic", html_text, f"{rel_route} missing Standby Relic label")
                self.assertIn("immortal-relic-note", html_text, f"{rel_route} missing .immortal-relic-note")
                self.assertNotIn(
                    "https://github.com/project-immortal/immortal",
                    html_text,
                    f"{rel_route} still links to private project-immortal/immortal repo",
                )

            app_js = self._read_cached(WEBSITE_DIR / "app.js")
            self.assertIn("agyis-immortal-relic", app_js)
            styles_css = self._read_cached(WEBSITE_DIR / "styles.css")
            self.assertIn('body[data-immortal-relic="on"]', styles_css)

        with self.subTest("app_js_era_and_xray_parallax_runtime"):
            node_bin = shutil.which("node")
            self.assertIsNotNone(node_bin, "Node.js is required for website JS runtime verification")
            assert node_bin is not None
            app_js_src = self._read_cached(WEBSITE_DIR / "app.js")
            xray_js_src = self._read_cached(WEBSITE_DIR / "xray" / "xray.js")
            driver = (
                "const vm = require('vm');\n"
                f"const APP_JS = {json.dumps(app_js_src)};\n"
                f"const XRAY_JS = {json.dumps(xray_js_src)};\n"
                r"""
function mkClassList(initial = []) {
  const s = new Set(initial);
  return {
    add(c){ if (c) s.add(c); },
    remove(c){ s.delete(c); },
    toggle(c, f){ if (f === undefined) { s.has(c) ? s.delete(c) : s.add(c); } else if (f) s.add(c); else s.delete(c); },
    contains(c){ return s.has(c); },
  };
}
function mkStorage(init = {}) {
  const data = new Map(Object.entries(init));
  const calls = { get: [], set: [], remove: [] };
  return {
    calls,
    getItem(k){ calls.get.push(k); return data.has(k) ? data.get(k) : null; },
    setItem(k, v){ calls.set.push([k, String(v)]); data.set(k, String(v)); },
    removeItem(k){ calls.remove.push(k); data.delete(k); },
    dump(){ return Object.fromEntries(data.entries()); },
  };
}
function makeAppCtx({ stored = {}, route = "home", bodyNull = false, bodyClasses = [], docTheme = "", eraBtns = [] } = {}) {
  const storage = mkStorage(stored);
  const rootEl = { dataset: docTheme ? { siteTheme: docTheme } : {}, style: { removeProperty(){} } };
  const bodyEl = bodyNull ? null : { dataset: { route }, classList: mkClassList(bodyClasses) };
  const switcher = {
    dataset: {},
    querySelectorAll(sel){ return sel === "[data-era-option]" ? eraBtns : []; },
  };
  const dispatched = [];
  const sandbox = {
    console, setTimeout, clearTimeout, URLSearchParams, Intl, Map, Set, Object, Math, Number, String, Array,
    CustomEvent: class CustomEvent { constructor(type, opts){ this.type = type; this.detail = opts && opts.detail; } },
    localStorage: storage,
    document: {
      readyState: "loading",
      documentElement: rootEl,
      body: bodyEl,
      addEventListener(){},
      querySelector(){ return null; },
      querySelectorAll(sel){
        if (sel === "[data-era-option]") return eraBtns;
        if (sel === "[data-era-switcher]") return [switcher];
        return [];
      },
      getElementById(){ return null; },
      createElement(){ return { setAttribute(){}, classList: mkClassList(), style: {}, appendChild(){} }; },
    },
    window: {
      location: { search: "" },
      matchMedia(){ return { matches: false, addEventListener(){} }; },
      dispatchEvent(ev){ dispatched.push(ev); },
      addEventListener(){},
    },
  };
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(APP_JS, sandbox, { filename: "website/app.js" });
  return { sandbox, storage, rootEl, dispatched };
}

// 1) readStoredSiteEra: valid "aegis" vs invalid "bogus" vs empty
const cValid = makeAppCtx({ stored: { "agyis-site-era": "aegis" } });
if (cValid.sandbox.readStoredSiteEra() !== "aegis") throw new Error("Expected readStoredSiteEra() === 'aegis'");
const cBogus = makeAppCtx({ stored: { "agyis-site-era": "bogus" } });
if (cBogus.sandbox.readStoredSiteEra() !== null) throw new Error("Expected readStoredSiteEra() === null for 'bogus'");
const cEmpty = makeAppCtx({ stored: {} });
if (cEmpty.sandbox.readStoredSiteEra() !== null) throw new Error("Expected readStoredSiteEra() === null when absent");

// 2) writeStoredSiteEra via era button click + invalid/empty clear
const btnListeners = {};
const crimsonBtn = {
  classList: mkClassList(),
  getAttribute(k){ return k === "data-era-option" ? "crimson" : null; },
  setAttribute(){},
  addEventListener(ev, fn){ (btnListeners[ev] ||= []).push(fn); },
};
const cClick = makeAppCtx({ stored: { "agyis-site-era": "xray" }, route: "home", eraBtns: [crimsonBtn] });
cClick.sandbox.initEraSwitcher();
for (const fn of (btnListeners.click || [])) fn();
const setCalls = cClick.storage.calls.set;
if (!setCalls.some(([k, v]) => k === "agyis-site-era" && v === "crimson")) {
  throw new Error("Era button click did not call localStorage.setItem('agyis-site-era', 'crimson'): " + JSON.stringify(setCalls));
}
if (cClick.rootEl.dataset.siteTheme !== "crimson") {
  throw new Error("Era button click did not update documentElement.dataset.siteTheme to 'crimson'");
}
cClick.sandbox.writeStoredSiteEra("");
if (!cClick.storage.calls.remove.includes("agyis-site-era")) {
  throw new Error("writeStoredSiteEra('') did not call localStorage.removeItem('agyis-site-era')");
}
const rmBefore = cClick.storage.calls.remove.length;
cClick.sandbox.writeStoredSiteEra("not-a-real-era");
if (cClick.storage.calls.remove.length !== rmBefore + 1) {
  throw new Error("writeStoredSiteEra('not-a-real-era') did not call localStorage.removeItem");
}

// 3) isEraLockedRoute / getSiteThemeName: null body, regent locked, home unlocked
const cNullBody = makeAppCtx({ bodyNull: true, stored: { "agyis-site-era": "aegis" } });
if (cNullBody.sandbox.isEraLockedRoute() !== false) throw new Error("Expected isEraLockedRoute() === false when body is null");
if (cNullBody.sandbox.getSiteThemeName() !== "aegis") throw new Error("Expected getSiteThemeName() === 'aegis' when body is null");

const cRegent = makeAppCtx({ route: "regent", stored: { "agyis-site-era": "aegis" } });
if (cRegent.sandbox.isEraLockedRoute() !== true) throw new Error("Expected isEraLockedRoute() === true on regent route");
if (cRegent.sandbox.getSiteThemeName() !== "crimson") throw new Error("Expected getSiteThemeName() === 'crimson' on regent route");

const cHome = makeAppCtx({ route: "home", stored: { "agyis-site-era": "aegis" } });
if (cHome.sandbox.isEraLockedRoute() !== false) throw new Error("Expected isEraLockedRoute() === false on home route");
if (cHome.sandbox.getSiteThemeName() !== "aegis") throw new Error("Expected getSiteThemeName() === 'aegis' on home route");

// 4) xray.js initXrayParallax boot, reduced-motion guard, zero-rect guard, pointermove rAF
function runXray({ reduced = false, coarse = false, rect = { left: 0, top: 0, width: 1000, height: 500 } } = {}) {
  const stageListeners = {};
  const styleProps = {};
  let rafQueue = [];
  const stage = {
    style: { setProperty(k, v){ styleProps[k] = v; } },
    addEventListener(ev, fn){ (stageListeners[ev] ||= []).push(fn); },
    getBoundingClientRect(){ return rect; },
  };
  const sandbox = {
    console, setTimeout, clearTimeout, Math, Number, String, Array, Object, Map, Set,
    requestAnimationFrame(cb){ rafQueue.push(cb); return rafQueue.length; },
    cancelAnimationFrame(){},
    document: {
      readyState: "complete",
      addEventListener(){},
      querySelector(sel){ return sel === "[data-xray-parallax]" ? stage : null; },
      querySelectorAll(){ return []; },
      getElementById(){ return null; },
    },
    window: {
      matchMedia(q){
        if (String(q).includes("prefers-reduced-motion")) return { matches: reduced };
        if (String(q).includes("pointer: coarse")) return { matches: coarse };
        return { matches: false };
      },
      addEventListener(){},
    },
  };
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(XRAY_JS, sandbox, { filename: "website/xray/xray.js" });
  return {
    stageListeners,
    styleProps,
    flushRaf(){ while (rafQueue.length) { const cb = rafQueue.shift(); cb(); } },
  };
}

const xReduced = runXray({ reduced: true, coarse: false });
if ((xReduced.stageListeners.pointermove || []).length !== 0) {
  throw new Error("xray parallax must NOT attach pointermove when reduced motion is true");
}
const xCoarse = runXray({ reduced: false, coarse: true });
if ((xCoarse.stageListeners.pointermove || []).length !== 0) {
  throw new Error("xray parallax must NOT attach pointermove when pointer is coarse");
}
const xZeroW = runXray({ reduced: false, coarse: false, rect: { left: 0, top: 0, width: 0, height: 100 } });
for (const fn of (xZeroW.stageListeners.pointermove || [])) fn({ clientX: 50, clientY: 50 });
xZeroW.flushRaf();
if (Object.prototype.hasOwnProperty.call(xZeroW.styleProps, "--xray-px")) {
  throw new Error("xray parallax must NOT set --xray-px when rect.width === 0");
}
const xLive = runXray({ reduced: false, coarse: false, rect: { left: 0, top: 0, width: 1000, height: 500 } });
if ((xLive.stageListeners.pointermove || []).length === 0) {
  throw new Error("xray parallax boot did not attach pointermove listener");
}
for (const fn of xLive.stageListeners.pointermove) fn({ clientX: 750, clientY: 375 });
xLive.flushRaf();
if (xLive.styleProps["--xray-px"] !== "0.500" || xLive.styleProps["--xray-py"] !== "0.500") {
  throw new Error("Expected --xray-px and --xray-py === '0.500', got " + JSON.stringify(xLive.styleProps));
}

console.log("WEBSITE_JS_MUTANT_KILL_OK");
"""
            )
            proc = subprocess.run([node_bin, "-"], input=driver, capture_output=True, text=True, timeout=5.0)
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            self.assertIn("WEBSITE_JS_MUTANT_KILL_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
