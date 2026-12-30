# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""HTML, Atom 1.0 XML, and ``posts.json`` renderers for ``pipeline.microblog``."""

from __future__ import annotations

import html
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from .config import BlogConfig, EraConfig, EraSwitcherConfig, Post

_EXT_SVG = (
    '<svg class="ext-mark" width="12" height="12" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="2.2" stroke-linecap="round" '
    'stroke-linejoin="round" aria-hidden="true">'
    '<path d="M7 17 17 7"/><path d="M7 7h10v10"/></svg>'
)
_RELIC_SVG = (
    '<svg class="immortal-relic-ico" width="13" height="13" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="2" stroke-linecap="round" '
    'stroke-linejoin="round" aria-hidden="true">'
    '<path d="M12 2 4 6v6c0 5 3.4 8.5 8 10 4.6-1.5 8-5 8-10V6z"/>'
    '<path d="M12 7.5 14.5 12 12 16.5 9.5 12z"/></svg>'
)


def _build_era_switcher_html(switcher: EraSwitcherConfig) -> str:
    if not switcher.options:
        return ""
    buttons = []
    for opt in switcher.options:
        cls = "era-switcher-btn is-active" if opt.active else "era-switcher-btn"
        pressed = "true" if opt.active else "false"
        opt_id = html.escape(opt.option_id, quote=True)
        opt_label = html.escape(opt.label, quote=False)
        buttons.append(
            f'          <button type="button" class="{cls}" data-era-option="{opt_id}" '
            f'aria-pressed="{pressed}">{opt_label}</button>'
        )
    return (
        '      <div class="footer-era-preview">\n'
        f'        <span class="footer-era-label">{html.escape(switcher.label, quote=False)}</span>\n'
        f'        <div class="era-switcher" data-era-switcher role="group" aria-label="{html.escape(switcher.aria_label, quote=True)}">\n'
        + "\n".join(buttons)
        + "\n        </div>\n"
        "      </div>\n"
    )


def render_partial(
    template: str,
    *,
    root: str,
    active: str,
    logo: str,
    show_era_switcher: bool,
    version: str,
    site_name: str,
    nav_keys: tuple[str, ...] = (),
    era_switcher_html: str = "",
    footer_legal_extra: str = "",
) -> str:
    """Substitute standard tokens into a shared nav/footer HTML partial."""
    replacements = {
        "{{root}}": root,
        "{{logo}}": logo,
        "{{version}}": version,
        "{{site_name}}": html.escape(site_name, quote=False),
        "{{era_switcher}}": era_switcher_html if show_era_switcher else "",
        "{{footer_legal_extra}}": f" {footer_legal_extra}" if footer_legal_extra else "",
    }
    for key in nav_keys:
        is_active = key == active
        replacements[f"{{{{active_{key}_cls}}}}"] = " is-active" if is_active else ""
        replacements[f"{{{{active_{key}_aria}}}}"] = ' aria-current="page"' if is_active else ""
    out = template
    for token, value in replacements.items():
        out = out.replace(token, value)
    return out


def _get_era(config: BlogConfig, era_lock: str) -> EraConfig:
    return config.eras.get(era_lock) or config.eras["none"]


def _head_html(
    config: BlogConfig,
    *,
    root: str,
    blog_js_src: str,
    title: str,
    description: str,
    og_title: str,
    og_description: str,
    twitter_title: str,
    twitter_description: str,
    og_type: str,
    canonical: str,
    era: EraConfig,
) -> str:
    feed_url = f"{config.base_url}{config.blog_path}{config.feed_filename}"
    ver = html.escape(config.version, quote=True)
    return "\n".join(
        [
            "<!DOCTYPE html>",
            '<html lang="en">',
            "<head>",
            '  <meta charset="utf-8">',
            '  <meta name="viewport" content="width=device-width, initial-scale=1">',
            '  <meta name="color-scheme" content="light dark">',
            '  <script>try{const s=localStorage.getItem("color-scheme");if(s==="light"||s==="dark"){document.querySelector(\'meta[name="color-scheme"]\').content=s;}}catch{}</script>',
            f"  <title>{html.escape(title, quote=False)}</title>",
            f'  <meta name="description" content="{html.escape(description, quote=True)}">',
            f'  <meta property="og:title" content="{html.escape(og_title, quote=True)}">',
            f'  <meta property="og:description" content="{html.escape(og_description, quote=True)}">',
            f'  <meta property="og:type" content="{html.escape(og_type, quote=True)}">',
            f'  <meta property="og:url" content="{html.escape(canonical, quote=True)}">',
            f'  <link rel="canonical" href="{html.escape(canonical, quote=True)}">',
            f'  <link rel="alternate" type="application/atom+xml" title="{html.escape(config.feed_title, quote=True)}" href="{html.escape(feed_url, quote=True)}">',
            f'  <meta property="og:image" content="{html.escape(config.og_image, quote=True)}">',
            f'  <meta property="og:image:width" content="{config.og_image_width}">',
            f'  <meta property="og:image:height" content="{config.og_image_height}">',
            '  <meta name="twitter:card" content="summary_large_image">',
            f'  <meta name="twitter:title" content="{html.escape(twitter_title, quote=True)}">',
            f'  <meta name="twitter:description" content="{html.escape(twitter_description, quote=True)}">',
            f'  <meta name="twitter:image" content="{html.escape(config.og_image, quote=True)}">',
            f'  <meta name="theme-color" content="{html.escape(era.theme_color_light, quote=True)}" media="(prefers-color-scheme: light)">',
            f'  <meta name="theme-color" content="{html.escape(era.theme_color_dark, quote=True)}" media="(prefers-color-scheme: dark)">',
            f'  <link rel="icon" href="{root}/{config.favicon_ico}" sizes="any">',
            f'  <link rel="icon" href="{root}/{era.logo}" type="image/svg+xml">',
            f'  <link rel="apple-touch-icon" href="{root}/{config.apple_touch_icon}">',
            f'  <link rel="manifest" href="{root}/{config.manifest}">',
            '  <link rel="preconnect" href="https://fonts.googleapis.com">',
            '  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>',
            '  <link href="https://fonts.googleapis.com/css2?family=Instrument+Sans:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet">',
            f'  <link rel="stylesheet" href="{root}/styles.css?v={ver}">',
            f'  <script type="module" src="{root}/app.js?v={ver}"></script>',
            f'  <script type="module" src="{blog_js_src}?v={ver}"></script>',
            "</head>",
        ]
    )


def render_post_page(
    config: BlogConfig,
    post: Post,
    body_html: str,
    toc: list[tuple[str, str]],
    nav_template: str,
    footer_template: str,
) -> str:
    """Render a complete standalone HTML page for a Field Note article."""
    root = "../.."
    era = _get_era(config, post.era_lock)
    canonical = f"{config.base_url}{config.blog_path}{post.slug}/"
    head = _head_html(
        config,
        root=root,
        blog_js_src="../blog.js",
        title=f"{post.title} | {config.title}",
        description=post.description,
        og_title=post.og_title or post.title,
        og_description=post.og_description,
        twitter_title=post.twitter_title or post.title,
        twitter_description=post.twitter_description,
        og_type="article",
        canonical=canonical,
        era=era,
    )
    body_attrs = ['id="top"', 'data-route="blog-article"', f'data-data-root="{root}/data"']
    if post.immortal_relic:
        body_attrs.append('data-immortal-relic="on"')
    if post.historical_freeze:
        body_attrs.append('data-historical-freeze="true"')
    if era.body_class:
        body_attrs.append(f'class="{html.escape(era.body_class, quote=True)}"')

    switcher_html = _build_era_switcher_html(config.era_switcher)
    nav_html = render_partial(
        nav_template,
        root=root,
        active="blog",
        logo=era.logo,
        show_era_switcher=era.era_switcher,
        version=config.version,
        site_name=config.site_name,
        nav_keys=config.nav_keys,
        era_switcher_html=switcher_html,
    )
    footer_html = render_partial(
        footer_template,
        root=root,
        active="blog",
        logo=era.logo,
        show_era_switcher=era.era_switcher,
        version=config.version,
        site_name=config.site_name,
        nav_keys=config.nav_keys,
        era_switcher_html=switcher_html,
        footer_legal_extra=post.footer_legal_extra,
    )
    stage_classes = ["article-cover-stage"]
    if post.cover.light:
        stage_classes.append("article-cover-stage--dual")
    if post.cover.xray_native:
        stage_classes.append("xray-art-native")
    stage_extra = " data-no-era-filter" if post.cover.xray_native else ""
    if post.cover.light:
        cover_bg = (
            f'              <img class="polarity-dark" src="{root}/{html.escape(post.cover.dark, quote=True)}" '
            f'alt="{html.escape(post.cover.alt_dark, quote=True)}" width="1344" height="756" fetchpriority="high">\n'
            f'              <img class="polarity-light" src="{root}/{html.escape(post.cover.light, quote=True)}" '
            f'alt="{html.escape(post.cover.alt_light, quote=True)}" width="1344" height="756" fetchpriority="high">'
        )
    else:
        cover_bg = (
            f'              <img src="{root}/{html.escape(post.cover.dark, quote=True)}" '
            f'alt="{html.escape(post.cover.alt_dark, quote=True)}" width="1344" height="756" fetchpriority="high">'
        )
    meta_parts = [
        f'                <span class="blog-tag">{html.escape(post.badge, quote=False)}</span>',
        f"                <span>{html.escape(post.date, quote=False)}</span>",
        f"                <span>{html.escape(post.meta_note or post.read_time, quote=False)}</span>",
        f"                <span>By {html.escape(post.author, quote=False)}</span>",
    ]
    if post.immortal_link:
        meta_parts.append(
            f'                <a class="immortal-link" href="{html.escape(post.immortal_link.href, quote=True)}" '
            f'target="_blank" rel="noopener noreferrer">{html.escape(post.immortal_link.label, quote=False)}{_EXT_SVG}</a>'
        )
    relic_note_html = ""
    if post.immortal_relic:
        meta_parts.append(
            '                <button type="button" class="immortal-relic-pill" data-immortal-relic-toggle '
            'aria-pressed="true" aria-expanded="false" aria-controls="immortal-relic-note" '
            f'title="{html.escape(config.relic_pill_title, quote=True)}">\n'
            f"                  {_RELIC_SVG}\n"
            f"                  <span>{config.relic_pill_label}</span>\n"
            "                </button>"
        )
        relic_note_html = (
            '\n              <div id="immortal-relic-note" class="immortal-relic-note" role="status" hidden>\n'
            f"                <p>{html.escape(config.relic_note, quote=False)}</p>\n"
            "              </div>"
        )
    stats_html = ""
    if post.stats:
        cells = []
        for s in post.stats:
            sub = f'\n                  <span class="metric-sub">{html.escape(s.sub, quote=False)}</span>' if s.sub else ""
            cells.append(
                '                <div class="metric-cell">\n'
                f'                  <span class="metric-figure tabular-num">{html.escape(s.figure, quote=False)}</span>\n'
                f'                  <span class="metric-label">{html.escape(s.label, quote=False)}</span>{sub}\n'
                "                </div>"
            )
        stats_html = (
            f'\n              <div class="article-stat-strip" aria-label="{html.escape(post.title, quote=True)} highlights">\n'
            + "\n".join(cells)
            + "\n              </div>"
        )
    toc_links = "\n".join(
        f'            <li><a href="#{html.escape(sid, quote=True)}">{html.escape(label, quote=False)}</a></li>'
        for sid, label in toc
    )
    cross_html = ""
    if post.crosslinks:
        cards = []
        for c in post.crosslinks:
            tag = f'\n            <span class="blog-tag">{html.escape(c.tag, quote=False)}</span>' if c.tag else ""
            cards.append(
                f'          <a class="article-crosslink-card" href="{html.escape(c.href, quote=True)}">{tag}\n'
                f"            <strong>{html.escape(c.title, quote=False)}</strong>\n"
                f"            <span>{html.escape(c.desc, quote=False)}</span>\n"
                "          </a>"
            )
        cross_html = '\n        <div class="article-crosslinks" aria-label="Related links">\n' + "\n".join(cards) + "\n        </div>"
    return (
        f"{head}\n"
        f"<body {' '.join(body_attrs)}>\n"
        '  <a href="#main-content" class="skip-link visually-hidden">Skip to main content</a>\n'
        '  <div id="status-announcer" class="visually-hidden" aria-live="polite" aria-atomic="true"></div>\n'
        '  <div class="article-progress" role="progressbar" aria-label="Reading progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"></div>\n\n'
        f"{nav_html}\n"
        "  <main>\n"
        '    <article aria-labelledby="main-content">\n'
        '      <header class="article-hero">\n'
        '        <div class="container">\n'
        f'          <div class="{" ".join(stage_classes)}"{stage_extra}>\n'
        '            <div class="article-cover-bg" aria-hidden="true">\n'
        f"{cover_bg}\n"
        "            </div>\n"
        '            <div class="article-cover-scrim" aria-hidden="true"></div>\n'
        '            <div class="article-cover-inner">\n'
        f'              <a href="../" class="article-back-link">Back to {html.escape(config.title, quote=False)}</a>\n'
        '              <div class="blog-meta">\n'
        + "\n".join(meta_parts)
        + "\n              </div>"
        + relic_note_html
        + f'\n              <h1 id="main-content" tabindex="-1">{html.escape(post.title, quote=False)}</h1>\n'
        f'              <p class="story-lead">{post.lead}</p>{stats_html}\n'
        "            </div>\n"
        "          </div>\n"
        "        </div>\n"
        "      </header>\n\n"
        '      <div class="container article-layout">\n'
        '        <aside class="article-toc" aria-label="On this page">\n'
        "          <h2>Contents</h2>\n"
        "          <ul>\n"
        f"{toc_links}\n"
        "          </ul>\n"
        "        </aside>\n\n"
        '        <div class="article-body">\n'
        f"{body_html}{cross_html}\n"
        "        </div>\n"
        "      </div>\n"
        "    </article>\n"
        "  </main>\n\n"
        f"{footer_html}\n"
        "</body>\n</html>\n"
    )


def render_index_page(
    config: BlogConfig,
    posts: list[Post],
    nav_template: str,
    footer_template: str,
) -> str:
    """Render the reverse-chronological Field Notes index page."""
    root = ".."
    era = _get_era(config, "none")
    canonical = f"{config.base_url}{config.blog_path}"
    head = _head_html(
        config,
        root=root,
        blog_js_src="./blog.js",
        title=f"{config.title} | {config.brand_title} {config.version}",
        description=config.description,
        og_title=f"{config.title} | {config.brand_title} {config.version}",
        og_description=config.og_description,
        twitter_title=f"{config.title} | {config.brand_title} {config.version}",
        twitter_description=config.twitter_description,
        og_type="website",
        canonical=canonical,
        era=era,
    )
    switcher_html = _build_era_switcher_html(config.era_switcher)
    nav_html = render_partial(
        nav_template,
        root=root,
        active="blog",
        logo=era.logo,
        show_era_switcher=era.era_switcher,
        version=config.version,
        site_name=config.site_name,
        nav_keys=config.nav_keys,
        era_switcher_html=switcher_html,
    )
    footer_html = render_partial(
        footer_template,
        root=root,
        active="blog",
        logo=era.logo,
        show_era_switcher=era.era_switcher,
        version=config.version,
        site_name=config.site_name,
        nav_keys=config.nav_keys,
        era_switcher_html=switcher_html,
    )
    filter_btns = [
        '            <button type="button" class="blog-filter-btn is-active" data-filter="all" aria-pressed="true">All</button>'
    ]
    for tag in config.filter_tags:
        esc = html.escape(tag, quote=True)
        filter_btns.append(
            f'            <button type="button" class="blog-filter-btn" data-filter="{esc}" aria-pressed="false">{html.escape(tag, quote=False)}</button>'
        )
    cards = []
    for post in posts:
        card_cls = "blog-card blog-card--featured" if post.featured else "blog-card"
        media_classes = ["blog-card-media"]
        if post.cover.light:
            media_classes.append("polarity-swap")
        if post.cover.xray_native:
            media_classes.append("xray-art-native")
        media_extra = " data-no-era-filter" if post.cover.xray_native else ""
        priority = ' fetchpriority="high"' if post.featured else ""
        if post.cover.light:
            media_inner = (
                f'              <img class="polarity-dark" src="{root}/{html.escape(post.cover.dark, quote=True)}" '
                f'alt="{html.escape(post.cover.alt_dark, quote=True)}" width="1344" height="756"{priority}>\n'
                f'              <img class="polarity-light" src="{root}/{html.escape(post.cover.light, quote=True)}" '
                f'alt="{html.escape(post.cover.alt_light, quote=True)}" width="1344" height="756"{priority}>'
            )
        else:
            media_inner = (
                f'              <img src="{root}/{html.escape(post.cover.dark, quote=True)}" '
                f'alt="{html.escape(post.cover.alt_dark, quote=True)}" width="1344" height="756"{priority}>'
            )
        cards.append(
            f'          <article class="{card_cls}" data-tags="{html.escape(",".join(post.tags), quote=True)}">\n'
            f'            <div class="{" ".join(media_classes)}"{media_extra}>\n'
            f"{media_inner}\n"
            "            </div>\n"
            '            <div class="blog-card-body">\n'
            '              <div class="blog-meta">\n'
            f'                <span class="blog-tag">{html.escape(post.badge, quote=False)}</span>\n'
            f"                <span>{html.escape(post.date, quote=False)}</span>\n"
            f"                <span>{html.escape(post.read_time, quote=False)}</span>\n"
            f"                <span>By {html.escape(post.author, quote=False)}</span>\n"
            "              </div>\n"
            f'              <h3><a href="./{html.escape(post.slug, quote=True)}/">{html.escape(post.title, quote=False)}</a></h3>\n'
            f"              <p>{html.escape(post.card_excerpt, quote=False)}</p>\n"
            f'              <a href="./{html.escape(post.slug, quote=True)}/" class="blog-read-link">{html.escape(post.card_cta, quote=False)}</a>\n'
            "            </div>\n"
            "          </article>"
        )
    noun = "field note" if len(posts) == 1 else "field notes"
    takeaway = ""
    if config.index_takeaway_html:
        takeaway = (
            '\n        <div class="story-takeaway">\n'
            f'          <span class="story-takeaway-stat">{html.escape(config.index_takeaway_label, quote=False)}</span>\n'
            f"          <span>{config.index_takeaway_html}</span>\n"
            "        </div>"
        )
    return (
        f"{head}\n"
        f'<body id="top" data-route="blog" data-data-root="{root}/data">\n'
        '  <a href="#main-content" class="skip-link visually-hidden">Skip to main content</a>\n'
        '  <div id="status-announcer" class="visually-hidden" aria-live="polite" aria-atomic="true"></div>\n\n'
        f"{nav_html}\n"
        "  <main>\n"
        '    <section class="blog-banner subpage-banner subpage-banner--dual depth-stage depth-stage--compact" aria-labelledby="main-content">\n'
        f'      <img src="{root}/{html.escape(config.banner_dark, quote=True)}" alt="" class="depth-layer depth-layer--scene polarity-dark" width="1344" height="756" aria-hidden="true">\n'
        f'      <img src="{root}/{html.escape(config.banner_light, quote=True)}" alt="" class="depth-layer depth-layer--scene polarity-light" width="1344" height="756" aria-hidden="true">\n'
        '      <div class="depth-scrim" aria-hidden="true"></div>\n'
        '      <div class="container depth-content">\n'
        '        <div class="subpage-banner-inner">\n'
        f'          <h1 id="main-content" tabindex="-1">{html.escape(config.title, quote=False)}</h1>\n'
        f"          <p>{html.escape(config.subtitle, quote=False)}</p>\n"
        "        </div>\n"
        "      </div>\n"
        "    </section>\n\n"
        '    <section class="telemetry-band" aria-labelledby="blog-dispatch-heading">\n'
        '      <div class="container stack-md">\n'
        '        <div class="flex-row-between">\n'
        "          <div>\n"
        '            <h2 id="blog-dispatch-heading">Latest dispatches</h2>\n'
        f'            <p class="table-caption-meta" id="blog-filter-count" aria-live="polite">Showing all {len(posts)} {noun}</p>\n'
        "          </div>\n"
        '          <div class="blog-filter-bar" role="group" aria-label="Filter field notes by topic">\n'
        + "\n".join(filter_btns)
        + "\n          </div>\n"
        "        </div>\n\n"
        '        <div class="blog-grid">\n'
        + "\n\n".join(cards)
        + "\n        </div>"
        + takeaway
        + "\n      </div>\n"
        "    </section>\n"
        "  </main>\n\n"
        f"{footer_html}\n"
        "</body>\n</html>\n"
    )


def render_atom_feed(config: BlogConfig, posts: list[Post]) -> str:
    """Render a valid RFC 4287 Atom 1.0 feed using ``xml.etree.ElementTree``."""
    ns = "http://www.w3.org/2005/Atom"
    ET.register_namespace("", ns)
    feed = ET.Element(f"{{{ns}}}feed")
    ET.SubElement(feed, f"{{{ns}}}title").text = config.feed_title
    ET.SubElement(feed, f"{{{ns}}}subtitle").text = config.feed_subtitle
    ET.SubElement(feed, f"{{{ns}}}id").text = config.feed_id
    ET.SubElement(feed, f"{{{ns}}}link", {"href": config.feed_id, "rel": "self"})
    ET.SubElement(feed, f"{{{ns}}}link", {"href": f"{config.base_url}{config.blog_path}"})
    latest = posts[0].date if posts else datetime.now(timezone.utc).strftime("%Y-%m-%d")
    ET.SubElement(feed, f"{{{ns}}}updated").text = f"{latest}T00:00:00Z"
    for post in posts:
        url = f"{config.base_url}{config.blog_path}{post.slug}/"
        entry = ET.SubElement(feed, f"{{{ns}}}entry")
        ET.SubElement(entry, f"{{{ns}}}title").text = post.title
        ET.SubElement(entry, f"{{{ns}}}id").text = url
        ET.SubElement(entry, f"{{{ns}}}link", {"href": url})
        ET.SubElement(entry, f"{{{ns}}}updated").text = f"{post.date}T00:00:00Z"
        ET.SubElement(entry, f"{{{ns}}}published").text = f"{post.date}T00:00:00Z"
        author = ET.SubElement(entry, f"{{{ns}}}author")
        ET.SubElement(author, f"{{{ns}}}name").text = post.author
        ET.SubElement(entry, f"{{{ns}}}summary").text = post.card_excerpt
        for tag in post.tags:
            ET.SubElement(entry, f"{{{ns}}}category", {"term": tag})
    ET.indent(feed, space="  ")
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(feed, encoding="unicode") + "\n"


def render_posts_json(config: BlogConfig, posts: list[Post]) -> str:
    """Render deterministic machine-readable ``posts.json`` manifest."""
    payload = {
        "schema_version": "1.0.0",
        "title": config.title,
        "count": len(posts),
        "posts": [
            {
                "slug": p.slug,
                "title": p.title,
                "date": p.date,
                "author": p.author,
                "badge": p.badge,
                "tags": list(p.tags),
                "read_time": p.read_time,
                "featured": p.featured,
                "era_lock": p.era_lock,
                "immortal_relic": p.immortal_relic,
                "historical_freeze": p.historical_freeze,
                "url": f"{config.blog_path}{p.slug}/",
                "excerpt": p.card_excerpt,
                "cover": {
                    "dark": p.cover.dark,
                    "light": p.cover.light,
                    "xray_native": p.cover.xray_native,
                },
                "stats": [{"figure": s.figure, "label": s.label, "sub": s.sub} for s in p.stats],
            }
            for p in posts
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
