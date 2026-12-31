# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit and integration tests for ``pipeline.microblog``."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pipeline.microblog import build_site, load_config, parse_frontmatter, render_markdown
from pipeline.microblog.config import compute_read_time

BLOG_CONFIG = REPO_ROOT / "website" / "blog" / "blog.toml"


class TestMicroblogDirectives(unittest.TestCase):
    """Verify Markdown + editorial directive rendering contracts."""

    def test_frontmatter_and_auto_read_time(self) -> None:
        raw = '+++\nslug = "demo"\ntitle = "Demo"\ndate = "2026-12-30"\n+++\n\nHello world.\n'
        meta, body = parse_frontmatter(raw, Path("demo.md"))
        self.assertEqual(meta["slug"], "demo")
        self.assertEqual(body.strip(), "Hello world.")
        self.assertEqual(compute_read_time("word " * 440), "2 min read")
        with self.assertRaises(ValueError):
            parse_frontmatter("# No frontmatter\n", Path("bad.md"))

    def test_all_editorial_directives_and_tables(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            inc_dir = Path(tmp) / "includes"
            inc_dir.mkdir()
            (inc_dir / "chart.svg").write_text(
                '<svg class="chart-svg"><rect width="10" height="10"/></svg>\n',
                encoding="utf-8",
            )
            md = """
:::notice aria-label="Test note"
**Notice:** Important detail.
:::

## Alpha Section {#alpha}

> Quoted engineering truth.

```sh
echo "hi <world>"
```

:::compare style="quarantine" aria-label="Before and after"
### Before
- Slow query
---
### After
- Fast query
:::

:::compare style="duo" aria-label="Duo compare"
### Left
Left card.
---
### Right
Right card.
:::

:::figure dual xray-native dark="d.webp" light="l.webp" alt_dark="Dark" alt_light="Light"
Dual caption text.
:::

:::figure src="single.webp" alt="Single"
Single caption.
:::

:::phases aria-label="Phases"
PHASE 1
Build
Ship code.
---
PHASE 2
Verify
Run tests.
:::

:::svg-include path="includes/chart.svg" caption="Bar chart"
:::

caption[id=tbl-cap]: Sample metrics
| Name | Count |
| --- | ---: |
| Item A | 10 |
| Child A | 4 | {.is-child}
| Total | 14 | {.is-subtotal}
meta: Footnote *details*.

{.mono-status} Status line.

:::trademark
Trademark note.
:::

:::takeaway stat="Proof"
Takeaway line.
:::
"""
            html_out, toc = render_markdown(md, inc_dir)
            self.assertEqual(toc, [("alpha", "Alpha Section")])
            self.assertIn('<div class="article-notice" role="note" aria-label="Test note">', html_out)
            self.assertIn('<section id="alpha" aria-labelledby="alpha-heading">', html_out)
            self.assertIn('<h2 id="alpha-heading">Alpha Section</h2>', html_out)
            self.assertIn('<blockquote class="article-quote">', html_out)
            self.assertIn('<pre class="regent-code-panel"><code>echo "hi &lt;world&gt;"</code></pre>', html_out)
            self.assertIn("quarantine-box quarantine-box--locked", html_out)
            self.assertIn("quarantine-box quarantine-box--clean", html_out)
            self.assertIn("crew-duo-card", html_out)
            self.assertIn('<figure class="xray-art-native" data-no-era-filter>', html_out)
            self.assertIn('<figure class="article-hero-media">', html_out)
            self.assertIn("endurance-phase-strip", html_out)
            self.assertIn("endurance-phase-card", html_out)
            self.assertIn('<svg class="chart-svg"><rect width="10" height="10"/></svg>', html_out)
            self.assertIn('<th scope="col" class="num">Count</th>', html_out)
            self.assertIn('<tr class="is-child">', html_out)
            self.assertIn('<tr class="is-subtotal">', html_out)
            self.assertIn('<p class="table-caption-meta">Footnote <em>details</em>.</p>', html_out)
            self.assertIn('<p class="mono-status">Status line.</p>', html_out)
            self.assertIn('<p class="article-trademark-note">Trademark note.</p>', html_out)
            self.assertIn('<div class="story-takeaway">', html_out)

    def test_unknown_directive_raises(self) -> None:
        with self.assertRaises(ValueError):
            render_markdown(":::bogus\ncontent\n:::\n")

    def test_inline_code_span_with_asterisk_inside_bold(self) -> None:
        html_out, _ = render_markdown("**Reliable `fleet_*` control plane:** zero stray stars.\n")
        self.assertIn("<strong>Reliable <code>fleet_*</code> control plane:</strong> zero stray stars.", html_out)
        self.assertNotIn("* Reliable", html_out)
        self.assertNotIn("plane:**", html_out)


class TestMicroblogBuildAndCheck(unittest.TestCase):
    """Verify full static site build, Atom XML, posts.json, era locks, and --check drift."""

    def test_hermetic_reusable_site_and_drift_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            partials = root / "_partials"
            blog = root / "blog"
            posts = blog / "posts"
            (blog / "includes").mkdir(parents=True)
            partials.mkdir()
            posts.mkdir()
            (partials / "nav.html").write_text(
                '<nav data-logo="{{logo}}" data-root="{{root}}">{{site_name}}</nav>\n',
                encoding="utf-8",
            )
            (partials / "footer.html").write_text(
                '<footer data-ver="{{version}}">{{era_switcher}}</footer>\n',
                encoding="utf-8",
            )
            (blog / "blog.toml").write_text(
                """
[site]
title = "Notes"
site_name = "CustomSite"
base_url = "https://example.org"
blog_path = "/blog/"
default_author = "Tester"
default_version = "9.9.9"

[filters]
tags = ["Release", "Field Study"]

[eras.none]
logo = "logo-default.svg"
era_switcher = true

[eras.xray]
body_class = "xray-theme-lock"
logo = "logo-xray.svg"
era_switcher = false
""",
                encoding="utf-8",
            )
            (posts / "alpha.md").write_text(
                """+++
slug = "alpha"
title = "Alpha Release"
date = "2026-12-30"
badge = "Release"
tags = ["Release"]
featured = true
era_lock = "xray"
immortal_relic = true
historical_freeze = true
lead = "Lead copy."
description = "Desc."

[cover]
dark = "a.webp"
light = "a-light.webp"
alt_dark = "Dark"
alt_light = "Light"
xray_native = true

[[stats]]
figure = "42"
label = "Answers"
+++

## Intro {#intro}

Body text here.
""",
                encoding="utf-8",
            )
            cfg = blog / "blog.toml"
            rc, updated = build_site(cfg, check=False)
            self.assertEqual(rc, 0)
            self.assertEqual(len(updated), 4)

            post_html = (blog / "alpha" / "index.html").read_text(encoding="utf-8")
            self.assertIn("CustomSite", post_html)
            self.assertIn('data-logo="logo-xray.svg"', post_html)
            self.assertIn('data-historical-freeze="true"', post_html)
            self.assertIn('data-immortal-relic="on"', post_html)
            self.assertNotIn("footer-era-preview", post_html)
            self.assertIn('type="application/atom+xml"', post_html)

            rc_check, drifted = build_site(cfg, check=True)
            self.assertEqual(rc_check, 0)
            self.assertEqual(drifted, [])

            # Introduce drift and confirm --check fails.
            (blog / "posts.json").write_text("{}\n", encoding="utf-8")
            rc_fail, drifted_fail = build_site(cfg, check=True)
            self.assertEqual(rc_fail, 1)
            self.assertTrue(any(p.endswith("posts.json") for p in drifted_fail))

    def test_real_blog_parity_and_historical_integrity(self) -> None:
        rc, drifted = build_site(BLOG_CONFIG, check=True)
        self.assertEqual(rc, 0, f"Drifted artifacts: {drifted}")
        self.assertEqual(drifted, [])

        cfg = load_config(BLOG_CONFIG)
        feed_xml = (cfg.output_dir / cfg.feed_filename).read_text(encoding="utf-8")
        tree = ET.fromstring(feed_xml)
        ns = {"a": "http://www.w3.org/2005/Atom"}
        entries = tree.findall("a:entry", ns)
        self.assertEqual(len(entries), 12)

        manifest = json.loads((cfg.output_dir / cfg.manifest_filename).read_text(encoding="utf-8"))
        self.assertEqual(manifest["count"], 12)
        slugs = [p["slug"] for p in manifest["posts"]]
        self.assertIn("immortal-4-77b-fleet-qa", slugs)
        entry_ids = [e.findtext("a:id", default="", namespaces=ns) for e in entries]
        self.assertIn(
            "https://kuasha420.github.io/agyis-harness/blog/immortal-4-77b-fleet-qa/",
            entry_ids,
        )
        dates = [p["date"] for p in manifest["posts"]]
        self.assertEqual(dates, sorted(dates, reverse=True))
        self.assertTrue(all(d for d in dates))

        index_html = (cfg.output_dir / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-filter="Field Study"', index_html)
        self.assertIn("application/atom+xml", index_html)

        v20 = (cfg.output_dir / "agyis-v2-0-ga" / "index.html").read_text(encoding="utf-8")
        self.assertIn("3,069", v20)
        self.assertIn("176 modules", v20)
        self.assertIn("Orbital Aegis", v20)
        self.assertIn('data-historical-freeze="true"', v20)

        v21 = (cfg.output_dir / "regent-v2-1-field-note" / "index.html").read_text(encoding="utf-8")
        self.assertIn("3,222", v21)
        self.assertIn("208 modules", v21)
        self.assertIn('data-historical-freeze="true"', v21)

        study = (cfg.output_dir / "regent-990m-field-study" / "index.html").read_text(encoding="utf-8")
        self.assertIn("3,292", study)
        self.assertIn("burn-curve-svg", study)
        self.assertIn("Standby Relic", study)
        self.assertIn('data-historical-freeze="true"', study)

        immortal = (cfg.output_dir / "project-immortal-cleanroom-re" / "index.html").read_text(encoding="utf-8")
        self.assertIn("Cleanroom RE &amp; 26 Commands", immortal)

        xray = (cfg.output_dir / "xray-v2-2-field-note" / "index.html").read_text(encoding="utf-8")
        self.assertIn("Windows 11", xray)
        self.assertIn("22.66 ms", xray)
        self.assertIn("9 <code>fleet_*</code> MCP tools", xray)
        self.assertNotIn('data-historical-freeze="true"', xray)

        immortal_post = (cfg.output_dir / "immortal-4-77b-fleet-qa" / "index.html").read_text(encoding="utf-8")
        self.assertIn("xray-theme-lock", immortal_post)
        self.assertIn('data-historical-freeze="true"', immortal_post)
        self.assertIn("4.77B", immortal_post)
        self.assertIn("immortal-burn-svg", immortal_post)
        self.assertIn("immortal-prog-svg", immortal_post)


if __name__ == "__main__":
    unittest.main()
