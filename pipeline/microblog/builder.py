# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Site builder and byte-for-byte ``--check`` verifier for ``pipeline.microblog``."""

from __future__ import annotations

from pathlib import Path

from .config import load_config, load_posts
from .markdown import render_markdown
from .templates import render_atom_feed, render_index_page, render_post_page, render_posts_json


def build_site(config_path: Path, *, check: bool = False) -> tuple[int, list[str]]:
    """Build all blog artifacts or verify byte-for-byte parity when ``check=True``."""
    config = load_config(config_path)
    posts = load_posts(config)
    nav_template = config.nav_partial.read_text(encoding="utf-8")
    footer_template = config.footer_partial.read_text(encoding="utf-8")

    outputs: dict[Path, str] = {}
    for post in posts:
        body_html, toc = render_markdown(post.body, config.includes_dir)
        page_html = render_post_page(config, post, body_html, toc, nav_template, footer_template)
        outputs[config.output_dir / post.slug / "index.html"] = page_html

    outputs[config.output_dir / "index.html"] = render_index_page(
        config, posts, nav_template, footer_template
    )
    outputs[config.output_dir / config.feed_filename] = render_atom_feed(config, posts)
    outputs[config.output_dir / config.manifest_filename] = render_posts_json(config, posts)

    drifted: list[str] = []
    for target, expected in sorted(outputs.items()):
        actual = target.read_text(encoding="utf-8") if target.is_file() else None
        if actual == expected:
            continue
        drifted.append(str(target))
        if not check:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(expected, encoding="utf-8")

    if check and drifted:
        return 1, drifted
    return 0, drifted
