# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""TOML configuration and post frontmatter loaders for ``pipeline.microblog``."""

from __future__ import annotations

import math
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_FRONTMATTER_RE = re.compile(r"\A\+\+\+\r?\n(.*?)\r?\n\+\+\+(?:\r?\n|\Z)", re.DOTALL)
_WORD_RE = re.compile(r"[A-Za-z0-9]+")


@dataclass(frozen=True)
class EraSwitcherOption:
    """Single button option in the optional footer era switcher."""

    option_id: str
    label: str
    active: bool = False


@dataclass(frozen=True)
class EraSwitcherConfig:
    """Optional footer era-preview switcher loaded from ``[era_switcher]``."""

    label: str = ""
    aria_label: str = "Theme preview"
    options: tuple[EraSwitcherOption, ...] = ()


@dataclass(frozen=True)
class EraConfig:
    """Theme-era metadata loaded from ``[eras.<name>]``."""

    name: str
    body_class: str = ""
    logo: str = ""
    theme_color_light: str = "#f5f5f5"
    theme_color_dark: str = "#111111"
    era_switcher: bool = True


@dataclass(frozen=True)
class CoverConfig:
    """Article cover media metadata."""

    dark: str
    light: str = ""
    alt_dark: str = ""
    alt_light: str = ""
    xray_native: bool = False


@dataclass(frozen=True)
class StatItem:
    """Single KPI cell in ``.article-stat-strip``."""

    figure: str
    label: str
    sub: str = ""


@dataclass(frozen=True)
class CrosslinkItem:
    """Crosslink card rendered at article end."""

    href: str
    title: str
    desc: str
    tag: str = ""


@dataclass(frozen=True)
class ImmortalLink:
    """Optional repository pill link inside ``.blog-meta``."""

    href: str
    label: str


@dataclass(frozen=True)
class Post:
    """Parsed Markdown post with TOML frontmatter."""

    slug: str
    title: str
    date: str
    author: str
    badge: str
    tags: tuple[str, ...]
    read_time: str
    featured: bool
    era_lock: str
    immortal_relic: bool
    historical_freeze: bool
    lead: str
    description: str
    og_description: str
    twitter_description: str
    card_excerpt: str
    card_cta: str
    cover: CoverConfig
    stats: tuple[StatItem, ...]
    crosslinks: tuple[CrosslinkItem, ...]
    body: str
    source_path: Path
    meta_note: str = ""
    footer_legal_extra: str = ""
    immortal_link: ImmortalLink | None = None
    og_title: str = ""
    twitter_title: str = ""


@dataclass(frozen=True)
class BlogConfig:
    """Site-level microblog configuration loaded from ``blog.toml``."""

    root_dir: Path
    title: str
    site_name: str
    brand_title: str
    subtitle: str
    description: str
    og_description: str
    twitter_description: str
    base_url: str
    blog_path: str
    default_author: str
    og_image: str
    og_image_width: int
    og_image_height: int
    apple_touch_icon: str
    favicon_ico: str
    manifest: str
    default_logo: str
    version: str
    posts_dir: Path
    includes_dir: Path
    output_dir: Path
    nav_partial: Path
    footer_partial: Path
    banner_dark: str
    banner_light: str
    index_takeaway_label: str
    index_takeaway_html: str
    filter_tags: tuple[str, ...]
    feed_title: str
    feed_subtitle: str
    feed_id: str
    feed_filename: str
    manifest_filename: str
    relic_pill_label: str
    relic_pill_title: str
    relic_note: str
    nav_keys: tuple[str, ...] = ()
    era_switcher: EraSwitcherConfig = field(default_factory=EraSwitcherConfig)
    eras: dict[str, EraConfig] = field(default_factory=dict)


def _resolve_version(base_dir: Path, raw_site: dict[str, Any]) -> str:
    version_file = raw_site.get("version_file", "")
    default_ver = str(raw_site.get("default_version", "1.0.0"))
    if not version_file:
        return default_ver
    candidate = (base_dir / version_file).resolve()
    if not candidate.is_file():
        return default_ver
    data = tomllib.loads(candidate.read_text(encoding="utf-8"))
    project = data.get("project", {})
    return str(project.get("version", default_ver))


def _load_eras(raw_eras: dict[str, Any], default_logo: str) -> dict[str, EraConfig]:
    eras: dict[str, EraConfig] = {}
    for name, cfg in raw_eras.items():
        eras[name] = EraConfig(
            name=name,
            body_class=str(cfg.get("body_class", "")),
            logo=str(cfg.get("logo", default_logo)),
            theme_color_light=str(cfg.get("theme_color_light", "#f5f5f5")),
            theme_color_dark=str(cfg.get("theme_color_dark", "#111111")),
            era_switcher=bool(cfg.get("era_switcher", name == "none")),
        )
    if "none" not in eras:
        eras["none"] = EraConfig(name="none", logo=default_logo, era_switcher=True)
    return eras


def load_config(config_path: Path) -> BlogConfig:
    """Load and validate a ``blog.toml`` manifest."""
    cfg_path = config_path.resolve()
    raw = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    base_dir = cfg_path.parent
    site = raw.get("site", {})
    paths = raw.get("paths", {})
    filters = raw.get("filters", {})
    feed = raw.get("feed", {})
    relic = raw.get("relic", {})
    switcher_raw = raw.get("era_switcher", {})
    era_switcher = EraSwitcherConfig(
        label=str(switcher_raw.get("label", "")),
        aria_label=str(switcher_raw.get("aria_label", "Theme preview")),
        options=tuple(
            EraSwitcherOption(
                option_id=str(opt["id"]),
                label=str(opt["label"]),
                active=bool(opt.get("active", False)),
            )
            for opt in switcher_raw.get("options", [])
        ),
    )
    nav_keys = tuple(str(k) for k in paths.get("nav_keys", ()))
    default_logo = str(site.get("default_logo", "assets/logo.svg"))
    base_url = str(site.get("base_url", "")).rstrip("/")
    blog_path = str(site.get("blog_path", "/blog/"))
    if not blog_path.startswith("/"):
        blog_path = "/" + blog_path
    if not blog_path.endswith("/"):
        blog_path += "/"
    return BlogConfig(
        root_dir=base_dir,
        title=str(site.get("title", "Blog")),
        site_name=str(site.get("site_name", "Site")),
        brand_title=str(site.get("brand_title", site.get("site_name", "Site"))),
        subtitle=str(site.get("subtitle", "")),
        description=str(site.get("description", "")),
        og_description=str(site.get("og_description", site.get("description", ""))),
        twitter_description=str(site.get("twitter_description", site.get("description", ""))),
        base_url=base_url,
        blog_path=blog_path,
        default_author=str(site.get("default_author", "")),
        og_image=str(site.get("og_image", "")),
        og_image_width=int(site.get("og_image_width", 1200)),
        og_image_height=int(site.get("og_image_height", 630)),
        apple_touch_icon=str(site.get("apple_touch_icon", "assets/apple-touch-icon.png")),
        favicon_ico=str(site.get("favicon_ico", "favicon.ico")),
        manifest=str(site.get("manifest", "site.webmanifest")),
        default_logo=default_logo,
        version=_resolve_version(base_dir, site),
        posts_dir=(base_dir / paths.get("posts_dir", "posts")).resolve(),
        includes_dir=(base_dir / paths.get("includes_dir", "includes")).resolve(),
        output_dir=(base_dir / paths.get("output_dir", ".")).resolve(),
        nav_partial=(base_dir / paths.get("nav_partial", "../_partials/nav.html")).resolve(),
        footer_partial=(base_dir / paths.get("footer_partial", "../_partials/footer.html")).resolve(),
        banner_dark=str(paths.get("banner_dark", "")),
        banner_light=str(paths.get("banner_light", "")),
        index_takeaway_label=str(paths.get("index_takeaway_label", "")),
        index_takeaway_html=str(paths.get("index_takeaway_html", "")),
        filter_tags=tuple(str(t) for t in filters.get("tags", [])),
        feed_title=str(feed.get("title", site.get("title", "Blog"))),
        feed_subtitle=str(feed.get("subtitle", site.get("subtitle", ""))),
        feed_id=str(feed.get("id", f"{base_url}{blog_path}feed.xml")),
        feed_filename=str(feed.get("filename", "feed.xml")),
        manifest_filename=str(feed.get("manifest_filename", "posts.json")),
        relic_pill_label=str(relic.get("pill_label", "Standby Relic")),
        relic_pill_title=str(relic.get("pill_title", "")),
        relic_note=str(relic.get("note", "")),
        nav_keys=nav_keys,
        era_switcher=era_switcher,
        eras=_load_eras(raw.get("eras", {}), default_logo),
    )


def parse_frontmatter(raw: str, source: Path) -> tuple[dict[str, Any], str]:
    """Split TOML ``+++`` frontmatter from Markdown body."""
    match = _FRONTMATTER_RE.match(raw)
    if not match:
        raise ValueError(f"Missing TOML +++ frontmatter in {source}")
    meta = tomllib.loads(match.group(1))
    return meta, raw[match.end() :]


def compute_read_time(body: str, wpm: int = 220) -> str:
    """Estimate reading time at ``wpm`` words per minute."""
    cleaned = re.sub(r"```.*?```", " ", body, flags=re.DOTALL)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    words = len(_WORD_RE.findall(cleaned))
    minutes = max(1, math.ceil(words / max(1, wpm)))
    return f"{minutes} min read"


def _parse_post(path: Path, config: BlogConfig) -> Post:
    meta, body = parse_frontmatter(path.read_text(encoding="utf-8"), path)
    cover_raw = meta.get("cover", {})
    cover = CoverConfig(
        dark=str(cover_raw.get("dark", "")),
        light=str(cover_raw.get("light", "")),
        alt_dark=str(cover_raw.get("alt_dark", "")),
        alt_light=str(cover_raw.get("alt_light", "")),
        xray_native=bool(cover_raw.get("xray_native", False)),
    )
    stats = tuple(
        StatItem(
            figure=str(item["figure"]),
            label=str(item["label"]),
            sub=str(item.get("sub", "")),
        )
        for item in meta.get("stats", [])
    )
    crosslinks = tuple(
        CrosslinkItem(
            href=str(item["href"]),
            title=str(item["title"]),
            desc=str(item["desc"]),
            tag=str(item.get("tag", "")),
        )
        for item in meta.get("crosslinks", [])
    )
    immortal_raw = meta.get("immortal_link")
    immortal_link = (
        ImmortalLink(href=str(immortal_raw["href"]), label=str(immortal_raw["label"]))
        if isinstance(immortal_raw, dict) and immortal_raw.get("href")
        else None
    )
    slug = str(meta.get("slug") or path.stem).strip()
    read_time = str(meta.get("read_time", "")).strip() or compute_read_time(body)
    description = str(meta.get("description", ""))
    return Post(
        slug=slug,
        title=str(meta["title"]),
        date=str(meta["date"]),
        author=str(meta.get("author", config.default_author)),
        badge=str(meta.get("badge", "Note")),
        tags=tuple(str(t) for t in meta.get("tags", [])),
        read_time=read_time,
        featured=bool(meta.get("featured", False)),
        era_lock=str(meta.get("era_lock", "none")),
        immortal_relic=bool(meta.get("immortal_relic", False)),
        historical_freeze=bool(meta.get("historical_freeze", True)),
        lead=str(meta.get("lead", "")),
        description=description,
        og_description=str(meta.get("og_description", description)),
        twitter_description=str(meta.get("twitter_description", description)),
        card_excerpt=str(meta.get("card_excerpt", description)),
        card_cta=str(meta.get("card_cta", "Read field note")),
        cover=cover,
        stats=stats,
        crosslinks=crosslinks,
        body=body,
        source_path=path,
        meta_note=str(meta.get("meta_note", "")),
        footer_legal_extra=str(meta.get("footer_legal_extra", "")),
        immortal_link=immortal_link,
        og_title=str(meta.get("og_title", "")),
        twitter_title=str(meta.get("twitter_title", "")),
    )


def load_posts(config: BlogConfig) -> list[Post]:
    """Load all ``*.md`` posts sorted reverse-chronologically."""
    if not config.posts_dir.is_dir():
        return []
    posts = [_parse_post(p, config) for p in sorted(config.posts_dir.glob("*.md"))]
    posts.sort(key=lambda p: (p.date, 1 if p.featured else 0, p.slug), reverse=True)
    return posts
