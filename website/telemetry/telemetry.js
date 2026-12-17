// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Arafat Zahan (@kuasha420)
// Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
// Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

const LOCAL_BUNDLE_CACHE = new Map();
const SVG_NS = "http://www.w3.org/2000/svg";
const DRAWN_SVGS = new WeakSet();
const SVG_OBSERVERS = new WeakMap();
const TITAN_DEFAULT_LIMIT = 10;
const DRAW_DURATION_MS = 450;

const REHAB_STUDIES = {
  self: {
    summary: {
      before: "Baseline v1.2.13 before monotonic fitness and anti-synthetic ratchets.",
      after: "Public agyis-harness (Python): 47 commits, 100.0/100 fitness, 44.84 ms checkpoints.",
    },
    stats: [
      { key: "god-functions", before: "86", after: "0" },
      { key: "synthetic warnings", before: "93", after: "0" },
      { key: "cache hit", before: "86.88%", after: "94.57%" },
      { key: "mutants surviving", before: "31", after: "0" },
    ],
    commits: [
      { sha: "f30e23f", href: "https://github.com/kuasha420/agyis-harness/commit/f30e23f" },
      { sha: "5ed3ccc", href: "https://github.com/kuasha420/agyis-harness/commit/5ed3ccc" },
      { sha: "5da7a78", href: "https://github.com/kuasha420/agyis-harness/commit/5da7a78" },
      { sha: "fcbecb8", href: "https://github.com/kuasha420/agyis-harness/commit/fcbecb8" },
    ],
    privateNote: "",
  },
  rescue: {
    summary: {
      before: "Anonymized 97-commit Next.js + Prisma app with zero automated tests.",
      after: "Anonymized Next.js + Prisma app: 34 commits in 35h, 93.25% cache hit.",
    },
    stats: [
      { key: "test ratio", before: "0%", after: "43.0%" },
      { key: "Vitest tests", before: "0", after: "284" },
      { key: "mutants killed", before: "13/20", after: "20/20" },
      { key: "payment flaws", before: "6", after: "0" },
    ],
    commits: [],
    privateNote: "Anonymized private platform · 17 pre-commit blocks · 91 E2E checks · 0 high CVEs",
  },
};

function getSiteHelper(name) {
  return window.AgyisSite && typeof window.AgyisSite[name] === "function"
    ? window.AgyisSite[name]
    : null;
}

async function fetchBundle(filename) {
  const sharedFetch = getSiteHelper("fetchBundle");
  if (sharedFetch) {
    return sharedFetch(filename);
  }
  if (LOCAL_BUNDLE_CACHE.has(filename)) {
    return LOCAL_BUNDLE_CACHE.get(filename);
  }
  const rawRoot = document.body?.dataset?.dataRoot || "../data/";
  const dataRoot = rawRoot.endsWith("/") ? rawRoot : `${rawRoot}/`;
  const url = new URL(`${dataRoot}${filename}`, document.baseURI);
  const response = await fetch(url);
  if (!response.ok) {
    throw new Error(`Failed to fetch ${filename}: HTTP ${response.status}`);
  }
  const payload = await response.json();
  LOCAL_BUNDLE_CACHE.set(filename, payload);
  return payload;
}

function formatInt(value) {
  const shared = getSiteHelper("formatInt");
  if (shared) return shared(Math.round(Number(value) || 0));
  return new Intl.NumberFormat("en-US").format(Math.round(Number(value) || 0));
}

function formatPct(value, digits = 2) {
  const shared = getSiteHelper("formatPct");
  if (shared) return shared(value, digits);
  return `${Number(value || 0).toFixed(digits)}%`;
}

function formatMillions(value) {
  const num = Number(value) || 0;
  if (num >= 1_000_000) {
    return `${(num / 1_000_000).toFixed(2)}M`;
  }
  if (num >= 1_000) {
    return `${(num / 1_000).toFixed(1)}k`;
  }
  return formatInt(num);
}

function escapeHtml(raw) {
  const shared = getSiteHelper("escapeHtml");
  if (shared) return shared(raw);
  return String(raw ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[ch]));
}

function svgEl(tag, attrs = {}, textContent = null) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== null && v !== undefined) {
      node.setAttribute(k, String(v));
    }
  }
  if (textContent !== null) {
    node.textContent = textContent;
  }
  return node;
}

function addVerticalGradient(svg, id, colorVar, topOpacity = 0.24, bottomOpacity = 0.01) {
  let defs = svg.querySelector("defs");
  if (!defs) {
    defs = svgEl("defs");
    svg.appendChild(defs);
  }
  const grad = svgEl("linearGradient", { id, x1: "0", y1: "0", x2: "0", y2: "1" });
  grad.appendChild(svgEl("stop", { offset: "0%", "stop-color": colorVar, "stop-opacity": topOpacity }));
  grad.appendChild(svgEl("stop", { offset: "100%", "stop-color": colorVar, "stop-opacity": bottomOpacity }));
  defs.appendChild(grad);
  return `url(#${id})`;
}

function addAnnotationFlag(svg, x, y, label, { minX = 48, maxX = 912, accent = "var(--chart-line)", stemToY = null } = {}) {
  const textLen = String(label || "").length;
  const pillW = Math.max(54, Math.round(textLen * 6.3 + 16));
  const pillH = 20;
  const clampedX = Math.max(minX + pillW / 2, Math.min(maxX - pillW / 2, x));

  const g = svgEl("g", { class: "chart-annotation-flag", "pointer-events": "none" });
  if (typeof stemToY === "number" && stemToY > y + pillH / 2 + 2) {
    g.appendChild(svgEl("line", {
      x1: x.toFixed(1),
      y1: (y + pillH / 2).toFixed(1),
      x2: x.toFixed(1),
      y2: stemToY.toFixed(1),
      stroke: accent,
      "stroke-width": 1,
      "stroke-dasharray": "3 3",
      "stroke-opacity": 0.6,
    }));
  }
  g.appendChild(svgEl("rect", {
    x: (clampedX - pillW / 2).toFixed(1),
    y: (y - pillH / 2).toFixed(1),
    width: pillW,
    height: pillH,
    rx: 4,
    fill: "var(--chart-dot-fill)",
    stroke: accent,
    "stroke-width": 1,
    "fill-opacity": 0.92,
  }));
  g.appendChild(svgEl("text", {
    x: clampedX.toFixed(1),
    y: (y + 3.5).toFixed(1),
    fill: "var(--chart-ink)",
    "text-anchor": "middle",
    "font-family": "JetBrains Mono, monospace",
    "font-size": 10,
    "font-weight": 600,
  }, label));
  svg.appendChild(g);
}

function applySpotlight(items, activeIdx) {
  items.forEach((node, idx) => {
    if (!node) return;
    if (activeIdx < 0) {
      node.style.removeProperty("opacity");
      node.classList.remove("is-spotlight");
    } else if (idx === activeIdx) {
      node.style.opacity = "1";
      node.classList.add("is-spotlight");
    } else {
      node.style.opacity = "0.42";
      node.classList.remove("is-spotlight");
    }
  });
}

function prefersReducedMotion() {
  try {
    const params = new URLSearchParams(window.location.search);
    if (params.get("reducedMotion") === "1" || params.get("screenshot") === "1") {
      return true;
    }
  } catch {
    // Ignore malformed query string.
  }
  return Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
}

function shortEraTag(eraId) {
  const raw = String(eraId || "");
  if (raw.startsWith("0_")) return "Pre";
  if (raw.includes("HEAD")) return "HEAD";
  const parts = raw.split("_");
  const core = parts.length > 1 ? parts.slice(1).join("_") : raw;
  return core.replace(/^v1\.0\.0-/, "1.0-").replace(/^v2\.0\.0-/, "2.0-").replace(/^v/, "");
}

function refreshSegmented(group, { init = false } = {}) {
  if (!group) return;
  if (init) {
    const helper = getSiteHelper("initSegmented");
    if (helper) {
      helper(group.parentElement || document);
    }
  }
  const indicator = group.querySelector(".segmented-indicator");
  const active = group.querySelector(
    '[aria-selected="true"], [aria-checked="true"], [aria-pressed="true"], .is-active'
  );
  if (indicator && active && active.offsetWidth > 0) {
    indicator.style.inlineSize = `${active.offsetWidth}px`;
    indicator.style.transform = `translateX(${active.offsetLeft}px)`;
    group.dataset.segReady = "1";
  }
}

function bindSegmentedKeyboard(group, onSelect) {
  if (!group) return;
  group.addEventListener("keydown", (ev) => {
    const buttons = Array.from(group.querySelectorAll("button"));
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
      onSelect(buttons[next]);
    }
  });
}

function createTooltipController() {
  const el = document.getElementById("chart-tooltip");
  let activeTarget = null;

  function place(x, y) {
    if (!el) return;
    const sharedPos = getSiteHelper("positionTooltip");
    if (sharedPos) {
      sharedPos(el, x, y);
      return;
    }
    const pad = 12;
    const vw = window.innerWidth || 1280;
    const vh = window.innerHeight || 800;
    const width = el.offsetWidth || 220;
    const height = el.offsetHeight || 64;
    const left = Math.max(pad, Math.min(vw - width - pad, x + 14));
    const preferredTop = y - height - 14;
    const top = preferredTop >= pad ? preferredTop : Math.min(vh - height - pad, y + 18);
    el.style.transform = `translate3d(${left.toFixed(1)}px, ${top.toFixed(1)}px, 0)`;
  }

  function show(target, title, lines, pointerEvent = null) {
    if (!el) return;
    activeTarget = target;
    el.innerHTML = [
      `<strong>${escapeHtml(title)}</strong>`,
      ...lines.map((line) => `<div>${escapeHtml(line)}</div>`),
    ].join("");
    el.setAttribute("aria-hidden", "false");
    el.classList.add("is-visible");

    let x = 0;
    let y = 0;
    if (pointerEvent && typeof pointerEvent.clientX === "number" && (pointerEvent.clientX || pointerEvent.clientY)) {
      x = pointerEvent.clientX;
      y = pointerEvent.clientY;
    } else if (target && typeof target.getBoundingClientRect === "function") {
      const rect = target.getBoundingClientRect();
      x = rect.left + rect.width / 2;
      y = rect.top;
    }
    place(x, y);
  }

  function hide(target = null) {
    if (!el) return;
    if (target && activeTarget && target !== activeTarget) return;
    activeTarget = null;
    el.classList.remove("is-visible");
    el.setAttribute("aria-hidden", "true");
  }

  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") hide();
  });
  window.addEventListener("scroll", () => hide(), { passive: true });
  return { show, hide };
}

function observeChartDrawOnce(svg) {
  if (!svg) return;
  const prevObserver = SVG_OBSERVERS.get(svg);
  if (prevObserver) {
    prevObserver.disconnect();
    SVG_OBSERVERS.delete(svg);
  }

  const lines = Array.from(svg.querySelectorAll(".chart-draw"));
  const bars = Array.from(svg.querySelectorAll("[data-bar-anim]"));

  const revealImmediate = () => {
    DRAWN_SVGS.add(svg);
    for (const line of lines) {
      const len = Math.ceil(typeof line.getTotalLength === "function" ? line.getTotalLength() : 1200);
      line.style.transition = "none";
      line.style.setProperty("--path-len", String(len));
      line.classList.add("is-drawn");
    }
    for (const bar of bars) {
      bar.style.removeProperty("transform");
      bar.style.removeProperty("transition");
    }
  };

  if (DRAWN_SVGS.has(svg) || prefersReducedMotion() || typeof IntersectionObserver !== "function") {
    revealImmediate();
    return;
  }

  for (const line of lines) {
    const len = Math.ceil(typeof line.getTotalLength === "function" ? line.getTotalLength() : 1200);
    line.style.setProperty("--path-len", String(len));
    line.classList.remove("is-drawn");
  }

  bars.forEach((bar) => {
    const dir = bar.dataset.barAnim === "x" ? "x" : "y";
    bar.style.transformBox = "fill-box";
    bar.style.transformOrigin = dir === "x" ? "0% 50%" : "50% 100%";
    bar.style.transform = dir === "x" ? "scaleX(0)" : "scaleY(0)";
    bar.style.transition = `transform ${DRAW_DURATION_MS}ms ease-out`;
  });

  const triggerDraw = () => {
    if (DRAWN_SVGS.has(svg)) return;
    DRAWN_SVGS.add(svg);
    requestAnimationFrame(() => {
      for (const line of lines) {
        line.classList.add("is-drawn");
      }
      for (const bar of bars) {
        bar.style.transform = "scale(1)";
      }
      window.setTimeout(() => {
        for (const bar of bars) {
          bar.style.removeProperty("transform");
          bar.style.removeProperty("transition");
        }
      }, DRAW_DURATION_MS + 80);
    });
  };

  const observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          observer.disconnect();
          SVG_OBSERVERS.delete(svg);
          triggerDraw();
          break;
        }
      }
    },
    { threshold: 0.12 }
  );
  SVG_OBSERVERS.set(svg, observer);
  observer.observe(svg);
}

function initPopoverFallback() {
  const sharedPopovers = getSiteHelper("initPopovers");
  if (sharedPopovers) {
    sharedPopovers(document);
    return;
  }
  if (Object.hasOwn(HTMLElement.prototype, "popover")) return;

  const triggers = document.querySelectorAll("[popovertarget]");
  for (const btn of triggers) {
    const targetId = btn.getAttribute("popovertarget");
    const panel = targetId ? document.getElementById(targetId) : null;
    if (!panel) continue;
    const setOpen = (open) => {
      panel.classList.toggle(":popover-open", open);
      btn.setAttribute("aria-expanded", String(open));
      if (open) {
        const rect = btn.getBoundingClientRect();
        const pad = 12;
        const left = Math.max(pad, Math.min((window.innerWidth || 1280) - (panel.offsetWidth || 280) - pad, rect.left));
        const top = Math.min((window.innerHeight || 800) - (panel.offsetHeight || 160) - pad, rect.bottom + 8);
        panel.style.left = `${left.toFixed(1)}px`;
        panel.style.top = `${Math.max(pad, top).toFixed(1)}px`;
      }
    };
    setOpen(false);
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      setOpen(!panel.classList.contains(":popover-open"));
    });
    document.addEventListener("click", (ev) => {
      if (panel.classList.contains(":popover-open") && !panel.contains(ev.target) && ev.target !== btn) {
        setOpen(false);
      }
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && panel.classList.contains(":popover-open")) {
        setOpen(false);
        btn.focus();
      }
    });
  }
}

function setCrossfadePane(stackEl, activeEl) {
  if (!stackEl || !activeEl) return;
  const shared = getSiteHelper("setCrossfadePane");
  if (shared) {
    shared(stackEl, activeEl);
    return;
  }
  for (const pane of stackEl.children) {
    const isActive = pane === activeEl;
    pane.classList.toggle("is-active", isActive);
    pane.dataset.paneActive = String(isActive);
    pane.toggleAttribute("inert", !isActive);
    if (isActive) {
      pane.removeAttribute("aria-hidden");
    } else {
      pane.setAttribute("aria-hidden", "true");
    }
  }
}

function buildLedgerPane(studyKey, phaseKey, includeIds = false) {
  const study = REHAB_STUDIES[studyKey] || REHAB_STUDIES.self;
  const isDefault = includeIds;
  const summaryText = study.summary[phaseKey] || study.summary.after;
  const statsHtml = study.stats.map((item) => `
    <div class="ledger-stat">
      <span class="ledger-val">${escapeHtml(phaseKey === "before" ? item.before : item.after)}</span>
      <span class="ledger-key">${escapeHtml(item.key)}</span>
    </div>
  `).join("");
  const commitsHtml = study.commits.length > 0
    ? [
        "<span>Commits</span>",
        ...study.commits.map(
          (c) => `<a href="${escapeHtml(c.href)}" target="_blank" rel="noopener noreferrer">${escapeHtml(c.sha)}</a>`
        ),
      ].join("")
    : `<span>${escapeHtml(study.privateNote)}</span>`;

  const pane = document.createElement("div");
  pane.className = "crossfade-pane stack-sm";
  pane.style.alignContent = "start";
  pane.dataset.study = studyKey;
  pane.dataset.phase = phaseKey;
  pane.innerHTML = `
    <p${isDefault ? ' id="ledger-summary"' : ""}>${escapeHtml(summaryText)}</p>
    <div class="ledger-stats"${isDefault ? ' id="ledger-stats"' : ""}>${statsHtml}</div>
    <div class="ledger-commits"${isDefault ? ' id="ledger-commits"' : ""} aria-label="${study.commits.length > 0 ? "Verified public commits" : "Anonymized rescue summary"}">${commitsHtml}</div>
  `;
  return pane;
}

function initRehabLedger() {
  const studyGroup = document.getElementById("ledger-study-toggle");
  const phaseGroup = document.getElementById("ledger-phase-toggle");
  const panelStack = document.getElementById("ledger-panel-stack");
  const liveEl = document.getElementById("ledger-live");
  const mediaEl = document.getElementById("ledger-media");
  if (!studyGroup || !phaseGroup || !panelStack) return;

  // Stack all 4 (study x phase) panes in a single CSS Grid cell for 0px vertical CLS
  const paneMap = new Map();
  panelStack.innerHTML = "";
  for (const studyKey of ["self", "rescue"]) {
    for (const phaseKey of ["before", "after"]) {
      const isDefault = studyKey === "self" && phaseKey === "after";
      const pane = buildLedgerPane(studyKey, phaseKey, isDefault);
      panelStack.appendChild(pane);
      paneMap.set(`${studyKey}:${phaseKey}`, pane);
    }
  }

  const mediaMap = new Map();
  if (mediaEl) {
    for (const slot of mediaEl.querySelectorAll("[data-study][data-phase]")) {
      mediaMap.set(`${slot.dataset.study}:${slot.dataset.phase}`, slot);
    }
  }

  let activeStudy = "self";
  let activePhase = "after";

  function render({ announce = false } = {}) {
    const study = REHAB_STUDIES[activeStudy] || REHAB_STUDIES.self;

    for (const btn of studyGroup.querySelectorAll("button[data-study]")) {
      const selected = btn.dataset.study === activeStudy;
      btn.setAttribute("aria-selected", String(selected));
      btn.classList.toggle("is-active", selected);
    }
    for (const btn of phaseGroup.querySelectorAll("button[data-phase]")) {
      const selected = btn.dataset.phase === activePhase;
      btn.setAttribute("aria-checked", String(selected));
      btn.classList.toggle("is-active", selected);
    }

    panelStack.setAttribute(
      "aria-labelledby",
      activeStudy === "rescue" ? "ledger-tab-rescue" : "ledger-tab-self"
    );

    const activePane = paneMap.get(`${activeStudy}:${activePhase}`);
    if (activePane) {
      setCrossfadePane(panelStack, activePane);
    }

    if (mediaEl) {
      mediaEl.dataset.study = activeStudy;
      mediaEl.dataset.phase = activePhase;
      const activeMedia = mediaMap.get(`${activeStudy}:${activePhase}`);
      if (activeMedia) {
        setCrossfadePane(mediaEl, activeMedia);
      }
    }

    if (announce && liveEl) {
      const label = activeStudy === "rescue" ? "Next.js rescue" : "Self-rehab";
      const phaseLabel = activePhase === "before" ? "Without Agyis" : "With Agyis";
      liveEl.textContent = `${label}, ${phaseLabel}: ${study.summary[activePhase] || study.summary.after}`;
    }

    refreshSegmented(studyGroup);
    refreshSegmented(phaseGroup);
  }

  studyGroup.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-study]");
    if (!btn || btn.dataset.study === activeStudy) return;
    activeStudy = btn.dataset.study;
    render({ announce: true });
  });

  phaseGroup.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-phase]");
    if (!btn || btn.dataset.phase === activePhase) return;
    activePhase = btn.dataset.phase;
    render({ announce: true });
  });

  bindSegmentedKeyboard(studyGroup, (btn) => {
    if (btn.dataset.study) {
      activeStudy = btn.dataset.study;
      render({ announce: true });
    }
  });

  bindSegmentedKeyboard(phaseGroup, (btn) => {
    if (btn.dataset.phase) {
      activePhase = btn.dataset.phase;
      render({ announce: true });
    }
  });

  window.addEventListener("resize", () => {
    refreshSegmented(studyGroup);
    refreshSegmented(phaseGroup);
  }, { passive: true });

  render();
  refreshSegmented(studyGroup, { init: true });
  refreshSegmented(phaseGroup, { init: true });
}

function hydrateKpisAndProvenance(manifest, overview, fleet, eras, deep) {
  const totals = overview?.totals || {};
  const comp = overview?.compaction_highlights || {};
  const range = overview?.date_range || {};
  const eraCount = Array.isArray(eras?.eras) ? eras.eras.length : 15;
  const proto = deep?.context_dynamics?.protobuf_token_summary || {};
  const totalPromptTok = Number(proto.total_input_tokens || 0) + Number(proto.total_cache_read_tokens || 0);
  const cacheHitPct = totalPromptTok > 0
    ? (Number(proto.total_cache_read_tokens || 0) / totalPromptTok) * 100
    : 0;

  const spanLine = document.getElementById("corpus-span-line");
  if (spanLine) {
    const startDay = String(range.min_utc || "2026-05-24").slice(0, 10);
    const endDay = String(range.max_utc || "2026-12-15").slice(0, 10);
    spanLine.textContent = `Corpus span: ${startDay} to ${endDay} UTC | ${formatInt(eraCount)} eras | Export schema ${manifest?.schema_version || "1.1.0"} | Generated ${manifest?.generated_at || ""}`;
  }

  const setText = (id, text) => {
    const el = document.getElementById(id);
    if (el) el.textContent = text;
  };

  if (Number(totals.total_sessions) > 0) {
    setText("kpi-sessions", formatInt(totals.total_sessions));
  }
  if (cacheHitPct > 0) {
    setText("kpi-cache-hit", formatPct(cacheHitPct, 2));
  }
  if (Number.isFinite(Number(comp["2kb_savings_pct"]))) {
    setText("kpi-compaction", formatPct(comp["2kb_savings_pct"], 2));
  }
  if (Number.isFinite(Number(totals.overall_tool_error_rate_pct))) {
    setText("kpi-error-rate", formatPct(totals.overall_tool_error_rate_pct, 2));
  }

  const devs = fleet?.developers || {};
  const kuasha = devs.kuasha420 || { sessions: 0, steps: 0 };
  const local = devs.local || { sessions: 0, steps: 0 };
  const contrib = devs["contributor-b7b2be88"] || { sessions: 0, steps: 0 };
  const totalSessions = Number(totals.total_sessions) || (kuasha.sessions + local.sessions + contrib.sessions) || 1;
  const founderSessions = (kuasha.sessions || 0) + (local.sessions || 0);
  const founderPct = (founderSessions / totalSessions) * 100;
  const teamPct = ((contrib.sessions || 0) / totalSessions) * 100;
  const machines = fleet?.machines || {};
  const primaryNode = Object.entries(machines)[0] || ["node-69e9e817", 0];

  const founderList = document.getElementById("stream-founder-list");
  if (founderList) {
    founderList.innerHTML = [
      `<li><span>Combined founder share</span><span class="stream-stat-val">${formatInt(founderSessions)} sessions (${formatPct(founderPct, 1)})</span></li>`,
      `<li><span><code>kuasha420</code> synced handle</span><span class="stream-stat-val">${formatInt(kuasha.sessions)} sessions (${formatInt(kuasha.steps)} steps)</span></li>`,
      `<li><span><code>local</code> workstation captures</span><span class="stream-stat-val">${formatInt(local.sessions)} sessions (${formatInt(local.steps)} steps)</span></li>`,
      `<li><span>Primary hashed host (<code>${escapeHtml(primaryNode[0])}</code>)</span><span class="stream-stat-val">${formatInt(primaryNode[1])} sessions</span></li>`,
    ].join("");
  }

  const ws = fleet?.workspaces || {};
  const remote = ws.redacted_remote_summary || {};
  const teamList = document.getElementById("stream-team-list");
  if (teamList) {
    teamList.innerHTML = [
      `<li><span>Team contributor share</span><span class="stream-stat-val">${formatInt(contrib.sessions)} sessions (${formatPct(teamPct, 1)})</span></li>`,
      `<li><span><code>contributor-b7b2be88</code></span><span class="stream-stat-val">${formatInt(contrib.sessions)} sessions (${formatInt(contrib.steps)} steps)</span></li>`,
      `<li><span>Redacted remote synced summary</span><span class="stream-stat-val">${formatInt(remote.session_count)} sessions across ${formatInt(remote.workspace_entries)} workspaces</span></li>`,
      `<li><span>Local workspace repos audited</span><span class="stream-stat-val">${formatInt(ws.local_workspace_count)} repositories (${formatInt(ws.unattributed_uuid_workspaces_count)} UUID-masked)</span></li>`,
    ].join("");
  }

  const surfaces = fleet?.client_surfaces || {};
  const ide = surfaces.ide || { sessions: 0, steps: 0 };
  const cli = surfaces.cli || { sessions: 0, steps: 0 };
  const kinds = fleet?.source_kinds || {};
  const surfaceList = document.getElementById("surface-kind-list");
  if (surfaceList) {
    surfaceList.innerHTML = [
      `<li><span>IDE surface (<code>client_surfaces.ide</code>)</span><span class="stream-stat-val">${formatInt(ide.sessions)} sessions (${formatInt(ide.steps)} steps)</span></li>`,
      `<li><span>CLI surface (<code>client_surfaces.cli</code>)</span><span class="stream-stat-val">${formatInt(cli.sessions)} sessions (${formatInt(cli.steps)} steps)</span></li>`,
      `<li><span><code>sqlite_db</code> source records</span><span class="stream-stat-val">${formatInt(kinds.sqlite_db)} sessions</span></li>`,
      `<li><span><code>transcript_full</code> source records</span><span class="stream-stat-val">${formatInt(kinds.transcript_full)} sessions</span></li>`,
      `<li><span><code>transcript</code> source records</span><span class="stream-stat-val">${formatInt(kinds.transcript)} sessions</span></li>`,
    ].join("");
  }

  const audit = manifest?.privacy_audit || {};
  const auditNotes = {
    raw_prompts_included: "Prompt bodies stripped before export",
    emails_redacted: "Email addresses scrubbed before export",
    secrets_stripped: "PEM, Bearer, and provider API keys removed",
    home_paths_anonymized: "Home paths and private repo names SHA-256 masked",
    leak_checks_passed: "Verified by automated export leak checks",
  };
  const auditGrid = document.getElementById("privacy-audit-grid");
  if (auditGrid && Object.keys(audit).length > 0) {
    auditGrid.innerHTML = Object.entries(audit).map(([key, val]) => {
      const expectedOk = key === "raw_prompts_included" ? val === false : val === true;
      const statusClass = expectedOk ? "integrity-val--pass" : "integrity-val--fail";
      return `
        <div class="integrity-tile">
          <span class="integrity-key">${escapeHtml(key)}</span>
          <span class="integrity-val ${statusClass}">${escapeHtml(String(val))}</span>
          <span class="integrity-note">${escapeHtml(auditNotes[key] || "Export integrity assertion")}</span>
        </div>
      `;
    }).join("");
  }

  const bundlesTbody = document.getElementById("manifest-bundles-tbody");
  const bundles = manifest?.bundles || {};
  if (bundlesTbody && Object.keys(bundles).length > 0) {
    bundlesTbody.innerHTML = Object.entries(bundles).map(([name, info]) => `
      <tr>
        <td data-label="Bundle file"><code>${escapeHtml(name)}</code></td>
        <td data-label="Size (bytes)">${formatInt(info.bytes)}</td>
        <td data-label="SHA-256 digest"><code class="hash-code">${escapeHtml(info.sha256)}</code></td>
      </tr>
    `).join("");
  }
}

function initEraChart(erasData, overview, tooltip) {
  const svg = document.getElementById("era-chart-svg");
  const readout = document.getElementById("era-chart-readout");
  const metricSelect = document.getElementById("era-metric-select");
  const cohortSelect = document.getElementById("era-cohort-select");
  const tbody = document.getElementById("era-table-tbody");
  if (!svg || !metricSelect || !cohortSelect) return;

  const totalSessionsAll = Number(overview?.totals?.total_sessions)
    || (erasData?.eras || []).reduce((sum, item) => sum + (Number(item.sessions) || 0), 0);
  const allOpt = cohortSelect.querySelector('option[value="all"]');
  if (allOpt && totalSessionsAll > 0) {
    allOpt.textContent = `All ${formatInt(totalSessionsAll)} sessions`;
  }

  const mcc = erasData?.model_controlled_comparison || {};
  for (const modelKey of Object.keys(mcc)) {
    const entries = mcc[modelKey] || [];
    const totalN = entries.reduce((sum, item) => sum + (Number(item.sessions) || 0), 0);
    const opt = document.createElement("option");
    opt.value = modelKey;
    opt.textContent = `${modelKey} (${formatInt(totalN)})`;
    cohortSelect.appendChild(opt);
  }

  const metricMeta = {
    interventions_per_100_steps: {
      label: "Interventions / 100",
      fmt: (v) => Number(v || 0).toFixed(2),
    },
    errors_per_1k_calls: {
      label: "Errors / 1k calls",
      fmt: (v) => Number(v || 0).toFixed(2),
    },
    loop_candidates_per_1k_calls: {
      label: "Loops / 1k calls",
      fmt: (v) => Number(v || 0).toFixed(2),
    },
    compaction_savings_2kb_pct: {
      label: "2KB compaction",
      fmt: (v) => formatPct(v, 2),
    },
  };

  function render() {
    const metricKey = metricSelect.value;
    const cohortKey = cohortSelect.value;
    const meta = metricMeta[metricKey] || metricMeta.interventions_per_100_steps;
    const series = cohortKey === "all"
      ? (erasData?.eras || [])
      : (mcc[cohortKey] || []);

    svg.innerHTML = "";
    if (series.length === 0) {
      svg.appendChild(svgEl("text", { x: 480, y: 180, fill: "var(--chart-axis)", "text-anchor": "middle" }, "No era records for this cohort."));
      return;
    }

    const W = 960;
    const H = 360;
    const pad = { top: 38, right: 34, bottom: 68, left: 68 };
    const plotW = W - pad.left - pad.right;
    const plotH = H - pad.top - pad.bottom;

    const values = series.map((d) => Number(d[metricKey]) || 0);
    const maxVal = Math.max(...values, 1) * 1.18;
    const maxSessions = Math.max(...series.map((d) => Number(d.sessions) || 0), 1);

    const xFor = (idx) => series.length === 1
      ? pad.left + plotW / 2
      : pad.left + (idx / (series.length - 1)) * plotW;
    const yFor = (val) => pad.top + plotH - (val / maxVal) * plotH;

    const areaGradUrl = addVerticalGradient(svg, "era-area-grad", "var(--chart-line)", 0.24, 0.01);

    const ticks = 4;
    for (let i = 0; i <= ticks; i++) {
      const val = (maxVal / ticks) * i;
      const y = yFor(val);
      svg.appendChild(svgEl("line", {
        x1: pad.left,
        y1: y,
        x2: W - pad.right,
        y2: y,
        stroke: "var(--chart-grid)",
        "stroke-dasharray": i === 0 ? null : "4 4",
        "stroke-width": 1,
      }));
      svg.appendChild(svgEl("text", {
        x: pad.left - 10,
        y: y + 4,
        fill: "var(--chart-axis)",
        "text-anchor": "end",
        "font-family": "JetBrains Mono, monospace",
        "font-size": 11,
      }, meta.fmt(val)));
    }

    const barW = Math.min(34, Math.max(12, plotW / Math.max(series.length * 1.8, 1)));
    const barNodes = [];
    series.forEach((item, idx) => {
      const sess = Number(item.sessions) || 0;
      const barH = (sess / maxSessions) * (plotH * 0.42);
      const cx = xFor(idx);
      const rect = svgEl("rect", {
        x: (cx - barW / 2).toFixed(1),
        y: (pad.top + plotH - barH).toFixed(1),
        width: barW.toFixed(1),
        height: barH.toFixed(1),
        rx: 3,
        fill: "var(--chart-bar)",
        "data-bar-anim": "y",
      });
      barNodes.push(rect);
      svg.appendChild(rect);
    });

    const populatedPoints = series
      .map((item, idx) => ({ item, idx }))
      .filter(({ item }) => Number(item.sessions || 0) > 0);
    if (populatedPoints.length >= 2) {
      const coords = populatedPoints.map(({ item, idx }) => ({
        x: xFor(idx),
        y: yFor(Number(item[metricKey]) || 0),
      }));
      const baseY = pad.top + plotH;
      const areaD = [
        `M ${coords[0].x.toFixed(1)} ${baseY.toFixed(1)}`,
        ...coords.map((pt) => `L ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`),
        `L ${coords[coords.length - 1].x.toFixed(1)} ${baseY.toFixed(1)}`,
        "Z",
      ].join(" ");
      svg.appendChild(svgEl("path", {
        d: areaD,
        fill: areaGradUrl,
        class: "chart-area-fill",
        "pointer-events": "none",
      }));

      const pointsStr = coords.map((pt) => `${pt.x.toFixed(1)},${pt.y.toFixed(1)}`).join(" ");
      svg.appendChild(svgEl("polyline", {
        points: pointsStr,
        fill: "none",
        stroke: "var(--chart-line)",
        "stroke-width": 2.75,
        "stroke-linejoin": "round",
        "stroke-linecap": "round",
        class: "chart-draw",
      }));
    }

    if (cohortKey === "all") {
      const milestones = [
        { eraId: "0_Pre-Harness", label: "Pre-harness", accent: "var(--semantic-warn)" },
        { eraId: "8_v1.0.0-rc11", label: "Loop guard", accent: "var(--chart-line)" },
        { eraId: "13_v2.0.0-rc4", label: "v2.0", accent: "var(--semantic-pass)" },
      ];
      milestones.forEach((m) => {
        const idx = series.findIndex((item) => item.era_id === m.eraId && Number(item.sessions || 0) > 0);
        if (idx < 0) return;
        const cx = xFor(idx);
        const cy = yFor(Number(series[idx][metricKey]) || 0);
        addAnnotationFlag(svg, cx, 16, m.label, {
          minX: pad.left,
          maxX: W - pad.right,
          accent: m.accent,
          stemToY: Math.max(28, cy - 8),
        });
      });
    }

    const dotNodes = [];
    const setEraFocus = (idx) => {
      applySpotlight(dotNodes, idx);
      applySpotlight(barNodes, idx);
    };

    function updateReadout(item, target, ev = null, focusIdx = -1) {
      if (focusIdx >= 0) setEraFocus(focusIdx);
      const isPop = Number(item.sessions || 0) > 0;
      if (readout) {
        readout.textContent = isPop
          ? `${shortEraTag(item.era_id)}: ${meta.label} ${meta.fmt(item[metricKey])} · ${formatInt(item.sessions)} sessions · ${formatInt(item.steps)} steps`
          : `${shortEraTag(item.era_id)}: 0 synced sessions yet.`;
      }
      if (tooltip && target) {
        tooltip.show(
          target,
          item.label || shortEraTag(item.era_id),
          isPop
            ? [
                `${meta.label}: ${meta.fmt(item[metricKey])}`,
                `Sessions: ${formatInt(item.sessions)} · Steps: ${formatInt(item.steps)}`,
                `Errors/1k: ${Number(item.errors_per_1k_calls || 0).toFixed(2)} · Int/100: ${Number(item.interventions_per_100_steps || 0).toFixed(2)}`,
              ]
            : ["0 synced sessions pending capture"],
          ev
        );
      }
    }

    series.forEach((item, idx) => {
      const cx = xFor(idx);
      const isPopulated = Number(item.sessions || 0) > 0;
      const cy = yFor(Number(item[metricKey]) || 0);

      svg.appendChild(svgEl("text", {
        x: cx.toFixed(1),
        y: pad.top + plotH + 22,
        fill: "var(--chart-ink)",
        "text-anchor": "middle",
        "font-family": "JetBrains Mono, monospace",
        "font-size": 10,
      }, shortEraTag(item.era_id)));

      svg.appendChild(svgEl("text", {
        x: cx.toFixed(1),
        y: pad.top + plotH + 38,
        fill: "var(--chart-axis)",
        "text-anchor": "middle",
        "font-family": "JetBrains Mono, monospace",
        "font-size": 9.5,
      }, `n=${formatInt(item.sessions)}`));

      const circle = svgEl("circle", {
        cx: cx.toFixed(1),
        cy: cy.toFixed(1),
        r: isPopulated ? 5.5 : 4.5,
        fill: "var(--chart-dot-fill)",
        stroke: isPopulated ? "var(--chart-line)" : "var(--chart-axis)",
        "stroke-width": isPopulated ? 2.5 : 1.75,
        "stroke-dasharray": isPopulated ? null : "2 2",
        tabindex: "0",
        role: "button",
        class: "chart-point-target",
        "aria-label": isPopulated
          ? `${item.label}: ${meta.label} ${meta.fmt(item[metricKey])}, ${formatInt(item.sessions)} sessions`
          : `${item.label}: 0 sessions pending capture`,
      });
      dotNodes.push(circle);
      const clearEra = () => {
        tooltip?.hide(circle);
        setEraFocus(-1);
      };
      circle.addEventListener("pointerenter", (ev) => updateReadout(item, circle, ev, idx));
      circle.addEventListener("pointermove", (ev) => updateReadout(item, circle, ev, idx));
      circle.addEventListener("pointerleave", clearEra);
      circle.addEventListener("focus", () => updateReadout(item, circle, null, idx));
      circle.addEventListener("blur", clearEra);
      circle.addEventListener("click", (ev) => updateReadout(item, circle, ev, idx));
      svg.appendChild(circle);

      const hit = svgEl("circle", {
        cx: cx.toFixed(1),
        cy: cy.toFixed(1),
        r: 14,
        fill: "transparent",
        style: "cursor: pointer",
      });
      hit.addEventListener("pointerenter", (ev) => updateReadout(item, circle, ev, idx));
      hit.addEventListener("pointermove", (ev) => updateReadout(item, circle, ev, idx));
      hit.addEventListener("pointerleave", clearEra);
      hit.addEventListener("click", (ev) => updateReadout(item, circle, ev, idx));
      svg.appendChild(hit);
    });

    if (readout && populatedPoints.length >= 2) {
      const first = populatedPoints[0].item;
      const last = populatedPoints[populatedPoints.length - 1].item;
      readout.textContent = `${shortEraTag(first.era_id)} ${meta.fmt(first[metricKey])} to ${shortEraTag(last.era_id)} ${meta.fmt(last[metricKey])} (${meta.label}).`;
    } else if (series.length >= 1) {
      updateReadout(series[0], null);
    }

    if (tbody) {
      tbody.innerHTML = series.map((item) => {
        const hasSessions = Number(item.sessions || 0) > 0;
        return `
          <tr>
            <td data-label="Era"><code>${escapeHtml(item.era_id)}</code> (${escapeHtml(item.label)})</td>
            <td data-label="Sessions">${formatInt(item.sessions)}</td>
            <td data-label="Steps">${formatInt(item.steps)}</td>
            <td data-label="Errors / 1k">${hasSessions ? Number(item.errors_per_1k_calls || 0).toFixed(2) : "n/a"}</td>
            <td data-label="Interventions / 100">${hasSessions ? Number(item.interventions_per_100_steps || 0).toFixed(2) : "n/a"}</td>
            <td data-label="Loops / 1k">${hasSessions ? Number(item.loop_candidates_per_1k_calls || 0).toFixed(2) : "n/a"}</td>
            <td data-label="2KB savings">${hasSessions ? formatPct(item.compaction_savings_2kb_pct, 2) : "n/a"}</td>
          </tr>
        `;
      }).join("");
    }

    observeChartDrawOnce(svg);
  }

  metricSelect.addEventListener("change", render);
  cohortSelect.addEventListener("change", render);
  render();
}

function initModelChart(modelsData, tooltip) {
  const svg = document.getElementById("model-chart-svg");
  const readout = document.getElementById("model-chart-readout");
  const metricSelect = document.getElementById("model-metric-select");
  const legacyToggle = document.getElementById("include-legacy-toggle");
  const legacyLabel = document.getElementById("legacy-toggle-label");
  const tbody = document.getElementById("model-table-tbody");
  if (!svg || !metricSelect || !legacyToggle) return;

  // Explicitly ensure default OFF on load
  legacyToggle.checked = false;

  const rt = modelsData?.reasoning_tiers || {};
  const tiersObj = rt.tiers || {};
  const isolatedObj = rt.isolated_unattributed || {};

  const attributedRows = Object.values(tiersObj).filter((item) => {
    const id = String(item?.tier_id || "");
    return item
      && item.data_source !== "unattributed_legacy"
      && id !== "unattributed_legacy"
      && id !== "unknown"
      && Number(item.session_count || 0) > 0;
  }).map((item) => ({
    ...item,
    isLegacy: false,
  }));

  const legacyRows = Object.values(isolatedObj).map((item) => ({
    ...item,
    isLegacy: true,
  }));

  const legacyTotal = legacyRows.reduce((sum, r) => sum + Number(r.session_count || 0), 0);
  if (legacyLabel && legacyTotal > 0) {
    legacyLabel.textContent = `Include legacy buckets (${formatInt(legacyTotal)})`;
  }

  const metricConfig = {
    tool_error_rate_pct: {
      label: "Tool error rate",
      fmt: (v) => formatPct(v, 2),
      sortAsc: true,
    },
    average_steps: {
      label: "Average steps",
      fmt: (v) => Number(v || 0).toFixed(1),
      sortAsc: false,
    },
    average_thinking_tokens: {
      label: "Average thinking tokens",
      fmt: (v) => formatInt(v),
      sortAsc: false,
    },
  };

  function render() {
    const metricKey = metricSelect.value;
    const includeLegacy = Boolean(legacyToggle.checked);
    const cfg = metricConfig[metricKey] || metricConfig.tool_error_rate_pct;

    const rows = (includeLegacy ? [...attributedRows, ...legacyRows] : [...attributedRows])
      .sort((a, b) => {
        const av = Number(a[metricKey]) || 0;
        const bv = Number(b[metricKey]) || 0;
        return cfg.sortAsc ? av - bv : bv - av;
      });

    const rowH = 30;
    const pad = { top: 32, right: 132, bottom: 24, left: 265 };
    const W = 960;
    const H = Math.max(252, pad.top + pad.bottom + rows.length * rowH);
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.innerHTML = "";

    const plotW = W - pad.left - pad.right;
    const maxVal = Math.max(...rows.map((r) => Number(r[metricKey]) || 0), 1);

    const thresholdCfg = {
      tool_error_rate_pct: { value: 4.0, label: "4%+ high-churn zone", danger: true },
      average_steps: { value: 250, label: "250+ marathon horizon", danger: false },
      average_thinking_tokens: { value: 15000, label: "15k+ deep think", danger: false },
    }[metricKey];

    if (thresholdCfg && maxVal > thresholdCfg.value) {
      const tx = pad.left + (thresholdCfg.value / maxVal) * plotW;
      const bandW = Math.max(0, pad.left + plotW - tx);
      if (thresholdCfg.danger && bandW > 6) {
        svg.appendChild(svgEl("rect", {
          x: tx.toFixed(1),
          y: (pad.top - 4).toFixed(1),
          width: bandW.toFixed(1),
          height: (rows.length * rowH + 4).toFixed(1),
          rx: 4,
          fill: "var(--semantic-fail)",
          "fill-opacity": 0.08,
          class: "chart-danger-band",
          "pointer-events": "none",
        }));
      }
      svg.appendChild(svgEl("line", {
        x1: tx.toFixed(1),
        y1: (pad.top - 4).toFixed(1),
        x2: tx.toFixed(1),
        y2: (pad.top + rows.length * rowH).toFixed(1),
        stroke: thresholdCfg.danger ? "var(--semantic-fail)" : "var(--chart-line)",
        "stroke-dasharray": "4 4",
        "stroke-opacity": 0.55,
        "pointer-events": "none",
      }));
      addAnnotationFlag(svg, tx + Math.min(bandW / 2, 74), 14, thresholdCfg.label, {
        minX: pad.left,
        maxX: W - 16,
        accent: thresholdCfg.danger ? "var(--semantic-fail)" : "var(--chart-line)",
      });
    }

    const rowGroups = [];

    function showRow(row, target, ev = null, focusIdx = -1) {
      if (focusIdx >= 0) applySpotlight(rowGroups, focusIdx);
      const errRate = Number(row.tool_error_rate_pct || 0);
      const perCallRel = Math.max(0, 100 - errRate);
      if (readout) {
        readout.textContent = `${row.tier_id} (n=${formatInt(row.session_count)}): ${formatPct(errRate, 2)} error · ${formatPct(perCallRel, 2)} per-call ok · ${Number(row.average_steps || 0).toFixed(1)} avg steps.`;
      }
      if (tooltip && target) {
        tooltip.show(
          target,
          `${row.name} (n=${formatInt(row.session_count)})`,
          [
            `Tool error rate: ${formatPct(errRate, 2)} (${formatPct(perCallRel, 2)} per-call ok)`,
            `Zero-error sessions: ${formatPct(row.accuracy_percent, 1)}`,
            `Avg steps: ${Number(row.average_steps || 0).toFixed(1)} · Thinking: ${formatInt(row.average_thinking_tokens)}`,
          ],
          ev
        );
      }
    }

    rows.forEach((row, idx) => {
      const y = pad.top + idx * rowH;
      const val = Number(row[metricKey]) || 0;
      const barW = Math.max(4, (val / maxVal) * plotW);
      const barColor = row.isLegacy ? "var(--semantic-warn)" : "var(--accent)";
      const errRate = Number(row.tool_error_rate_pct || 0);
      const perCallRel = Math.max(0, 100 - errRate);

      const g = svgEl("g", {
        tabindex: "0",
        role: "button",
        class: "chart-point-target",
        "aria-label": `${row.name}: ${cfg.label} ${cfg.fmt(val)}, per-call reliability ${formatPct(perCallRel, 2)}, ${formatInt(row.session_count)} sessions`,
      });
      rowGroups.push(g);

      g.appendChild(svgEl("rect", {
        x: 0,
        y: y - 2,
        width: W,
        height: rowH - 2,
        fill: idx % 2 === 0 ? "var(--chart-grid)" : "transparent",
        "fill-opacity": idx % 2 === 0 ? "0.3" : null,
      }));

      g.appendChild(svgEl("text", {
        x: pad.left - 12,
        y: y + 16,
        fill: row.isLegacy ? "var(--semantic-warn)" : "var(--chart-ink)",
        "text-anchor": "end",
        "font-family": "JetBrains Mono, monospace",
        "font-size": 11.5,
      }, `${row.tier_id} (n=${formatInt(row.session_count)})`));

      g.appendChild(svgEl("rect", {
        x: pad.left,
        y: y + 5,
        width: barW.toFixed(1),
        height: 15,
        rx: 3,
        fill: barColor,
        "data-bar-anim": "x",
      }));

      const rightLabel = metricKey === "tool_error_rate_pct"
        ? `${cfg.fmt(val)} (${formatPct(perCallRel, 1)} ok)`
        : cfg.fmt(val);
      g.appendChild(svgEl("text", {
        x: (pad.left + barW + 8).toFixed(1),
        y: y + 16,
        fill: "var(--chart-axis)",
        "font-family": "JetBrains Mono, monospace",
        "font-size": 11,
      }, rightLabel));

      const clearRow = () => {
        tooltip?.hide(g);
        applySpotlight(rowGroups, -1);
      };
      g.addEventListener("pointerenter", (ev) => showRow(row, g, ev, idx));
      g.addEventListener("pointermove", (ev) => showRow(row, g, ev, idx));
      g.addEventListener("pointerleave", clearRow);
      g.addEventListener("focus", () => showRow(row, g, null, idx));
      g.addEventListener("blur", clearRow);
      g.addEventListener("click", (ev) => showRow(row, g, ev, idx));
      svg.appendChild(g);
    });

    if (readout) {
      readout.textContent = includeLegacy
        ? `Showing ${rows.length} tiers including legacy buckets.`
        : `Showing ${rows.length} attributed tiers (${formatInt(legacyTotal)} legacy excluded).`;
    }

    if (tbody) {
      tbody.innerHTML = rows.map((row) => {
        const errRate = Number(row.tool_error_rate_pct || 0);
        const perCallRel = Math.max(0, 100 - errRate);
        const statusHtml = row.isLegacy
          ? '<span class="status-pill status-pill--warn">legacy</span>'
          : '<span class="status-pill status-pill--pass">attributed</span>';
        return `
          <tr>
            <td data-label="Tier"><code>${escapeHtml(row.tier_id)}</code></td>
            <td data-label="Attribution">${statusHtml}</td>
            <td data-label="Sessions">${formatInt(row.session_count)}</td>
            <td data-label="Tool error rate">${formatPct(errRate, 2)}</td>
            <td data-label="Per-call reliability">${formatPct(perCallRel, 2)}</td>
            <td data-label="Zero-error sessions">${formatPct(row.accuracy_percent, 1)}</td>
            <td data-label="Avg steps">${Number(row.average_steps || 0).toFixed(1)}</td>
            <td data-label="Avg thinking tokens">${formatInt(row.average_thinking_tokens)}</td>
          </tr>
        `;
      }).join("");
    }

    observeChartDrawOnce(svg);
  }

  metricSelect.addEventListener("change", render);
  legacyToggle.addEventListener("change", render);
  render();
}

function initCompactorSimulator(deepData, tooltip) {
  const controls = document.getElementById("compactor-cap-controls");
  const compSvg = document.getElementById("compactor-chart-svg");
  const distSvg = document.getElementById("tool-dist-svg");
  const readout = document.getElementById("compactor-chart-readout");
  const compTbody = document.getElementById("compactor-table-tbody");
  const exitGrid = document.getElementById("exit1-breakdown-grid");
  if (!controls || !compSvg || !distSvg) return;

  const sims = deepData?.compactor_simulations || [];
  const tools = (deepData?.tool_distributions || []).slice(0, 8);
  const exit1 = deepData?.exit_code_1_breakdown || {};

  let activeThreshold = 2048;

  if (exitGrid && exit1.total) {
    exitGrid.innerHTML = `
      <div class="strip-cell">
        <span class="strip-val">${formatPct(exit1.grep_diff_pct, 2)}</span>
        <span class="strip-lbl">Benign grep/diff (${formatInt(exit1.grep_diff_benign)})</span>
      </div>
      <div class="strip-cell">
        <span class="strip-val">${formatPct(exit1.python_traceback_pct, 2)}</span>
        <span class="strip-lbl">Python tracebacks (${formatInt(exit1.python_traceback)})</span>
      </div>
      <div class="strip-cell">
        <span class="strip-val">${formatPct(exit1.python_syntax_pct, 2)}</span>
        <span class="strip-lbl">Syntax errors (${formatInt(exit1.python_syntax_total)})</span>
      </div>
      <div class="strip-cell">
        <span class="strip-val">${formatPct(exit1.other_cli_pct, 2)}</span>
        <span class="strip-lbl">Other CLI exits (${formatInt(exit1.other_cli)})</span>
      </div>
    `;
  }

  if (compTbody) {
    compTbody.innerHTML = sims.map((s) => `
      <tr>
        <td data-label="Threshold"><code>${escapeHtml(s.threshold_label)}</code> (${formatInt(s.threshold_bytes)} B)</td>
        <td data-label="Impacted calls">${formatInt(s.impacted_calls)}</td>
        <td data-label="Saved tokens">${formatInt(s.saved_tokens)}</td>
        <td data-label="Volume reduction">${formatPct(s.pct_volume_reduction, 2)}</td>
        <td data-label="Failures preserved">${formatInt(s.failures_preserved)}</td>
        <td data-label="Violations">${formatInt(s.failure_preservation_violations)}</td>
      </tr>
    `).join("");
  }

  controls.innerHTML = '<span class="segmented-indicator" aria-hidden="true"></span>';
  sims.forEach((sim) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "segmented-opt";
    btn.setAttribute("role", "radio");
    btn.dataset.threshold = String(sim.threshold_bytes);
    const note = sim.threshold_bytes === 2048 ? " (default)" : "";
    btn.textContent = sim.threshold_label;
    btn.setAttribute("aria-label", `${sim.threshold_label}${note}`);
    btn.addEventListener("click", () => {
      activeThreshold = sim.threshold_bytes;
      renderCompactor();
    });
    controls.appendChild(btn);
  });

  bindSegmentedKeyboard(controls, (btn) => {
    const val = Number(btn.dataset.threshold);
    if (Number.isFinite(val)) {
      activeThreshold = val;
      renderCompactor();
    }
  });

  window.addEventListener("resize", () => refreshSegmented(controls), { passive: true });

  function renderCompactor() {
    const active = sims.find((s) => s.threshold_bytes === activeThreshold) || sims[1] || sims[0];
    if (!active) return;

    for (const btn of controls.querySelectorAll("button")) {
      const isSelected = Number(btn.dataset.threshold) === active.threshold_bytes;
      btn.setAttribute("aria-checked", String(isSelected));
      btn.classList.toggle("is-active", isSelected);
    }
    refreshSegmented(controls);

    const setText = (id, text) => {
      const el = document.getElementById(id);
      if (el) el.textContent = text;
    };
    setText("sim-pct-reduction", formatPct(active.pct_volume_reduction, 2));
    setText("sim-saved-tokens", formatMillions(active.saved_tokens));
    setText("sim-impacted-calls", formatInt(active.impacted_calls));
    setText("sim-violations", formatInt(active.failure_preservation_violations));
    setText("sim-failures-preserved", `Lost failures (${formatInt(active.failures_preserved)} kept)`);

    compSvg.innerHTML = "";
    const W = 540;
    const H = 280;
    const pad = { top: 34, right: 20, bottom: 44, left: 50 };
    const plotW = W - pad.left - pad.right;
    const plotH = H - pad.top - pad.bottom;
    const maxReduction = Math.max(...sims.map((s) => Number(s.pct_volume_reduction) || 0), 60);
    const maxPct = Math.max(80, Math.ceil(maxReduction / 10) * 10 + 10);

    for (let p = 0; p <= maxPct; p += 20) {
      const y = pad.top + plotH - (p / maxPct) * plotH;
      compSvg.appendChild(svgEl("line", {
        x1: pad.left,
        y1: y,
        x2: W - pad.right,
        y2: y,
        stroke: "var(--chart-grid)",
        "stroke-dasharray": p === 0 ? null : "3 3",
      }));
      compSvg.appendChild(svgEl("text", {
        x: pad.left - 8,
        y: y + 4,
        fill: "var(--chart-axis)",
        "text-anchor": "end",
        "font-family": "JetBrains Mono, monospace",
        "font-size": 11,
      }, `${p}%`));
    }

    const slotW = plotW / Math.max(sims.length, 1);
    const barW = Math.min(48, slotW * 0.62);
    const compGroups = [];
    const defaultIdx = sims.findIndex((s) => s.threshold_bytes === 2048);

    sims.forEach((sim, idx) => {
      const cx = pad.left + idx * slotW + slotW / 2;
      const barH = (Number(sim.pct_volume_reduction) / maxPct) * plotH;
      const y = pad.top + plotH - barH;
      const isSelected = sim.threshold_bytes === active.threshold_bytes;

      const g = svgEl("g", {
        tabindex: "0",
        role: "button",
        class: "chart-point-target",
        "aria-label": `${sim.threshold_label} cap: ${formatPct(sim.pct_volume_reduction, 2)} volume reduction, ${formatInt(sim.saved_tokens)} saved tokens, ${formatInt(sim.failure_preservation_violations)} violations`,
      });
      compGroups.push(g);

      g.appendChild(svgEl("rect", {
        x: (cx - barW / 2).toFixed(1),
        y: y.toFixed(1),
        width: barW.toFixed(1),
        height: barH.toFixed(1),
        rx: 4,
        fill: isSelected ? "var(--chart-line)" : "var(--chart-bar-strong)",
        "data-bar-anim": "y",
      }));

      g.appendChild(svgEl("text", {
        x: cx.toFixed(1),
        y: (y - 6).toFixed(1),
        fill: isSelected ? "var(--chart-ink)" : "var(--chart-axis)",
        "font-weight": isSelected ? "700" : "400",
        "text-anchor": "middle",
        "font-family": "JetBrains Mono, monospace",
        "font-size": 11,
      }, `${Number(sim.pct_volume_reduction).toFixed(1)}%`));

      g.appendChild(svgEl("text", {
        x: cx.toFixed(1),
        y: pad.top + plotH + 22,
        fill: isSelected ? "var(--chart-ink)" : "var(--chart-axis)",
        "font-weight": isSelected ? "700" : "400",
        "text-anchor": "middle",
        "font-family": "JetBrains Mono, monospace",
        "font-size": 11,
      }, sim.threshold_label));

      const showTip = (ev = null) => {
        applySpotlight(compGroups, idx);
        tooltip?.show(
          g,
          `${sim.threshold_label} cap (${formatInt(sim.threshold_bytes)} B)`,
          [
            `Volume cut: ${formatPct(sim.pct_volume_reduction, 2)}`,
            `Saved: ${formatMillions(sim.saved_tokens)} tokens`,
            `Calls trimmed: ${formatInt(sim.impacted_calls)} · Violations: ${formatInt(sim.failure_preservation_violations)}`,
          ],
          ev
        );
      };

      const clearTip = () => {
        tooltip?.hide(g);
        applySpotlight(compGroups, -1);
      };

      const activate = () => {
        activeThreshold = sim.threshold_bytes;
        renderCompactor();
      };
      g.addEventListener("pointerenter", showTip);
      g.addEventListener("pointermove", showTip);
      g.addEventListener("pointerleave", clearTip);
      g.addEventListener("click", activate);
      g.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          activate();
        }
      });
      g.addEventListener("focus", () => {
        showTip();
        if (readout) {
          readout.textContent = `${sim.threshold_label} cap: ${formatPct(sim.pct_volume_reduction, 2)} cut · ${formatMillions(sim.saved_tokens)} tokens saved · ${formatInt(sim.failure_preservation_violations)} violations.`;
        }
      });
      g.addEventListener("blur", clearTip);
      compSvg.appendChild(g);
    });

    if (defaultIdx >= 0) {
      const defCx = pad.left + defaultIdx * slotW + slotW / 2;
      const defBarH = (Number(sims[defaultIdx].pct_volume_reduction) / maxPct) * plotH;
      const defY = pad.top + plotH - defBarH;
      addAnnotationFlag(compSvg, defCx, 14, "Default 2KB · 0 lost", {
        minX: pad.left,
        maxX: W - pad.right,
        accent: "var(--semantic-pass)",
        stemToY: Math.max(26, defY - 18),
      });
    }

    if (readout) {
      readout.textContent = `${active.threshold_label} cap saves ${formatMillions(active.saved_tokens)} tokens (${formatPct(active.pct_volume_reduction, 2)}), ${formatInt(active.failure_preservation_violations)} violations.`;
    }

    observeChartDrawOnce(compSvg);
  }

  function formatToolDistLabel(name, maxChars = 27) {
    const raw = String(name || "");
    if (raw.length <= maxChars) return { text: raw, truncated: false };
    const head = Math.max(4, Math.floor((maxChars - 1) * 0.52));
    const tail = Math.max(4, maxChars - 1 - head);
    return {
      text: `${raw.slice(0, head)}…${raw.slice(raw.length - tail)}`,
      truncated: true,
    };
  }

  function renderToolDist() {
    distSvg.innerHTML = "";
    const W = 620;
    const H = 280;
    const pad = { top: 14, right: 68, bottom: 16, left: 196 };
    distSvg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    const plotW = W - pad.left - pad.right;
    const rowH = (H - pad.top - pad.bottom) / Math.max(tools.length, 1);

    const bucketSpecs = [
      { key: "lt_500", color: "var(--semantic-pass)", label: "<500B" },
      { key: "500_to_2k", color: "var(--cyan)", label: "500B-2KB" },
      { key: "2k_to_10k", color: "var(--accent)", label: "2KB-10KB" },
      { key: "10k_to_50k", color: "var(--semantic-warn)", label: "10KB-50KB" },
      { key: "gt_50k", color: "var(--semantic-fail)", label: ">50KB" },
    ];

    const toolGroups = [];
    tools.forEach((tool, idx) => {
      const y = pad.top + idx * rowH;
      const buckets = tool.buckets || {};
      const total = Math.max(
        bucketSpecs.reduce((s, b) => s + Number(buckets[b.key] || 0), 0),
        1
      );
      const formattedLabel = formatToolDistLabel(tool.tool_name, 25);

      const g = svgEl("g", {
        tabindex: "0",
        role: "button",
        class: "chart-point-target",
        "aria-label": `${tool.tool_name}: ${formatInt(tool.call_count)} calls, ${formatPct(tool.pct_exceeding_2kb, 2)} exceeding 2KB`,
      });
      toolGroups.push(g);
      g.appendChild(svgEl("title", {}, `${tool.tool_name} (${formatInt(tool.call_count)} calls, ${formatPct(tool.pct_exceeding_2kb, 2)} >2KB)`));

      g.appendChild(svgEl("text", {
        x: pad.left - 10,
        y: y + rowH * 0.62,
        fill: "var(--chart-ink)",
        "text-anchor": "end",
        "font-family": "JetBrains Mono, monospace",
        "font-size": 11,
      }, formattedLabel.text));

      let offsetX = pad.left;
      bucketSpecs.forEach((spec) => {
        const count = Number(buckets[spec.key] || 0);
        if (count <= 0) return;
        const segW = (count / total) * plotW;
        g.appendChild(svgEl("rect", {
          x: offsetX.toFixed(1),
          y: (y + 5).toFixed(1),
          width: Math.max(1.5, segW).toFixed(1),
          height: Math.max(12, rowH - 12).toFixed(1),
          fill: spec.color,
          "data-bar-anim": "x",
        }));
        offsetX += segW;
      });

      g.appendChild(svgEl("text", {
        x: W - pad.right + 6,
        y: y + rowH * 0.62,
        fill: "var(--chart-axis)",
        "font-family": "JetBrains Mono, monospace",
        "font-size": 10.5,
      }, `${Number(tool.pct_exceeding_2kb || 0).toFixed(1)}% >2K`));

      const showTool = (ev = null) => {
        applySpotlight(toolGroups, idx);
        if (readout) {
          readout.textContent = `${tool.tool_name}: ${formatInt(tool.call_count)} calls · ${formatPct(tool.pct_exceeding_2kb, 2)} over 2KB.`;
        }
        tooltip?.show(
          g,
          tool.tool_name,
          [
            `Calls: ${formatInt(tool.call_count)} · Over 2KB: ${formatPct(tool.pct_exceeding_2kb, 2)}`,
            `Avg: ${formatInt(tool.avg_output_chars)} chars · p95: ${formatInt(tool.p95_output_chars)} chars`,
            `Estimated output: ${formatMillions(tool.estimated_output_tokens)} tokens`,
          ],
          ev
        );
      };
      const clearTool = () => {
        tooltip?.hide(g);
        applySpotlight(toolGroups, -1);
      };
      g.addEventListener("pointerenter", showTool);
      g.addEventListener("pointermove", showTool);
      g.addEventListener("pointerleave", clearTool);
      g.addEventListener("focus", () => showTool());
      g.addEventListener("blur", clearTool);
      g.addEventListener("click", showTool);
      distSvg.appendChild(g);
    });

    observeChartDrawOnce(distSvg);
  }

  renderCompactor();
  refreshSegmented(controls, { init: true });
  renderToolDist();
}

function initTitanAndSaturation(deepData, tooltip) {
  const barEl = document.getElementById("titan-archetype-bar");
  const satSvg = document.getElementById("saturation-chart-svg");
  const satReadout = document.getElementById("saturation-chart-readout");
  const satTbody = document.getElementById("saturation-table-tbody");
  const ctxNote = document.getElementById("context-dynamics-note");
  const summaryCopy = document.getElementById("titan-summary-copy");
  const searchInput = document.getElementById("titan-search-input");
  const archSelect = document.getElementById("titan-archetype-select");
  const countEl = document.getElementById("titan-filter-count");
  const titanTbody = document.getElementById("titan-sessions-tbody");
  const toggleBtn = document.getElementById("titan-toggle-btn");

  const titan = deepData?.titan_sessions || {};
  const macro = titan.macro_summary || {};
  const archDist = macro.archetype_distribution || {};
  const surv = Number(archDist.TYPE_A_SURVIVOR || 0);
  const brk = Number(archDist.TYPE_B_SYSTEMS_BREAKTHROUGH || 0);
  const trap = Number(archDist.TYPE_C_THRASHING_TRAP || 0);
  const totalT = Math.max(surv + brk + trap, 1);

  const barLegend = document.getElementById("titan-archetype-legend");
  if (barEl && surv + brk + trap > 0) {
    barEl.setAttribute(
      "aria-label",
      `Titan session archetype split: ${formatInt(surv)} survivors, ${formatInt(brk)} breakthroughs, ${formatInt(trap)} thrashing traps`
    );
    barEl.innerHTML = `
      <div class="archetype-seg archetype-seg--survivor" style="width: ${((surv / totalT) * 100).toFixed(2)}%;" title="Survivor: ${formatInt(surv)}" aria-label="Survivor: ${formatInt(surv)}"><span class="archetype-seg-label">Survivor:</span><span class="archetype-seg-count">${formatInt(surv)}</span></div>
      <div class="archetype-seg archetype-seg--breakthrough" style="width: ${((brk / totalT) * 100).toFixed(2)}%;" title="Breakthrough: ${formatInt(brk)}" aria-label="Breakthrough: ${formatInt(brk)}"><span class="archetype-seg-label">Breakthrough:</span><span class="archetype-seg-count">${formatInt(brk)}</span></div>
      <div class="archetype-seg archetype-seg--trap" style="width: ${((trap / totalT) * 100).toFixed(2)}%;" title="Trap: ${formatInt(trap)}" aria-label="Trap: ${formatInt(trap)}"><span class="archetype-seg-label">Trap:</span><span class="archetype-seg-count">${formatInt(trap)}</span></div>
    `;
  }
  if (barLegend && surv + brk + trap > 0) {
    barLegend.innerHTML = `
      <li><span class="legend-swatch legend-swatch--pass"></span> Survivor: ${formatInt(surv)}</li>
      <li><span class="legend-swatch legend-swatch--accent-solid"></span> Breakthrough: ${formatInt(brk)}</li>
      <li><span class="legend-swatch legend-swatch--fail"></span> Trap: ${formatInt(trap)}</li>
    `;
  }

  if (archSelect && surv + brk + trap > 0) {
    const setOpt = (val, label) => {
      const opt = archSelect.querySelector(`option[value="${val}"]`);
      if (opt) opt.textContent = label;
    };
    setOpt("all", `All (${formatInt(totalT)})`);
    setOpt("TYPE_A_SURVIVOR", `Survivor (${formatInt(surv)})`);
    setOpt("TYPE_B_SYSTEMS_BREAKTHROUGH", `Breakthrough (${formatInt(brk)})`);
    setOpt("TYPE_C_THRASHING_TRAP", `Trap (${formatInt(trap)})`);
  }

  const cd = deepData?.context_dynamics || {};
  const buckets = cd.token_saturation_buckets || [];
  const sim = cd.compaction_simulation || {};
  const pb = cd.protobuf_token_summary || {};
  const protoTotalTok = Number(pb.total_input_tokens || 0) + Number(pb.total_cache_read_tokens || 0);
  const protoCacheHit = protoTotalTok > 0
    ? (Number(pb.total_cache_read_tokens || 0) / protoTotalTok) * 100
    : 0;

  if (buckets.length > 0) {
    const firstB = buckets[0];
    const lastB = buckets[buckets.length - 1];
    const errMult = Number(firstB?.avg_errors) > 0
      ? (Number(lastB?.avg_errors || 0) / Number(firstB.avg_errors)).toFixed(1)
      : null;
    const intMult = Number(firstB?.avg_interventions) > 0
      ? (Number(lastB?.avg_interventions || 0) / Number(firstB.avg_interventions)).toFixed(1)
      : null;

    if (summaryCopy && errMult) {
      const peakK = Math.round(Number(pb.max_peak_context_tokens || 625118) / 1000);
      const intClause = intMult ? ` and interventions jump ${intMult}x` : "";
      summaryCopy.textContent = `Errors climb ${errMult}x${intClause} once context passes 200k tokens (peaking at ${formatInt(peakK)}k).`;
    }
    if (ctxNote) {
      const shareRuns = Number(macro.all_sessions_count) > 0
        ? (Number(macro.total_titan_sessions || 0) / Number(macro.all_sessions_count)) * 100
        : 0;
      const multSentence = errMult && intMult
        ? ` Average errors climb ${errMult}x and interventions climb ${intMult}x from under-20k runs to 200k+ runs.`
        : "";
      const protoChunk = protoTotalTok > 0
        ? ` totaling ${(protoTotalTok / 1e9).toFixed(2)}B prompt and cache tokens at ${formatPct(protoCacheHit, 2)} cache hit`
        : "";
      const titanChunk = Number(macro.total_titan_sessions) > 0
        ? ` ${formatInt(macro.total_titan_sessions)} Titan sessions (1,000+ steps each) represent ${shareRuns.toFixed(1)}% of runs yet consume ${formatPct(macro.titan_steps_share_pct, 1)} of recorded steps (${formatInt(macro.total_titan_steps)}) and ${formatPct(macro.titan_tools_share_pct, 1)} of tool calls.`
        : "";
      ctxNote.textContent = `Across ${formatInt(cd.total_estimated_tokens)} estimated tokens (${formatInt(pb.sessions_with_protobuf_tokens)} protobuf-instrumented sessions${protoChunk}), ${formatInt(sim.steps_exceeding_2kb)} steps exceed 2KB (${formatPct(sim.potential_savings_pct, 2)} potential token savings).${multSentence}${titanChunk}`;
    }
  }

  if (satSvg && buckets.length > 0) {
    satSvg.innerHTML = "";
    const W = 960;
    const H = 300;
    const pad = { top: 36, right: 44, bottom: 52, left: 64 };
    const plotW = W - pad.left - pad.right;
    const plotH = H - pad.top - pad.bottom;

    const maxSess = Math.max(...buckets.map((b) => Number(b.sessions) || 0), 1);
    const maxErr = Math.max(...buckets.map((b) => Number(b.avg_errors) || 0), 1);
    const slotW = plotW / buckets.length;
    const barW = Math.min(82, slotW * 0.48);

    const satGradUrl = addVerticalGradient(satSvg, "sat-area-grad", "var(--semantic-fail)", 0.22, 0.01);

    // Highlight 200k+ danger zone on the rightmost saturation bucket
    const dangerX = pad.left + (buckets.length - 1) * slotW;
    satSvg.appendChild(svgEl("rect", {
      x: dangerX.toFixed(1),
      y: pad.top.toFixed(1),
      width: slotW.toFixed(1),
      height: plotH.toFixed(1),
      rx: 6,
      fill: "var(--semantic-fail)",
      "fill-opacity": 0.09,
      class: "chart-danger-band",
      "pointer-events": "none",
    }));

    for (let i = 0; i <= 4; i++) {
      const y = pad.top + plotH - (i / 4) * plotH;
      const sessTick = Math.round((maxSess / 4) * i);
      satSvg.appendChild(svgEl("line", {
        x1: pad.left,
        y1: y,
        x2: W - pad.right,
        y2: y,
        stroke: "var(--chart-grid)",
        "stroke-dasharray": i === 0 ? null : "4 4",
      }));
      satSvg.appendChild(svgEl("text", {
        x: pad.left - 10,
        y: y + 4,
        fill: "var(--chart-axis)",
        "text-anchor": "end",
        "font-family": "JetBrains Mono, monospace",
        "font-size": 11,
      }, formatInt(sessTick)));
    }

    const errCoords = [];
    const satGroups = [];
    buckets.forEach((b, idx) => {
      const cx = pad.left + idx * slotW + slotW / 2;
      const barH = (Number(b.sessions) / maxSess) * plotH;
      const yBar = pad.top + plotH - barH;
      const yErr = pad.top + plotH - (Number(b.avg_errors) / maxErr) * (plotH * 0.88);
      errCoords.push({ x: cx, y: yErr });

      const g = svgEl("g", {
        tabindex: "0",
        role: "button",
        class: "chart-point-target",
        "aria-label": `${b.bucket}: ${formatInt(b.sessions)} sessions, ${Number(b.avg_errors).toFixed(2)} avg errors, ${Number(b.avg_interventions).toFixed(2)} avg interventions`,
      });
      satGroups.push(g);

      g.appendChild(svgEl("rect", {
        x: (cx - barW / 2).toFixed(1),
        y: yBar.toFixed(1),
        width: barW.toFixed(1),
        height: barH.toFixed(1),
        rx: 4,
        fill: "var(--chart-bar-strong)",
        "data-bar-anim": "y",
      }));

      g.appendChild(svgEl("text", {
        x: cx.toFixed(1),
        y: pad.top + plotH + 22,
        fill: "var(--chart-ink)",
        "text-anchor": "middle",
        "font-family": "JetBrains Mono, monospace",
        "font-size": 11,
      }, b.bucket));

      g.appendChild(svgEl("text", {
        x: cx.toFixed(1),
        y: pad.top + plotH + 38,
        fill: "var(--chart-axis)",
        "text-anchor": "middle",
        "font-family": "JetBrains Mono, monospace",
        "font-size": 10.5,
      }, `${Number(b.avg_errors).toFixed(2)} err / ${Number(b.avg_interventions).toFixed(2)} int`));

      const showBucket = (ev = null) => {
        applySpotlight(satGroups, idx);
        if (satReadout) {
          satReadout.textContent = `${b.bucket}: ${formatInt(b.sessions)} sessions · ${Number(b.avg_errors).toFixed(2)} avg errors · ${Number(b.avg_interventions).toFixed(2)} avg interventions.`;
        }
        tooltip?.show(
          g,
          b.bucket,
          [
            `Sessions: ${formatInt(b.sessions)} · Avg steps: ${Number(b.avg_steps).toFixed(1)}`,
            `Avg errors: ${Number(b.avg_errors).toFixed(2)} · Avg interventions: ${Number(b.avg_interventions).toFixed(2)}`,
            `Avg tokens: ${formatInt(b.avg_tokens)}`,
          ],
          ev
        );
      };
      const clearBucket = () => {
        tooltip?.hide(g);
        applySpotlight(satGroups, -1);
      };
      g.addEventListener("pointerenter", showBucket);
      g.addEventListener("pointermove", showBucket);
      g.addEventListener("pointerleave", clearBucket);
      g.addEventListener("focus", () => showBucket());
      g.addEventListener("blur", clearBucket);
      g.addEventListener("click", showBucket);
      satSvg.appendChild(g);
    });

    if (errCoords.length >= 2) {
      const baseY = pad.top + plotH;
      const areaD = [
        `M ${errCoords[0].x.toFixed(1)} ${baseY.toFixed(1)}`,
        ...errCoords.map((pt) => `L ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`),
        `L ${errCoords[errCoords.length - 1].x.toFixed(1)} ${baseY.toFixed(1)}`,
        "Z",
      ].join(" ");
      satSvg.appendChild(svgEl("path", {
        d: areaD,
        fill: satGradUrl,
        class: "chart-area-fill",
        "pointer-events": "none",
      }));
    }

    satSvg.appendChild(svgEl("polyline", {
      points: errCoords.map((pt) => `${pt.x.toFixed(1)},${pt.y.toFixed(1)}`).join(" "),
      fill: "none",
      stroke: "var(--semantic-fail)",
      "stroke-width": 2.5,
      "stroke-linejoin": "round",
      class: "chart-draw",
    }));
    errCoords.forEach((pt) => {
      satSvg.appendChild(svgEl("circle", {
        cx: pt.x.toFixed(1),
        cy: pt.y.toFixed(1),
        r: 4.5,
        fill: "var(--semantic-fail)",
        stroke: "var(--chart-dot-fill)",
        "stroke-width": 1.5,
      }));
    });

    const lastPt = errCoords[errCoords.length - 1];
    if (lastPt) {
      const firstErr = Number(buckets[0]?.avg_errors || 0);
      const lastErr = Number(buckets[buckets.length - 1]?.avg_errors || 0);
      const multTxt = firstErr > 0 ? `${(lastErr / firstErr).toFixed(1)}x errors` : "danger zone";
      addAnnotationFlag(satSvg, lastPt.x, 16, `200k+ · ${multTxt}`, {
        minX: pad.left,
        maxX: W - pad.right,
        accent: "var(--semantic-fail)",
        stemToY: Math.max(28, lastPt.y - 8),
      });
    }

    observeChartDrawOnce(satSvg);
  }

  if (satTbody) {
    satTbody.innerHTML = buckets.map((b) => `
      <tr>
        <td data-label="Token bucket"><code>${escapeHtml(b.bucket)}</code></td>
        <td data-label="Sessions">${formatInt(b.sessions)}</td>
        <td data-label="Avg steps">${Number(b.avg_steps || 0).toFixed(1)}</td>
        <td data-label="Avg errors">${Number(b.avg_errors || 0).toFixed(2)}</td>
        <td data-label="Avg interventions">${Number(b.avg_interventions || 0).toFixed(2)}</td>
        <td data-label="Avg tokens">${formatInt(b.avg_tokens)}</td>
      </tr>
    `).join("");
  }

  const allSessions = titan.sessions || [];
  let showAllTitans = false;

  function archetypeBadge(code) {
    if (code === "TYPE_A_SURVIVOR") {
      return '<span class="status-pill status-pill--pass">Survivor</span>';
    }
    if (code === "TYPE_B_SYSTEMS_BREAKTHROUGH") {
      return '<span class="status-pill status-pill--info">Breakthrough</span>';
    }
    return '<span class="status-pill status-pill--fail">Trap</span>';
  }

  function renderTitanTable() {
    if (!titanTbody) return;
    const query = (searchInput?.value || "").trim().toLowerCase();
    const arch = archSelect?.value || "all";
    const isFiltered = Boolean(query) || arch !== "all";

    const filtered = allSessions.filter((s) => {
      if (arch !== "all" && s.archetype !== arch) return false;
      if (!query) return true;
      const hay = `${s.session_short || ""} ${s.workspace_name || ""} ${s.start_date || ""}`.toLowerCase();
      return hay.includes(query);
    });

    const visible = showAllTitans ? filtered : filtered.slice(0, TITAN_DEFAULT_LIMIT);

    if (countEl) {
      if (isFiltered) {
        countEl.textContent = `Showing ${formatInt(visible.length)} of ${formatInt(filtered.length)} matching (${formatInt(allSessions.length)} total)`;
      } else {
        countEl.textContent = `Showing ${formatInt(visible.length)} of ${formatInt(allSessions.length)} sessions`;
      }
    }

    if (toggleBtn) {
      if (filtered.length > TITAN_DEFAULT_LIMIT) {
        toggleBtn.hidden = false;
        toggleBtn.setAttribute("aria-expanded", String(showAllTitans));
        toggleBtn.textContent = showAllTitans
          ? `Show top ${TITAN_DEFAULT_LIMIT}`
          : `Show all ${formatInt(filtered.length)}`;
      } else {
        toggleBtn.hidden = true;
      }
    }

    if (visible.length === 0) {
      titanTbody.innerHTML = `
        <tr>
          <td data-label="Session" colspan="9">No Titan sessions match the active filter.</td>
        </tr>
      `;
      return;
    }

    titanTbody.innerHTML = visible.map((s) => `
      <tr>
        <td data-label="Session"><code>${escapeHtml(s.session_short)}</code></td>
        <td data-label="Archetype">${archetypeBadge(s.archetype)}</td>
        <td data-label="Steps">${formatInt(s.total_steps)}</td>
        <td data-label="Tools">${formatInt(s.tool_calls)}</td>
        <td data-label="Errors">${formatPct(s.error_rate_pct, 2)}</td>
        <td data-label="Int / 100">${Number(s.interventions_per_100_steps || 0).toFixed(2)}</td>
        <td data-label="Hours">${Number(s.duration_hours || 0).toFixed(1)}</td>
        <td data-label="Workspace"><code>${escapeHtml(s.workspace_name)}</code></td>
        <td data-label="Date">${escapeHtml(s.start_date)}</td>
      </tr>
    `).join("");
  }

  if (searchInput) {
    searchInput.addEventListener("input", () => {
      showAllTitans = false;
      renderTitanTable();
    });
  }
  if (archSelect) {
    archSelect.addEventListener("change", () => {
      showAllTitans = false;
      renderTitanTable();
    });
  }
  if (toggleBtn) {
    toggleBtn.addEventListener("click", () => {
      showAllTitans = !showAllTitans;
      renderTitanTable();
    });
  }
  renderTitanTable();
}

async function bootTelemetryObservatory() {
  initPopoverFallback();
  initRehabLedger();
  const tooltip = createTooltipController();

  try {
    const [manifest, overview, fleet, eras, models, deep] = await Promise.all([
      fetchBundle("manifest.json"),
      fetchBundle("overview.json"),
      fetchBundle("fleet_and_team.json"),
      fetchBundle("eras.json"),
      fetchBundle("models.json"),
      fetchBundle("deep_metrics.json"),
    ]);

    hydrateKpisAndProvenance(manifest, overview, fleet, eras, deep);
    initEraChart(eras, overview, tooltip);
    initModelChart(models, tooltip);
    initCompactorSimulator(deep, tooltip);
    initTitanAndSaturation(deep, tooltip);
  } catch (err) {
    const readout = document.getElementById("era-chart-readout");
    if (readout) {
      readout.textContent = `Unable to load telemetry JSON bundles (${err.message}).`;
    }
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", bootTelemetryObservatory, { once: true });
} else {
  bootTelemetryObservatory();
}
