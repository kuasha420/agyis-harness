# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Pure-stdlib Markdown and editorial directive renderer."""

from __future__ import annotations

import html
import re
from pathlib import Path

_ATTR_RE = re.compile(r'([A-Za-z_][A-Za-z0-9_-]*)=(?:"([^"]*)"|\'([^\']*)\')')
_HEADING_ID_RE = re.compile(r"^(.*?)\s*\{#([A-Za-z0-9_-]+)\}\s*$")
_ROW_CLASS_RE = re.compile(r"\s*\{\.([A-Za-z0-9_-]+)\}\s*$")
_PARA_CLASS_RE = re.compile(r"^\{\.([A-Za-z0-9_-]+)\}\s+(.*)$")
_CAPTION_RE = re.compile(r"^caption(?:\[id=([A-Za-z0-9_-]+)\])?:\s*(.*)$")
_CODE_SPAN_RE = re.compile(r"`[^`]+`")
_TOKEN_RE = re.compile(
    r"(\*\*[^*]+\*\*|\*[^*\n]+\*|\[[^\]]+\]\([^)]+\)|<[^>]+>|&[A-Za-z0-9#]+;)"
)
_EXT_SVG = (
    '<svg class="ext-mark" width="12" height="12" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="2.2" stroke-linecap="round" '
    'stroke-linejoin="round" aria-hidden="true">'
    '<path d="M7 17 17 7"/><path d="M7 7h10v10"/></svg>'
)


def _slugify(text: str) -> str:
    plain = re.sub(r"<[^>]+>", "", text)
    plain = re.sub(r"[^a-zA-Z0-9]+", "-", plain.lower()).strip("-")
    return plain or "section"


def _parse_attrs(raw: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for match in _ATTR_RE.finditer(raw):
        attrs[match.group(1)] = match.group(2) if match.group(2) is not None else match.group(3)
    return attrs


def _render_inline_tokens(text: str) -> str:
    """Render inline Markdown tokens assuming backtick code spans are already protected."""
    out: list[str] = []
    pos = 0
    for match in _TOKEN_RE.finditer(text):
        out.append(html.escape(text[pos : match.start()], quote=False))
        tok = match.group(0)
        if tok.startswith("**") and tok.endswith("**"):
            out.append(f"<strong>{_render_inline_tokens(tok[2:-2])}</strong>")
        elif tok.startswith("*") and tok.endswith("*"):
            out.append(f"<em>{_render_inline_tokens(tok[1:-1])}</em>")
        elif tok.startswith("["):
            split = tok.index("](")
            label, url = tok[1:split], tok[split + 2 : -1]
            esc_url = html.escape(url, quote=True)
            if url.startswith(("http://", "https://")):
                out.append(
                    f'<a href="{esc_url}" target="_blank" rel="noopener noreferrer">'
                    f"{_render_inline_tokens(label)}{_EXT_SVG}</a>"
                )
            else:
                out.append(f'<a href="{esc_url}">{_render_inline_tokens(label)}</a>')
        else:
            out.append(tok)
        pos = match.end()
    out.append(html.escape(text[pos:], quote=False))
    return "".join(out)


def render_inline(text: str) -> str:
    """Render inline Markdown while protecting code spans and safe inline HTML/entities."""
    code_spans: list[str] = []

    def _stash_code(match: re.Match[str]) -> str:
        idx = len(code_spans)
        code_spans.append(f"<code>{html.escape(match.group(0)[1:-1], quote=False)}</code>")
        return f"\x00CODE{idx}\x00"

    protected = _CODE_SPAN_RE.sub(_stash_code, text)
    rendered = _render_inline_tokens(protected)
    for idx, code_html in enumerate(code_spans):
        rendered = rendered.replace(f"\x00CODE{idx}\x00", code_html)
    return rendered


def _split_table_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _render_table(
    lines: list[str],
    caption: tuple[str, str] | None,
    meta_note: str | None,
) -> str:
    headers = _split_table_row(lines[0])
    aligns = _split_table_row(lines[1])
    num_cols = [cell.endswith(":") and not cell.startswith(":") for cell in aligns]
    cap_id, cap_text = caption if caption else ("", "")
    region_attr = f' aria-labelledby="{html.escape(cap_id, quote=True)}"' if cap_id else ""
    parts = [
        f'<div class="table-wrapper" tabindex="0" role="region"{region_attr}>',
        '  <table class="data-table article-data-table">',
    ]
    if cap_text:
        id_attr = f' id="{html.escape(cap_id, quote=True)}"' if cap_id else ""
        parts.append(f"    <caption{id_attr}>{render_inline(cap_text)}</caption>")
    parts.append("    <thead>\n      <tr>")
    for idx, head in enumerate(headers):
        cls = ' class="num"' if idx < len(num_cols) and num_cols[idx] else ""
        parts.append(f'        <th scope="col"{cls}>{render_inline(head)}</th>')
    parts.append("      </tr>\n    </thead>\n    <tbody>")
    for row_line in lines[2:]:
        row_cls = ""
        cls_match = _ROW_CLASS_RE.search(row_line)
        if cls_match:
            row_cls = f' class="{html.escape(cls_match.group(1), quote=True)}"'
            row_line = row_line[: cls_match.start()]
        cells = _split_table_row(row_line)
        parts.append(f"      <tr{row_cls}>")
        for idx, cell in enumerate(cells):
            cls = ' class="num"' if idx < len(num_cols) and num_cols[idx] else ""
            parts.append(f"        <td{cls}>{render_inline(cell)}</td>")
        parts.append("      </tr>")
    parts.append("    </tbody>\n  </table>\n</div>")
    if meta_note:
        parts.append(f'<p class="table-caption-meta">{render_inline(meta_note)}</p>')
    return "\n".join(parts)


def _render_compare(style: str, attrs: dict[str, str], body_lines: list[str]) -> str:
    aria = attrs.get("aria-label", "")
    aria_attr = f' aria-label="{html.escape(aria, quote=True)}"' if aria else ""
    panels: list[list[str]] = [[]]
    for line in body_lines:
        if line.strip() == "---":
            panels.append([])
        else:
            panels[-1].append(line)
    parts = [f'<div class="article-compare-grid"{aria_attr}>']
    for idx, panel in enumerate(p for p in panels if any(ln.strip() for ln in p)):
        heading = ""
        rest: list[str] = []
        for ln in panel:
            if not heading and ln.strip().startswith("### "):
                heading = ln.strip()[4:].strip()
            else:
                rest.append(ln)
        if style == "duo":
            parts.append('  <div class="crew-duo-card">')
        else:
            variant = "locked" if idx == 0 else "clean"
            parts.append(f'  <div class="quarantine-box quarantine-box--{variant}">')
        if heading:
            parts.append(f"    <h3>{render_inline(heading)}</h3>")
        inner_html, _ = _render_blocks(rest, None, allow_sections=False)
        for ln in inner_html.splitlines():
            parts.append(f"    {ln}")
        parts.append("  </div>")
    parts.append("</div>")
    return "\n".join(parts)


def _render_figure(header: str, attrs: dict[str, str], body_lines: list[str]) -> str:
    flags = set(header.split())
    caption = attrs.get("caption", "") or " ".join(ln.strip() for ln in body_lines if ln.strip())
    is_dual = "dual" in flags or (attrs.get("dark") and attrs.get("light"))
    is_xray_native = "xray-native" in flags
    width = html.escape(attrs.get("width", "1344"), quote=True)
    height = html.escape(attrs.get("height", "756"), quote=True)
    loading = html.escape(attrs.get("loading", "lazy"), quote=True)
    if is_dual:
        dark = html.escape(attrs.get("dark", ""), quote=True)
        light = html.escape(attrs.get("light", ""), quote=True)
        dark_fb = html.escape(attrs.get("dark_fallback", attrs.get("dark", "")), quote=True)
        light_fb = html.escape(attrs.get("light_fallback", attrs.get("light", "")), quote=True)
        alt_d = html.escape(attrs.get("alt_dark", attrs.get("alt", "")), quote=True)
        alt_l = html.escape(attrs.get("alt_light", attrs.get("alt", "")), quote=True)
        cls_attr = ' class="xray-art-native" data-no-era-filter' if is_xray_native else ' class="article-hero-media"'
        out = [
            f"<figure{cls_attr}>",
            '  <picture class="polarity-dark">',
            f'    <source srcset="{dark}" type="image/webp">',
            f'    <img src="{dark_fb}" alt="{alt_d}" width="{width}" height="{height}" loading="{loading}">',
            "  </picture>",
            '  <picture class="polarity-light">',
            f'    <source srcset="{light}" type="image/webp">',
            f'    <img src="{light_fb}" alt="{alt_l}" width="{width}" height="{height}" loading="{loading}">',
            "  </picture>",
        ]
    else:
        src = html.escape(attrs.get("src", ""), quote=True)
        alt = html.escape(attrs.get("alt", ""), quote=True)
        out = [
            '<figure class="article-hero-media">',
            f'  <img src="{src}" alt="{alt}" width="{width}" height="{height}" loading="{loading}">',
        ]
    if caption:
        out.append(f"  <figcaption>{render_inline(caption)}</figcaption>")
    out.append("</figure>")
    return "\n".join(out)


def _render_phases(attrs: dict[str, str], body_lines: list[str]) -> str:
    aria = attrs.get("aria-label", "")
    aria_attr = f' aria-label="{html.escape(aria, quote=True)}"' if aria else ""
    cards: list[list[str]] = [[]]
    for line in body_lines:
        if line.strip() == "---":
            cards.append([])
        elif line.strip():
            cards[-1].append(line.strip())
    parts = [f'<div class="endurance-phase-strip"{aria_attr}>']
    for card in (c for c in cards if c):
        kicker = card[0] if len(card) >= 1 else ""
        title = card[1] if len(card) >= 2 else ""
        desc = " ".join(card[2:]) if len(card) >= 3 else ""
        parts.append('  <div class="endurance-phase-card">')
        if kicker:
            parts.append(f'    <span class="endurance-phase-kicker">{render_inline(kicker)}</span>')
        if title:
            parts.append(f"    <strong>{render_inline(title)}</strong>")
        if desc:
            parts.append(f"    <span>{render_inline(desc)}</span>")
        parts.append("  </div>")
    parts.append("</div>")
    return "\n".join(parts)


def _render_svg_include(attrs: dict[str, str], includes_dir: Path | None) -> str:
    rel_path = attrs.get("path", "")
    if not rel_path or includes_dir is None:
        raise ValueError(f"svg-include missing valid path: {rel_path!r}")
    target = (includes_dir.parent / rel_path).resolve()
    if not target.is_file():
        target = (includes_dir / Path(rel_path).name).resolve()
    if not target.is_file():
        raise FileNotFoundError(f"SVG include not found: {rel_path}")
    fig_cls = html.escape(attrs.get("class", "burn-curve-figure"), quote=True)
    svg = target.read_text(encoding="utf-8").strip()
    caption = attrs.get("caption", "")
    out = [f'<figure class="{fig_cls}">', svg]
    if caption:
        out.append(f"  <figcaption>{render_inline(caption)}</figcaption>")
    out.append("</figure>")
    return "\n".join(out)


def _render_directive(
    header: str,
    body_lines: list[str],
    includes_dir: Path | None,
) -> str:
    parts = header.split(None, 1)
    name = parts[0] if parts else ""
    rest = parts[1] if len(parts) > 1 else ""
    attrs = _parse_attrs(rest)
    if name == "notice":
        aria = attrs.get("aria-label", "")
        aria_attr = f' aria-label="{html.escape(aria, quote=True)}"' if aria else ""
        inner, _ = _render_blocks(body_lines, includes_dir, allow_sections=False)
        return f'<div class="article-notice" role="note"{aria_attr}>\n{inner}\n</div>'
    if name == "compare":
        return _render_compare(attrs.get("style", "quarantine"), attrs, body_lines)
    if name == "figure":
        return _render_figure(rest, attrs, body_lines)
    if name == "phases":
        return _render_phases(attrs, body_lines)
    if name == "svg-include":
        return _render_svg_include(attrs, includes_dir)
    if name == "trademark":
        text = " ".join(ln.strip() for ln in body_lines if ln.strip())
        return f'<p class="article-trademark-note">{render_inline(text)}</p>'
    if name == "takeaway":
        stat = attrs.get("stat", "")
        text = " ".join(ln.strip() for ln in body_lines if ln.strip())
        stat_html = f'<span class="story-takeaway-stat">{render_inline(stat)}</span>\n' if stat else ""
        return f'<div class="story-takeaway">\n{stat_html}<span>{render_inline(text)}</span>\n</div>'
    raise ValueError(f"Unknown microblog directive: ::: {header}")


def _render_blocks(
    lines: list[str],
    includes_dir: Path | None,
    *,
    allow_sections: bool = True,
) -> tuple[str, list[tuple[str, str]]]:
    out: list[str] = []
    toc: list[tuple[str, str]] = []
    in_section = False
    i = 0
    n = len(lines)
    while i < n:
        raw = lines[i]
        stripped = raw.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith(":::"):
            header = stripped[3:].strip()
            block: list[str] = []
            i += 1
            while i < n and lines[i].strip() != ":::":
                block.append(lines[i])
                i += 1
            out.append(_render_directive(header, block, includes_dir))
            i += 1
            continue
        if stripped.startswith("```"):
            code_lines: list[str] = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            out.append(f'<pre class="regent-code-panel"><code>{html.escape(chr(10).join(code_lines), quote=False)}</code></pre>')
            i += 1
            continue
        if stripped.startswith("## ") and allow_sections:
            if in_section:
                out.append("</section>")
            heading_raw = stripped[3:].strip()
            m_id = _HEADING_ID_RE.match(heading_raw)
            title, sec_id = (m_id.group(1).strip(), m_id.group(2)) if m_id else (heading_raw, _slugify(heading_raw))
            toc.append((sec_id, re.sub(r"<[^>]+>", "", title)))
            out.append(f'<section id="{sec_id}" aria-labelledby="{sec_id}-heading">')
            out.append(f'  <h2 id="{sec_id}-heading">{render_inline(title)}</h2>')
            in_section = True
            i += 1
            continue
        if stripped.startswith("### "):
            out.append(f"<h3>{render_inline(stripped[4:].strip())}</h3>")
            i += 1
            continue
        if stripped.startswith("> "):
            q_lines: list[str] = []
            while i < n and lines[i].strip().startswith(">"):
                q_lines.append(lines[i].strip().lstrip(">").strip())
                i += 1
            out.append(f'<blockquote class="article-quote">\n  <p>{render_inline(" ".join(q_lines))}</p>\n</blockquote>')
            continue
        cap_info: tuple[str, str] | None = None
        cap_match = _CAPTION_RE.match(stripped)
        if cap_match and i + 1 < n and lines[i + 1].strip().startswith("|"):
            cap_info = (cap_match.group(1) or "", cap_match.group(2))
            i += 1
            stripped = lines[i].strip()
        if stripped.startswith("|") and i + 1 < n and lines[i + 1].strip().startswith("|") and "---" in lines[i + 1]:
            t_lines: list[str] = []
            while i < n and lines[i].strip().startswith("|"):
                t_lines.append(lines[i])
                i += 1
            meta_note: str | None = None
            if i < n and lines[i].strip().startswith("meta:"):
                meta_note = lines[i].strip()[5:].strip()
                i += 1
            out.append(_render_table(t_lines, cap_info, meta_note))
            continue
        if re.match(r"^(?:[-*])\s+", stripped):
            items: list[str] = []
            while i < n and re.match(r"^(?:[-*])\s+", lines[i].strip()):
                items.append(re.sub(r"^(?:[-*])\s+", "", lines[i].strip()))
                i += 1
            lis = "\n".join(f"  <li>{render_inline(it)}</li>" for it in items)
            out.append(f"<ul>\n{lis}\n</ul>")
            continue
        if re.match(r"^\d+\.\s+", stripped):
            items = []
            while i < n and re.match(r"^\d+\.\s+", lines[i].strip()):
                items.append(re.sub(r"^\d+\.\s+", "", lines[i].strip()))
                i += 1
            lis = "\n".join(f"  <li>{render_inline(it)}</li>" for it in items)
            out.append(f"<ol>\n{lis}\n</ol>")
            continue
        para_lines: list[str] = []
        while (
            i < n
            and lines[i].strip()
            and not lines[i].strip().startswith((":::", "```", "## ", "### ", "> ", "|", "caption:", "caption["))
            and not re.match(r"^(?:[-*]|\d+\.)\s+", lines[i].strip())
        ):
            para_lines.append(lines[i].strip())
            i += 1
        para_text = " ".join(para_lines)
        p_cls_match = _PARA_CLASS_RE.match(para_text)
        if p_cls_match:
            out.append(f'<p class="{html.escape(p_cls_match.group(1), quote=True)}">{render_inline(p_cls_match.group(2))}</p>')
        else:
            out.append(f"<p>{render_inline(para_text)}</p>")
    if in_section:
        out.append("</section>")
    return "\n".join(out), toc


def render_markdown(text: str, includes_dir: Path | None = None) -> tuple[str, list[tuple[str, str]]]:
    """Render Markdown + editorial directives into ``(body_html, toc_items)``."""
    return _render_blocks(text.splitlines(), includes_dir, allow_sections=True)
