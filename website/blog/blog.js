// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Arafat Zahan (@kuasha420)
// Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
// Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

function announceStatus(message) {
  const shared = window.AgyisSite && typeof window.AgyisSite.announce === "function"
    ? window.AgyisSite.announce
    : null;
  if (shared) {
    shared(message);
    return;
  }
  const el = document.getElementById("status-announcer");
  if (el) el.textContent = message;
}

function initBlogFilters() {
  const filterBar = document.querySelector(".blog-filter-bar");
  const grid = document.querySelector(".blog-grid");
  const countEl = document.getElementById("blog-filter-count");
  if (!filterBar || !grid) return;

  const buttons = Array.from(filterBar.querySelectorAll(".blog-filter-btn[data-filter]"));
  const cards = Array.from(grid.querySelectorAll(".blog-card[data-tags]"));
  if (buttons.length === 0 || cards.length === 0) return;

  function applyFilter(rawTag, { announce = false } = {}) {
    const targetTag = rawTag || "all";
    let matchedCount = 0;

    for (const card of cards) {
      const tags = (card.dataset.tags || "")
        .split(",")
        .map((t) => t.trim().toLowerCase())
        .filter(Boolean);
      const isMatch = targetTag === "all" || tags.includes(targetTag.toLowerCase());
      card.hidden = !isMatch;
      if (isMatch) matchedCount += 1;
    }

    for (const btn of buttons) {
      const isActive = (btn.dataset.filter || "all").toLowerCase() === targetTag.toLowerCase();
      btn.classList.toggle("is-active", isActive);
      btn.setAttribute("aria-pressed", String(isActive));
    }

    if (countEl) {
      const noun = matchedCount === 1 ? "field note" : "field notes";
      countEl.textContent = targetTag === "all"
        ? `Showing all ${matchedCount} ${noun}`
        : `Showing ${matchedCount} ${noun} in ${targetTag}`;
    }

    if (announce) {
      const label = targetTag === "all" ? "all topics" : targetTag;
      announceStatus(`Filtered field notes to ${label}: ${matchedCount} shown.`);
    }
  }

  filterBar.addEventListener("click", (ev) => {
    const btn = ev.target.closest(".blog-filter-btn[data-filter]");
    if (!btn) return;
    applyFilter(btn.dataset.filter || "all", { announce: true });
  });

  filterBar.addEventListener("keydown", (ev) => {
    const idx = buttons.indexOf(document.activeElement);
    if (idx < 0 || buttons.length < 2) return;
    let next = -1;
    if (ev.key === "ArrowRight") next = (idx + 1) % buttons.length;
    else if (ev.key === "ArrowLeft") next = (idx - 1 + buttons.length) % buttons.length;
    else if (ev.key === "Home") next = 0;
    else if (ev.key === "End") next = buttons.length - 1;
    if (next >= 0) {
      ev.preventDefault();
      buttons[next].focus();
      applyFilter(buttons[next].dataset.filter || "all", { announce: true });
    }
  });

  let initialTag = "all";
  try {
    const paramTag = new URLSearchParams(window.location.search).get("tag");
    if (paramTag) {
      const known = buttons.find(
        (b) => (b.dataset.filter || "").toLowerCase() === paramTag.trim().toLowerCase()
      );
      if (known) initialTag = known.dataset.filter || "all";
    }
  } catch {
    // Ignore malformed query strings.
  }

  applyFilter(initialTag, { announce: false });
}

function initArticleProgress() {
  const bar = document.querySelector(".article-progress");
  const article = document.querySelector(".article-body") || document.querySelector("main");
  if (!bar || !article) return;

  const innerFill = bar.querySelector(".article-progress-bar") || bar.firstElementChild;
  let rafId = 0;

  function update() {
    rafId = 0;
    const rect = article.getBoundingClientRect();
    const docTop = rect.top + window.scrollY;
    const totalScrollable = Math.max(1, article.offsetHeight - window.innerHeight * 0.65);
    const raw = (window.scrollY - docTop + window.innerHeight * 0.2) / totalScrollable;
    const ratio = Math.max(0, Math.min(1, raw));
    const pct = Math.round(ratio * 100);

    bar.style.setProperty("--progress", ratio.toFixed(4));
    bar.style.setProperty("--scroll-progress", ratio.toFixed(4));
    bar.style.setProperty("--article-progress", `${pct}%`);
    if (innerFill && innerFill !== bar) {
      innerFill.style.transform = `scaleX(${ratio.toFixed(4)})`;
    }
    if (bar.hasAttribute("aria-valuenow")) {
      bar.setAttribute("aria-valuenow", String(pct));
    }
  }

  function requestUpdate() {
    if (!rafId) {
      rafId = window.requestAnimationFrame(update);
    }
  }

  update();
  window.addEventListener("scroll", requestUpdate, { passive: true });
  window.addEventListener("resize", requestUpdate, { passive: true });
}

function initArticleTocHighlight() {
  const toc = document.querySelector(".article-toc");
  if (!toc) return;

  const links = Array.from(toc.querySelectorAll('a[href^="#"]'));
  if (links.length === 0) return;

  const sections = links
    .map((link) => {
      const id = link.getAttribute("href")?.slice(1) || "";
      const target = id ? document.getElementById(id) : null;
      return target ? { link, target } : null;
    })
    .filter(Boolean);

  if (sections.length === 0) return;

  function setActive(activeLink) {
    for (const item of sections) {
      const isMatch = item.link === activeLink;
      item.link.classList.toggle("is-active", isMatch);
      if (isMatch) {
        item.link.setAttribute("aria-current", "location");
      } else {
        item.link.removeAttribute("aria-current");
      }
    }
  }

  if (typeof IntersectionObserver === "function") {
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((e) => e.isIntersecting)
          .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
        if (visible.length > 0) {
          const match = sections.find((s) => s.target === visible[0].target);
          if (match) setActive(match.link);
        }
      },
      { rootMargin: "-20% 0px -65% 0px", threshold: 0 }
    );
    for (const item of sections) observer.observe(item.target);
  }

  setActive(sections[0].link);
}

function bootBlogModule() {
  initBlogFilters();
  initArticleProgress();
  initArticleTocHighlight();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", bootBlogModule, { once: true });
} else {
  bootBlogModule();
}
