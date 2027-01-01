# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic unit and integration tests for ``pipeline.microblog``."""

from __future__ import annotations

import hashlib
import json
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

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


_ASSET_REF_RE = re.compile(r"""(?:href|src)=["']([^"']+)["']""")
_ASSET_VER_NORM_RE = re.compile(
    r"(\.(?:css|js)\?v=)\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?"
)

# Deterministic SHA-256 baselines for historically frozen posts (cache-bust ?v=<semver> normalized).
_FROZEN_POST_SHA256_BASELINES: dict[str, str] = {
    "fleet-five-days-five-machines": "20aa47d25e7257066f5ebf7017f57308657cd0b40a95ed0b37af288630f8b64f",
    "guardrails-said-no-274-times": "8da7f981dc2b7f2940282489c938293ecad9c61c52c796c40178de6de3262b39",
    "steering-1164-agent-hours": "cdb7e63c493ea348ffefda04ad2254fc81935e3394e0af1fb238a840b65f6173",
    "immortal-4-77b-fleet-qa": "6e25da0183fe059f2eb49776128f7775b74a45858210292b8ca3eda8ee45bdfa",
    "agyis-v2-0-ga": "8a7a0af08e11b6c46be68009eda220cd71a15b881ebc51ab2a610c7f55c1daa9",
    "antigravity-quota-telemetry-benchmark": "98816693a4d0309e2e08e90eaca640638f3a8951a2d4e459eb99214c578a459c",
    "nextjs-production-rescue": "9a30958cae296dca94d9dc5934509051d4c6526b49ba483cbd8c00a03c2d2f63",
    "project-immortal-cleanroom-re": "58b8b6f843f41a0157b4ad22b830d8decf1dc1f9f82b02ab6ee1e38690982406",
    "regent-990m-field-study": "92bef4f2df4379798b527ed3137127e627439c0064f190ff5676b029975fcd08",
    "regent-v2-1-field-note": "908e73a25675b3fb353f9b28f9e5727ad2f76829185fffb7cdac3ecddeb9ec2c",
    "self-rehab-v1-to-v2": "cf79372947de32f3df2e9acf5afe9d76c36aef2619b71f4eeef5e383c034d734",
}


def _normalized_post_sha256(html_text: str) -> str:
    """Hash rendered HTML with LF newlines and normalized `?v=<semver>` cache-busters."""
    normalized = _ASSET_VER_NORM_RE.sub(r"\g<1>VERSION", html_text.replace("\r\n", "\n"))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _assert_valid_html_and_relative_links(tc: unittest.TestCase, html_path: Path, html_text: str) -> None:
    """Assert basic structural HTML validity and that every local relative href/src resolves."""
    tc.assertTrue(html_text.lstrip().startswith("<!DOCTYPE html>"), f"{html_path} missing DOCTYPE")
    tc.assertIn("<html", html_text, f"{html_path} missing <html>")
    tc.assertIn("</html>", html_text, f"{html_path} missing </html>")
    tc.assertIn("<main", html_text, f"{html_path} missing <main>")
    for raw_ref in _ASSET_REF_RE.findall(html_text):
        if raw_ref.startswith(("http://", "https://", "mailto:", "data:", "#")):
            continue
        clean = raw_ref.split("#", 1)[0].split("?", 1)[0]
        if not clean:
            continue
        target = (html_path.parent / clean).resolve()
        tc.assertTrue(target.exists(), f"{html_path} has broken relative link/asset: {raw_ref}")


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
        self.assertGreater(len(entries), 0)

        manifest = json.loads((cfg.output_dir / cfg.manifest_filename).read_text(encoding="utf-8"))
        posts = manifest["posts"]
        self.assertEqual(manifest["count"], len(posts))
        self.assertEqual(len(entries), len(posts))

        entry_ids = {e.findtext("a:id", default="", namespaces=ns) for e in entries}
        dates = [p["date"] for p in posts]
        self.assertEqual(dates, sorted(dates, reverse=True))
        self.assertTrue(all(dates))

        index_path = cfg.output_dir / "index.html"
        index_html = index_path.read_text(encoding="utf-8")
        _assert_valid_html_and_relative_links(self, index_path, index_html)
        self.assertIn("application/atom+xml", index_html)
        self.assertIn("data-filter=", index_html)

        posts_dir = cfg.output_dir / "posts"
        source_meta_by_slug: dict[str, dict] = {}
        for md_path in sorted(posts_dir.glob("*.md")):
            meta, _ = parse_frontmatter(md_path.read_text(encoding="utf-8"), md_path)
            source_meta_by_slug[str(meta["slug"])] = meta

        for post in posts:
            slug = str(post["slug"])
            expected_id = f"{cfg.base_url.rstrip('/')}{cfg.blog_path}{slug}/"
            self.assertIn(expected_id, entry_ids)

            post_path = cfg.output_dir / slug / "index.html"
            self.assertTrue(post_path.is_file(), f"Missing rendered post HTML: {post_path}")
            post_html = post_path.read_text(encoding="utf-8")
            _assert_valid_html_and_relative_links(self, post_path, post_html)

            is_frozen = bool(source_meta_by_slug.get(slug, {}).get("historical_freeze"))
            if is_frozen:
                self.assertIn('data-historical-freeze="true"', post_html, f"Frozen post {slug} missing freeze marker")
                if slug in _FROZEN_POST_SHA256_BASELINES:
                    actual_sha = _normalized_post_sha256(post_html)
                    self.assertEqual(
                        actual_sha,
                        _FROZEN_POST_SHA256_BASELINES[slug],
                        f"Frozen historical post {slug} mutated (sha256 mismatch)",
                    )
            else:
                self.assertNotIn('data-historical-freeze="true"', post_html, f"Live post {slug} unexpectedly frozen")

        # Every pinned baseline must still exist as a frozen post.
        for frozen_slug in _FROZEN_POST_SHA256_BASELINES:
            self.assertIn(frozen_slug, source_meta_by_slug)
            self.assertTrue(bool(source_meta_by_slug[frozen_slug].get("historical_freeze")))


if __name__ == "__main__":
    unittest.main()
