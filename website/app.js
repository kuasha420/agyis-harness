const bundleCache = new Map();
const intFormatter = new Intl.NumberFormat("en-US");
const THEME_STORAGE_KEY = "color-scheme";
const MAX_ACTIVE_DEPTH_STAGES = 6;
let themeGlobalsBound = false;

const urlParams = new URLSearchParams(window.location.search);
const QA_SCREENSHOT = urlParams.get("screenshot") === "1";
const QA_REDUCED_MOTION = urlParams.get("reducedMotion") === "1";
const QA_PROGRESS_RAW = urlParams.get("p");
const QA_PROGRESS =
  QA_PROGRESS_RAW !== null && QA_PROGRESS_RAW !== "" && Number.isFinite(Number(QA_PROGRESS_RAW))
    ? Math.max(0, Math.min(1, Number(QA_PROGRESS_RAW)))
    : null;

const reducedMotionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
const coarsePointerQuery = window.matchMedia("(pointer: coarse)");

function prefersReducedMotion() {
  return QA_REDUCED_MOTION || reducedMotionQuery.matches;
}

function getColorSchemeMeta() {
  return document.querySelector('meta[name="color-scheme"]');
}

function readStoredColorScheme() {
  try {
    const value = localStorage.getItem(THEME_STORAGE_KEY);
    return value === "light" || value === "dark" ? value : null;
  } catch {
    return null;
  }
}

function writeStoredColorScheme(scheme) {
  try {
    if (scheme === "light" || scheme === "dark") {
      localStorage.setItem(THEME_STORAGE_KEY, scheme);
    } else {
      localStorage.removeItem(THEME_STORAGE_KEY);
    }
  } catch {
    // Storage access can be blocked in private browsing; in-memory meta state still updates.
  }
}

function getSystemTheme() {
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function getActiveTheme() {
  const metaContent = getColorSchemeMeta()?.getAttribute("content")?.trim();
  if (metaContent === "light" || metaContent === "dark") {
    return metaContent;
  }
  const stored = readStoredColorScheme();
  if (stored) {
    return stored;
  }
  return getSystemTheme();
}

function applyMetaColorScheme(contentValue) {
  const meta = getColorSchemeMeta();
  if (meta && meta.getAttribute("content") !== contentValue) {
    meta.setAttribute("content", contentValue);
  }
  if (document.documentElement) {
    if (contentValue === "light" || contentValue === "dark") {
      document.documentElement.dataset.theme = contentValue;
      document.documentElement.style.colorScheme = contentValue;
    } else {
      delete document.documentElement.dataset.theme;
      document.documentElement.style.removeProperty("color-scheme");
    }
  }
}

function dispatchThemeChange(theme) {
  window.dispatchEvent(new CustomEvent("agyis-theme-change", { detail: { theme } }));
}

function initThemeToggle() {
  const initialStored = readStoredColorScheme();
  if (initialStored) {
    applyMetaColorScheme(initialStored);
  }

  if (!themeGlobalsBound) {
    themeGlobalsBound = true;

    window.addEventListener("storage", (event) => {
      if (event.key !== null && event.key !== THEME_STORAGE_KEY) return;
      const nextStored =
        event.key === THEME_STORAGE_KEY &&
        (event.newValue === "light" || event.newValue === "dark")
          ? event.newValue
          : readStoredColorScheme();
      applyMetaColorScheme(nextStored ?? "light dark");
      dispatchThemeChange(getActiveTheme());
    });

    const schemeQuery = window.matchMedia("(prefers-color-scheme: dark)");
    const handleSystemSchemeChange = () => {
      if (!readStoredColorScheme()) {
        const metaContent = getColorSchemeMeta()?.getAttribute("content")?.trim();
        if (metaContent !== "light" && metaContent !== "dark") {
          dispatchThemeChange(getActiveTheme());
        }
      }
    };

    if (typeof schemeQuery.addEventListener === "function") {
      schemeQuery.addEventListener("change", handleSystemSchemeChange);
    }
  }

  const toggleBtn = document.getElementById("theme-toggle");
  if (!toggleBtn || toggleBtn.dataset.themeBound === "1") return;
  toggleBtn.dataset.themeBound = "1";

  toggleBtn.addEventListener("click", () => {
    const current = getActiveTheme();
    const systemScheme = getSystemTheme();
    const target = current === "dark" ? "light" : "dark";
    const root = document.documentElement;

    if (root) {
      root.classList.add("is-theme-switching");
    }

    if (target !== systemScheme) {
      writeStoredColorScheme(target);
      applyMetaColorScheme(target);
    } else {
      writeStoredColorScheme(null);
      applyMetaColorScheme("light dark");
    }

    if (root) {
      void root.offsetHeight;
      requestAnimationFrame(() => root.classList.remove("is-theme-switching"));
    }

    dispatchThemeChange(target);
    announce(`Switched to ${target} theme`);
  });
}

function getAnnouncer() {
  return document.getElementById("status-announcer");
}

function announce(message) {
  const announcer = getAnnouncer();
  if (!announcer) return;
  announcer.textContent = "";
  requestAnimationFrame(() => {
    announcer.textContent = message;
  });
}

function getDataRoot() {
  const raw = document.body?.dataset?.dataRoot || "./data/";
  return raw.endsWith("/") ? raw : `${raw}/`;
}

async function fetchBundle(filename) {
  const base = new URL(getDataRoot(), document.baseURI);
  const resolvedUrl = new URL(filename, base).href;
  if (bundleCache.has(resolvedUrl)) {
    return bundleCache.get(resolvedUrl);
  }

  const pending = fetch(resolvedUrl, { headers: { Accept: "application/json" } }).then(
    async (response) => {
      if (!response.ok) {
        throw new Error(`Failed to fetch ${filename} (${response.status})`);
      }
      return response.json();
    }
  );

  bundleCache.set(resolvedUrl, pending);
  try {
    return await pending;
  } catch (err) {
    bundleCache.delete(resolvedUrl);
    throw err;
  }
}

function formatInt(value) {
  const num = Number(value);
  return Number.isFinite(num) ? intFormatter.format(num) : String(value ?? "");
}

function formatPct(value, digits = 2) {
  const num = Number(value);
  return Number.isFinite(num) ? `${num.toFixed(digits)}%` : String(value ?? "");
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function hasFocusableDescendant(element) {
  return Boolean(
    element.querySelector(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
    )
  );
}

/* Sliding active-pill highlight for .segmented controls */
function syncSegmentedGroup(group) {
  if (!group) return;
  const indicator = group.querySelector(":scope > .segmented-indicator");
  if (!indicator) return;
  const active = group.querySelector(
    ':scope > :is(.segmented-opt, [role="tab"], .segmented-btn):is([aria-selected="true"], [aria-pressed="true"], [aria-checked="true"], .is-active)'
  );
  if (!active || active.offsetWidth === 0) {
    indicator.style.inlineSize = "0px";
    return;
  }
  indicator.style.inlineSize = `${active.offsetWidth}px`;
  indicator.style.transform = `translateX(${active.offsetLeft}px)`;
  group.dataset.segReady = "1";
}

function initSegmented(root = document) {
  if (!root) return;
  const groups = root.matches?.(".segmented")
    ? [root]
    : Array.from(root.querySelectorAll(".segmented"));

  for (const group of groups) {
    if (group.dataset.segBound !== "1") {
      group.dataset.segBound = "1";

      const update = () => requestAnimationFrame(() => syncSegmentedGroup(group));
      group.addEventListener("click", update);
      group.addEventListener("keydown", update);

      if (typeof MutationObserver === "function") {
        const mo = new MutationObserver(update);
        mo.observe(group, {
          subtree: true,
          attributes: true,
          attributeFilter: ["aria-selected", "aria-pressed", "aria-checked", "class"],
        });
      }

      if (typeof ResizeObserver === "function") {
        const ro = new ResizeObserver(update);
        ro.observe(group);
      }
    }
    syncSegmentedGroup(group);
  }
}

function initTabs(root) {
  if (!root || root.dataset.tabsBound === "1") {
    return root?._agyisTabs || null;
  }

  const tablist = root.querySelector('[role="tablist"]');
  const tabs = Array.from(root.querySelectorAll('[role="tab"]'));
  const panels = Array.from(root.querySelectorAll('[role="tabpanel"]'));
  if (!tablist || tabs.length === 0 || panels.length === 0) return null;

  root.dataset.tabsBound = "1";
  const supportsFocusGroup = Object.hasOwn(HTMLElement.prototype, "focusGroup");
  let currentIndex = 0;

  function panelForTab(tab) {
    return panels.find((panel) => panel.getAttribute("aria-labelledby") === tab.id);
  }

  function selectTab(nextTab, { focus = false, scroll = true, notify = true } = {}) {
    const activePanel = panelForTab(nextTab);
    if (!activePanel) return;

    currentIndex = Math.max(0, tabs.indexOf(nextTab));

    for (const tab of tabs) {
      const isSelected = tab === nextTab;
      tab.setAttribute("aria-selected", String(isSelected));
      tab.toggleAttribute("focusgroupstart", isSelected);
      if (!supportsFocusGroup) {
        tab.tabIndex = isSelected ? 0 : -1;
      }
    }

    for (const panel of panels) {
      const isTarget = panel === activePanel;
      if (isTarget) {
        panel.removeAttribute("hidden");
        if (!hasFocusableDescendant(panel)) {
          panel.tabIndex = 0;
        } else {
          panel.removeAttribute("tabindex");
        }
      } else {
        panel.setAttribute("hidden", "until-found");
        panel.removeAttribute("tabindex");
      }
    }

    if (tablist.classList.contains("segmented")) {
      requestAnimationFrame(() => syncSegmentedGroup(tablist));
    }

    if (scroll && typeof nextTab.scrollIntoView === "function") {
      try {
        nextTab.scrollIntoView({ block: "nearest", inline: "nearest" });
      } catch {
        nextTab.scrollIntoView(false);
      }
    }

    if (focus) {
      nextTab.focus();
    }

    if (notify) {
      root.dispatchEvent(
        new CustomEvent("agyis:tabchange", {
          detail: {
            index: currentIndex,
            total: tabs.length,
            tab: nextTab,
            panel: activePanel,
          },
        })
      );
    }
  }

  const initialTab =
    tabs.find((tab) => tab.getAttribute("aria-selected") === "true") || tabs[0];
  selectTab(initialTab, { focus: false, scroll: false, notify: true });

  for (const tab of tabs) {
    tab.addEventListener("click", () => {
      selectTab(tab, { focus: false, scroll: true });
    });

    tab.addEventListener("focus", () => {
      if (tab.getAttribute("aria-selected") !== "true") {
        selectTab(tab, { focus: false, scroll: true });
      }
    });

    tab.addEventListener("keydown", (event) => {
      const index = tabs.indexOf(tab);
      let nextIndex = -1;

      if (event.key === "ArrowRight") {
        nextIndex = (index + 1) % tabs.length;
      } else if (event.key === "ArrowLeft") {
        nextIndex = (index - 1 + tabs.length) % tabs.length;
      } else if (event.key === "Home") {
        nextIndex = 0;
      } else if (event.key === "End") {
        nextIndex = tabs.length - 1;
      }

      if (nextIndex >= 0) {
        event.preventDefault();
        selectTab(tabs[nextIndex], { focus: true, scroll: true });
      }
    });
  }

  for (const panel of panels) {
    panel.addEventListener("beforematch", () => {
      const ownerId = panel.getAttribute("aria-labelledby");
      const ownerTab = tabs.find((tab) => tab.id === ownerId);
      if (ownerTab) {
        selectTab(ownerTab, { focus: false, scroll: true });
      }
    });
  }

  const controller = {
    selectIndex(idx, options = {}) {
      const clamped = Math.max(0, Math.min(tabs.length - 1, idx));
      selectTab(tabs[clamped], options);
    },
    getIndex() {
      return currentIndex;
    },
    count: tabs.length,
  };

  root._agyisTabs = controller;
  return controller;
}

/* Native [popover] viewport positioning + lightweight fallback when unsupported */
function positionPopoverNearTrigger(popover, trigger) {
  if (!popover || !trigger) return;
  const rect = trigger.getBoundingClientRect();
  const margin = 12;
  const popRect = popover.getBoundingClientRect();
  const width = popRect.width || 320;
  const height = popRect.height || 100;

  let left = rect.left + rect.width / 2 - width / 2;
  left = Math.max(margin, Math.min(window.innerWidth - width - margin, left));

  let top = rect.bottom + 8;
  if (top + height > window.innerHeight - margin && rect.top - height - 8 > margin) {
    top = rect.top - height - 8;
  }
  top = Math.max(margin, top);

  popover.style.insetInlineStart = `${Math.round(left)}px`;
  popover.style.insetBlockStart = `${Math.round(top)}px`;
}

function initPopovers(root = document) {
  if (!root) return;
  const supportsPopover = Object.hasOwn(HTMLElement.prototype, "popover");
  const triggers = root.querySelectorAll("[popovertarget]");

  for (const trigger of triggers) {
    if (trigger.dataset.popBound === "1") continue;
    trigger.dataset.popBound = "1";

    const targetId = trigger.getAttribute("popovertarget");
    if (!targetId) continue;
    const popover = document.getElementById(targetId);
    if (!popover) continue;

    if (supportsPopover) {
      popover.addEventListener("toggle", (event) => {
        if (event.newState === "open") {
          positionPopoverNearTrigger(popover, trigger);
        }
      });
    } else {
      trigger.addEventListener("click", (event) => {
        event.stopPropagation();
        const isOpen = popover.classList.contains(":popover-open");
        document.querySelectorAll('[popover].\\:popover-open').forEach((el) => {
          el.classList.remove(":popover-open");
        });
        if (!isOpen) {
          popover.classList.add(":popover-open");
          positionPopoverNearTrigger(popover, trigger);
        }
      });
    }
  }

  if (!supportsPopover && !document.documentElement.dataset.popDocBound) {
    document.documentElement.dataset.popDocBound = "1";
    document.addEventListener("click", () => {
      document.querySelectorAll('[popover].\\:popover-open').forEach((el) => {
        el.classList.remove(":popover-open");
      });
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        document.querySelectorAll('[popover].\\:popover-open').forEach((el) => {
          el.classList.remove(":popover-open");
        });
      }
    });
  }
}

function positionTooltip(tooltipEl, clientX, clientY) {
  if (!tooltipEl) return;
  const offset = 14;
  const margin = 10;
  const width = tooltipEl.offsetWidth || 200;
  const height = tooltipEl.offsetHeight || 64;
  let x = clientX + offset;
  let y = clientY - height - offset;

  if (x + width > window.innerWidth - margin) {
    x = clientX - width - offset;
  }
  if (x < margin) x = margin;
  if (y < margin) {
    y = clientY + offset;
  }
  if (y + height > window.innerHeight - margin) {
    y = window.innerHeight - height - margin;
  }
  tooltipEl.style.transform = `translate3d(${Math.round(x)}px, ${Math.round(y)}px, 0)`;
}

/* SVG stroke-dashoffset draw-in utility */
function initChartDraw(root = document) {
  if (!root) return;
  const targets = root.matches?.(".chart-draw, .aff-gauge-arc")
    ? [root]
    : Array.from(root.querySelectorAll(".chart-draw, .aff-gauge-arc"));
  if (targets.length === 0) return;

  for (const el of targets) {
    if (typeof el.getTotalLength === "function" && !el.style.getPropertyValue("--path-len") && el.classList.contains("chart-draw")) {
      try {
        el.style.setProperty("--path-len", String(Math.ceil(el.getTotalLength())));
      } catch {
        // Ignore unrendered SVG length queries.
      }
    }
    if (prefersReducedMotion() || QA_SCREENSHOT || typeof IntersectionObserver !== "function") {
      el.classList.add("is-drawn");
    }
  }

  if (prefersReducedMotion() || QA_SCREENSHOT || typeof IntersectionObserver !== "function") return;

  const observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          entry.target.classList.add("is-drawn");
          observer.unobserve(entry.target);
        }
      }
    },
    { threshold: 0.15 }
  );

  for (const el of targets) {
    if (!el.classList.contains("is-drawn")) {
      observer.observe(el);
    }
  }
}

async function copyStringToClipboard(text) {
  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    try {
      await navigator.clipboard.writeText(text);
      return;
    } catch {
      // Fall through to execCommand fallback if clipboard permission is unavailable.
    }
  }

  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.setAttribute("aria-hidden", "true");
  area.style.position = "fixed";
  area.style.top = "0";
  area.style.left = "-9999px";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.focus({ preventScroll: true });
  area.select();
  area.setSelectionRange(0, area.value.length);
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  area.remove();
  if (!ok) {
    throw new Error("Clipboard fallback failed");
  }
}

function bindCopyButtons(root = document) {
  if (!root) return;
  const selector = "[data-copy], [data-copy-text], [data-copy-target]";
  const buttons = root.querySelectorAll(selector);

  for (const button of buttons) {
    if (button.dataset.copyBound === "1") continue;
    button.dataset.copyBound = "1";

    let resetTimer = 0;
    const statusTarget = button.querySelector("[data-copy-status]") || button;
    const defaultLabel = statusTarget.dataset.copyDefaultLabel || statusTarget.textContent.trim();
    statusTarget.dataset.copyDefaultLabel = defaultLabel;

    button.addEventListener("click", async () => {
      let text =
        button.getAttribute("data-copy") ||
        button.getAttribute("data-copy-text") ||
        "";

      const targetSelector = button.getAttribute("data-copy-target");
      if (!text && targetSelector) {
        const targetEl = document.querySelector(targetSelector);
        if (targetEl) {
          text = targetEl.textContent || "";
        }
      }

      text = text.trim();
      if (!text) return;

      const successLabel = button.getAttribute("data-copy-label") || "Copied";

      try {
        await copyStringToClipboard(text);
        statusTarget.textContent = successLabel;
        button.classList.add("is-copied");
        button.dataset.copyState = "copied";
        const announcement =
          button.getAttribute("data-copy-announce") ||
          `Copied ${text.length > 72 ? "snippet" : text} to clipboard`;
        announce(announcement);
      } catch {
        statusTarget.textContent = "Failed";
        button.classList.remove("is-copied");
        button.dataset.copyState = "failed";
        announce("Unable to copy text to clipboard");
      }

      clearTimeout(resetTimer);
      resetTimer = setTimeout(() => {
        statusTarget.textContent = defaultLabel;
        button.classList.remove("is-copied");
        delete button.dataset.copyState;
      }, 2200);
    });
  }
}

function initHeaderScroll() {
  const header = document.querySelector(".site-header");
  if (!header) return;

  const updateHeader = () => {
    header.classList.toggle("is-scrolled", window.scrollY > 24);
  };

  updateHeader();
  window.addEventListener("scroll", updateHeader, { passive: true });
}

function initNavbar() {
  const nav = document.getElementById("site-nav");
  if (!nav) return;

  const toggle = nav.querySelector(".nav-toggle");
  const links = nav.querySelector(".nav-links");
  if (!toggle || !links) return;

  const desktopQuery = window.matchMedia("(min-width: 921px)");

  function setMenuOpen(open, { returnFocus = false } = {}) {
    links.classList.toggle("is-open", open);
    toggle.setAttribute("aria-expanded", String(open));
    toggle.textContent = open ? "Close" : "Menu";
    if (!open && returnFocus) {
      toggle.focus();
    }
  }

  toggle.addEventListener("click", () => {
    setMenuOpen(!links.classList.contains("is-open"));
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && links.classList.contains("is-open")) {
      setMenuOpen(false, { returnFocus: true });
    }
  });

  document.addEventListener("click", (event) => {
    if (!links.classList.contains("is-open")) return;
    if (!nav.contains(event.target)) {
      setMenuOpen(false);
    }
  });

  for (const link of links.querySelectorAll("a")) {
    link.addEventListener("click", () => {
      if (links.classList.contains("is-open")) {
        setMenuOpen(false);
      }
    });
  }

  const handleMediaChange = (event) => {
    if (event.matches && links.classList.contains("is-open")) {
      setMenuOpen(false);
    }
  };

  if (typeof desktopQuery.addEventListener === "function") {
    desktopQuery.addEventListener("change", handleMediaChange);
  }
}

/* 2.9D Depth Stage Parallax (--p fallback + opposing pointer parallax + GPU culling <= 6) */
function initDepthStages() {
  const stages = Array.from(document.querySelectorAll(".depth-stage"));
  if (stages.length === 0) return;

  const supportsViewTimeline =
    typeof CSS !== "undefined" &&
    typeof CSS.supports === "function" &&
    CSS.supports("(animation-timeline: view()) and (animation-range: entry)");

  const visibleStages = new Set();
  let rafId = 0;

  function enforceGpuBudget() {
    const viewportCenter = (window.innerHeight || 900) / 2;
    const ranked = stages.map((stage) => {
      const rect = stage.getBoundingClientRect();
      const center = rect.top + rect.height / 2;
      return { stage, dist: Math.abs(center - viewportCenter), inRange: visibleStages.has(stage) };
    });
    ranked.sort((a, b) => a.dist - b.dist);

    let activeCount = 0;
    for (const item of ranked) {
      const keep = item.inRange && activeCount < MAX_ACTIVE_DEPTH_STAGES;
      item.stage.classList.toggle("is-culled", !keep);
      if (keep) activeCount += 1;
    }
  }

  function updateFallbackProgress() {
    rafId = 0;
    if (prefersReducedMotion()) {
      for (const stage of stages) {
        stage.style.setProperty("--p", stage.classList.contains("depth-stage--hero") ? "0" : "0.5");
      }
      return;
    }

    const vh = window.innerHeight || 1;
    for (const stage of visibleStages) {
      if (stage.classList.contains("rehab-wipe")) continue;
      if (supportsViewTimeline && stage.dataset.parallax !== "js") continue;
      if (stage.classList.contains("depth-stage--hero") || stage.classList.contains("subpage-banner")) {
        const span = stage.classList.contains("depth-stage--hero") ? vh : vh * 0.7;
        const p = Math.max(0, Math.min(1, window.scrollY / Math.max(1, span)));
        stage.style.setProperty("--p", p.toFixed(4));
      } else {
        const rect = stage.getBoundingClientRect();
        const span = rect.height + vh;
        const p = span > 0 ? Math.max(0, Math.min(1, (vh - rect.top) / span)) : 0.5;
        stage.style.setProperty("--p", p.toFixed(4));
      }
    }
  }

  function requestFallbackUpdate() {
    if (rafId || (supportsViewTimeline && !stages.some((s) => s.dataset.parallax === "js"))) return;
    rafId = requestAnimationFrame(updateFallbackProgress);
  }

  if (typeof IntersectionObserver === "function") {
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            visibleStages.add(entry.target);
          } else {
            visibleStages.delete(entry.target);
          }
        }
        enforceGpuBudget();
        requestFallbackUpdate();
      },
      { rootMargin: "35% 0px" }
    );
    for (const stage of stages) {
      observer.observe(stage);
      visibleStages.add(stage);
    }
  } else {
    for (const stage of stages) visibleStages.add(stage);
  }

  if (!supportsViewTimeline) {
    for (const stage of stages) stage.dataset.parallax = "js";
    window.addEventListener("scroll", requestFallbackUpdate, { passive: true });
    window.addEventListener("resize", requestFallbackUpdate, { passive: true });
  }
  enforceGpuBudget();
  updateFallbackProgress();

  /* Damped opposing pointer parallax for desktop fine pointers */
  if (!coarsePointerQuery.matches) {
    for (const stage of stages) {
      if (stage.classList.contains("rehab-wipe")) continue;
      let tx = 0;
      let ty = 0;
      let cx = 0;
      let cy = 0;
      let ptrRaf = 0;

      const tick = () => {
        cx += (tx - cx) * 0.12;
        cy += (ty - cy) * 0.12;
        stage.style.setProperty("--px", cx.toFixed(3));
        stage.style.setProperty("--py", cy.toFixed(3));
        if (Math.abs(tx - cx) > 0.002 || Math.abs(ty - cy) > 0.002) {
          ptrRaf = requestAnimationFrame(tick);
        } else {
          ptrRaf = 0;
        }
      };

      stage.addEventListener("pointermove", (event) => {
        if (prefersReducedMotion() || event.pointerType === "touch") return;
        const rect = stage.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) return;
        tx = Math.max(-1, Math.min(1, ((event.clientX - rect.left) / rect.width) * 2 - 1));
        ty = Math.max(-1, Math.min(1, ((event.clientY - rect.top) / rect.height) * 2 - 1));
        if (!ptrRaf) ptrRaf = requestAnimationFrame(tick);
      });

      stage.addEventListener("pointerleave", () => {
        tx = 0;
        ty = 0;
        if (!ptrRaf) ptrRaf = requestAnimationFrame(tick);
      });
    }
  }
}

/* Damped rAF 3D pointer tilt for .tilt-card elements */
function initTilt(root = document) {
  if (!root || coarsePointerQuery.matches) return;
  const cards = root.querySelectorAll(".tilt-card");
  for (const card of cards) {
    if (card.dataset.tiltBound === "1") continue;
    card.dataset.tiltBound = "1";

    const maxDeg = Number(card.dataset.tilt || "2.5");
    let trx = 0;
    let tryY = 0;
    let crx = 0;
    let cry = 0;
    let raf = 0;

    const step = () => {
      crx += (trx - crx) * 0.14;
      cry += (tryY - cry) * 0.14;
      card.style.setProperty("--rx", `${crx.toFixed(2)}deg`);
      card.style.setProperty("--ry", `${cry.toFixed(2)}deg`);
      if (Math.abs(trx - crx) > 0.02 || Math.abs(tryY - cry) > 0.02) {
        raf = requestAnimationFrame(step);
      } else {
        raf = 0;
      }
    };

    card.addEventListener("pointermove", (event) => {
      if (prefersReducedMotion() || event.pointerType === "touch") return;
      const rect = card.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const nx = ((event.clientX - rect.left) / rect.width) * 2 - 1;
      const ny = ((event.clientY - rect.top) / rect.height) * 2 - 1;
      trx = -ny * maxDeg;
      tryY = nx * maxDeg;
      if (!raf) raf = requestAnimationFrame(step);
    });

    card.addEventListener("pointerleave", () => {
      trx = 0;
      tryY = 0;
      if (!raf) raf = requestAnimationFrame(step);
    });
  }
}

/* Home Hero: 5-Beat Interactive Live Agyis Session Stage + 2.9D tilt & scroll-flattening */
function initHeroSessionStage() {
  const stage = document.getElementById("session-stage");
  if (!stage) return;

  const BEAT_MS = 2800;
  const panels = Array.from(stage.querySelectorAll("[data-beat]"));
  const tabs = Array.from(stage.querySelectorAll("[data-beat-tab]"));
  const playBtn = document.getElementById("stage-play-btn");
  const playLabel = playBtn?.querySelector("[data-play-label]");
  const modeButtons = Array.from(stage.querySelectorAll("[data-mode-val]"));
  const modeGroup = stage.querySelector("[data-stage-mode]");
  const interceptButtons = Array.from(stage.querySelectorAll("[data-intercept]"));
  const interceptGroup = stage.querySelector("[data-intercepts]");
  const barrierTrack = document.getElementById("aegis-barrier-track");
  const blockedEl = document.getElementById("guardrail-blocked");
  const patchedEl = document.getElementById("guardrail-patched");
  const guardrailWireEl = document.getElementById("guardrail-wire");
  const steerStatus = document.getElementById("steer-status");
  const steerWire = document.getElementById("steer-wire");
  const approveBtn = document.getElementById("steer-approve");
  const pauseBtn = document.getElementById("steer-pause");
  const injectBtn = document.getElementById("steer-inject");
  const constraintEl = document.getElementById("fleet-constraint");

  const INTERCEPTS = {
    payment: {
      blocked: "Blocked unverified webhook replay before merge.",
      patched: "Signature check enforced. 20/20 mutants killed.",
      wire: "PreCommit · reject · replay-check missing -> 20/20 mutants killed",
    },
    fake: {
      blocked: "Rejected tautology assertion hiding broken refund.",
      patched: "Replaced with real fixture. 20/20 mutants killed.",
      wire: "Stop · decision: continue · tautology caught -> 20/20 mutants killed",
    },
    loop: {
      blocked: "Stopped fourth identical file read immediately.",
      patched: "Agent pivoted to line slice. 20/20 mutants killed.",
      wire: "PreToolUse · decision: deny · repeat 4/3 -> pivoted",
    },
  };

  const CONSTRAINTS = [
    "Keep rate-limit strict on retries",
    "Add idempotency key test for refunds",
    "Keep webhook handler under 40 lines",
  ];

  let activeBeat = 0;
  let playing = !prefersReducedMotion();
  let userPaused = prefersReducedMotion();
  let timerId = 0;
  let fleetPaused = false;
  let constraintIdx = 0;

  stage.style.setProperty("--beat-ms", `${BEAT_MS}ms`);

  function setMode(mode) {
    stage.dataset.mode = mode;
    for (const btn of modeButtons) {
      btn.setAttribute("aria-pressed", String(btn.dataset.modeVal === mode));
    }
    for (const el of stage.querySelectorAll(".view-wire")) {
      el.hidden = mode !== "wire";
    }
    for (const el of stage.querySelectorAll(".view-plain")) {
      el.hidden = mode === "wire";
    }
    syncSegmentedGroup(modeGroup);
  }

  function showBeat(index, { focus = false } = {}) {
    activeBeat = ((index % panels.length) + panels.length) % panels.length;
    for (let i = 0; i < panels.length; i += 1) {
      const isCurrent = i === activeBeat;
      panels[i].hidden = !isCurrent;
      tabs[i]?.setAttribute("aria-selected", String(isCurrent));
      if (tabs[i]) tabs[i].tabIndex = isCurrent ? 0 : -1;
    }
    if (focus && tabs[activeBeat]) {
      tabs[activeBeat].focus();
    }
    if (activeBeat === 3 && interceptGroup) {
      requestAnimationFrame(() => syncSegmentedGroup(interceptGroup));
    }
  }

  function stopTimer() {
    clearInterval(timerId);
    timerId = 0;
    stage.classList.remove("is-playing");
  }

  function startTimer() {
    stopTimer();
    if (prefersReducedMotion() || userPaused || !playing) return;
    stage.classList.add("is-playing");
    timerId = setInterval(() => {
      showBeat(activeBeat + 1);
    }, BEAT_MS);
  }

  function syncPlayButton() {
    if (!playBtn) return;
    const isPaused = !playing || userPaused || prefersReducedMotion();
    playBtn.setAttribute("aria-pressed", String(isPaused));
    playBtn.setAttribute("aria-label", isPaused ? "Play session playback" : "Pause session playback");
    if (playLabel) playLabel.textContent = isPaused ? "Play" : "Pause";
  }

  function pauseAuto(manual = false) {
    playing = false;
    if (manual) userPaused = true;
    stopTimer();
    syncPlayButton();
  }

  function resumeAuto() {
    if (prefersReducedMotion()) return;
    userPaused = false;
    playing = true;
    syncPlayButton();
    startTimer();
  }

  for (const btn of modeButtons) {
    btn.addEventListener("click", () => {
      pauseAuto(false);
      setMode(btn.dataset.modeVal || "plain");
    });
  }

  for (const tab of tabs) {
    tab.addEventListener("click", () => {
      pauseAuto(true);
      showBeat(Number(tab.dataset.beatTab || 0));
    });
  }

  if (playBtn) {
    playBtn.addEventListener("click", () => {
      if (playing && !userPaused) {
        pauseAuto(true);
      } else {
        resumeAuto();
      }
    });
  }

  for (const btn of interceptButtons) {
    btn.addEventListener("click", () => {
      pauseAuto(true);
      const key = btn.dataset.intercept || "payment";
      const item = INTERCEPTS[key] || INTERCEPTS.payment;
      for (const other of interceptButtons) {
        other.setAttribute("aria-pressed", String(other === btn));
      }
      if (blockedEl) blockedEl.textContent = item.blocked;
      if (patchedEl) patchedEl.textContent = item.patched;
      if (guardrailWireEl) guardrailWireEl.textContent = item.wire;
      const blade = barrierTrack?.querySelector(".aegis-barrier-blade");
      if (blade && !prefersReducedMotion()) {
        blade.style.animation = "none";
        void blade.offsetHeight;
        blade.style.removeProperty("animation");
      }
      syncSegmentedGroup(interceptGroup);
    });
  }

  if (approveBtn) {
    approveBtn.addEventListener("click", () => {
      pauseAuto(true);
      if (steerStatus) {
        steerStatus.textContent = "Verified commit fcbecb8 · 3,061 tests passed.";
        steerStatus.dataset.tone = "pass";
      }
      if (steerWire) steerWire.textContent = "gate: PASS · commit fcbecb8 · 3,061/3,061";
      announce("Approved and verified commit fcbecb8 with 3,061 tests passed.");
    });
  }

  if (pauseBtn) {
    pauseBtn.addEventListener("click", () => {
      pauseAuto(true);
      fleetPaused = !fleetPaused;
      pauseBtn.setAttribute("aria-pressed", String(fleetPaused));
      pauseBtn.textContent = fleetPaused ? "Resume" : "Pause";
      if (steerStatus) {
        steerStatus.textContent = fleetPaused
          ? "Fleet paused · 45 ms checkpoint saved."
          : "Warm resume complete · four lanes restored.";
        steerStatus.dataset.tone = fleetPaused ? "warn" : "cyan";
      }
      if (steerWire) {
        steerWire.textContent = fleetPaused
          ? "state: paused · checkpoint 45 ms · gate locked"
          : "state: active · reattached 4 lanes";
      }
    });
  }

  if (injectBtn) {
    injectBtn.addEventListener("click", () => {
      pauseAuto(true);
      const text = CONSTRAINTS[constraintIdx % CONSTRAINTS.length];
      constraintIdx += 1;
      if (constraintEl) {
        constraintEl.textContent = `Constraint: ${text}`;
        constraintEl.hidden = false;
      }
      if (steerStatus) {
        steerStatus.textContent = `Steered: ${text}`;
        steerStatus.dataset.tone = "cyan";
      }
      showBeat(2);
      announce(`Replaying fleet with constraint: ${text}`);
    });
  }

  stage.addEventListener("mouseenter", () => {
    if (playing) stopTimer();
  });

  stage.addEventListener("mouseleave", () => {
    if (!userPaused && !prefersReducedMotion()) {
      playing = true;
      startTimer();
    }
  });

  stage.addEventListener("focusin", () => {
    if (playing) stopTimer();
  });

  stage.addEventListener("focusout", (event) => {
    if (!stage.contains(event.relatedTarget) && !userPaused && !prefersReducedMotion()) {
      playing = true;
      startTimer();
    }
  });

  stage.addEventListener("keydown", (event) => {
    if (event.key === "ArrowRight") {
      event.preventDefault();
      pauseAuto(true);
      showBeat(activeBeat + 1, { focus: true });
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      pauseAuto(true);
      showBeat(activeBeat - 1, { focus: true });
    } else if (event.key === " ") {
      const target = event.target;
      const isControl =
        target instanceof HTMLElement &&
        target.matches("button, a, input, select, textarea") &&
        !target.matches("[data-beat-tab]");
      if (!isControl) {
        event.preventDefault();
        if (playing && !userPaused) pauseAuto(true);
        else resumeAuto();
      }
    }
  });

  /* Damped rAF pointer tilt + scroll-flattening */
  const hero = document.getElementById("hero-stage");
  if (hero && !coarsePointerQuery.matches) {
    let targetRx = 0;
    let targetRy = 0;
    let curRx = 0;
    let curRy = 0;
    let flatten = 1;
    let tiltRaf = 0;

    const updateFlatten = () => {
      const vh = window.innerHeight || 900;
      flatten = Math.max(0, 1 - window.scrollY / (vh * 0.55));
      if (!tiltRaf) tiltRaf = requestAnimationFrame(tickTilt);
    };

    const tickTilt = () => {
      const rxGoal = prefersReducedMotion() ? 0 : targetRx * flatten;
      const ryGoal = prefersReducedMotion() ? 0 : targetRy * flatten;
      curRx += (rxGoal - curRx) * 0.1;
      curRy += (ryGoal - curRy) * 0.1;
      stage.style.setProperty("--stage-rx", `${curRx.toFixed(2)}deg`);
      stage.style.setProperty("--stage-ry", `${curRy.toFixed(2)}deg`);
      if (Math.abs(rxGoal - curRx) > 0.02 || Math.abs(ryGoal - curRy) > 0.02) {
        tiltRaf = requestAnimationFrame(tickTilt);
      } else {
        tiltRaf = 0;
      }
    };

    hero.addEventListener("pointermove", (event) => {
      if (prefersReducedMotion() || event.pointerType === "touch") return;
      const rect = hero.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const nx = ((event.clientX - rect.left) / rect.width) * 2 - 1;
      const ny = ((event.clientY - rect.top) / rect.height) * 2 - 1;
      targetRx = -ny * 2.8;
      targetRy = nx * 3.6;
      if (!tiltRaf) tiltRaf = requestAnimationFrame(tickTilt);
    });

    hero.addEventListener("pointerleave", () => {
      targetRx = 0;
      targetRy = 0;
      if (!tiltRaf) tiltRaf = requestAnimationFrame(tickTilt);
    });

    window.addEventListener("scroll", updateFlatten, { passive: true });
    updateFlatten();
  }

  setMode("plain");
  if (prefersReducedMotion()) {
    showBeat(3);
    pauseAuto(true);
  } else {
    showBeat(0);
    syncPlayButton();
    startTimer();
  }
}

/* Home Guardrails Workbench: simulation playhead + diff flash */
function initGuardrailsWorkbench() {
  const wb = document.getElementById("guardrails-workbench");
  if (!wb) return;
  const runBtn = document.getElementById("wb-run-sim");
  let flashTimer = 0;
  let simTimer = 0;

  function triggerFlash() {
    if (prefersReducedMotion()) return;
    wb.classList.remove("is-flashing");
    void wb.offsetHeight;
    wb.classList.add("is-flashing");
    clearTimeout(flashTimer);
    flashTimer = setTimeout(() => wb.classList.remove("is-flashing"), 560);
  }

  function runSimulation() {
    wb.classList.remove("is-simulating");
    void wb.offsetHeight;
    wb.classList.add("is-simulating");
    clearTimeout(simTimer);
    simTimer = setTimeout(() => {
      wb.classList.remove("is-simulating");
      triggerFlash();
    }, prefersReducedMotion() ? 20 : 920);
  }

  wb.addEventListener("agyis:tabchange", () => {
    triggerFlash();
  });

  if (runBtn) {
    runBtn.addEventListener("click", () => {
      runSimulation();
      announce("Ran guardrail hook simulation.");
    });
  }
}

/* Home Proof: draggable + keyboard + scroll-scrubbed Rehab Prism Wipe */
function initRehabWipe() {
  const wipe = document.getElementById("rehab-wipe");
  const handle = document.getElementById("rehab-wipe-handle");
  if (!wipe || !handle) return;

  let pct = 52;
  let dragging = false;
  let userInteracted = false;

  function setPct(next) {
    pct = Math.max(12, Math.min(88, next));
    wipe.style.setProperty("--wipe", `${pct.toFixed(1)}%`);
    handle.setAttribute("aria-valuenow", String(Math.round(pct)));
  }

  function updateFromClientX(clientX) {
    const rect = wipe.getBoundingClientRect();
    if (rect.width <= 0) return;
    setPct(((clientX - rect.left) / rect.width) * 100);
  }

  wipe.addEventListener("pointerdown", (event) => {
    dragging = true;
    userInteracted = true;
    wipe.setPointerCapture?.(event.pointerId);
    updateFromClientX(event.clientX);
  });

  wipe.addEventListener("pointermove", (event) => {
    if (!dragging) return;
    updateFromClientX(event.clientX);
  });

  const endDrag = () => {
    dragging = false;
  };
  wipe.addEventListener("pointerup", endDrag);
  wipe.addEventListener("pointercancel", endDrag);

  handle.addEventListener("keydown", (event) => {
    let delta = 0;
    if (event.key === "ArrowLeft") delta = -4;
    else if (event.key === "ArrowRight") delta = 4;
    else if (event.key === "Home") {
      event.preventDefault();
      userInteracted = true;
      setPct(12);
      return;
    } else if (event.key === "End") {
      event.preventDefault();
      userInteracted = true;
      setPct(88);
      return;
    }
    if (delta !== 0) {
      event.preventDefault();
      userInteracted = true;
      setPct(pct + delta);
    }
  });

  /* Subtle one-way scroll scrub before the visitor drags manually */
  let scrollRaf = 0;
  const onScroll = () => {
    scrollRaf = 0;
    if (userInteracted || prefersReducedMotion()) return;
    const rect = wipe.getBoundingClientRect();
    const vh = window.innerHeight || 1;
    if (rect.bottom < 0 || rect.top > vh) return;
    const progress = Math.max(0, Math.min(1, (vh - rect.top) / (vh + rect.height)));
    setPct(32 + progress * 38);
  };

  window.addEventListener(
    "scroll",
    () => {
      if (!scrollRaf && !userInteracted && !prefersReducedMotion()) {
        scrollRaf = requestAnimationFrame(onScroll);
      }
    },
    { passive: true }
  );

  setPct(52);
}

/* Staggered below-the-fold reveals & animated numeric roll-ups */
function initRevealsAndCounters() {
  document.documentElement.classList.add("has-reveal");
  const reveals = Array.from(document.querySelectorAll(".reveal-up"));
  const counters = Array.from(document.querySelectorAll("[data-count-to]"));

  function runCounter(el) {
    if (el.dataset.counted === "1") return;
    el.dataset.counted = "1";
    const from = Number(el.dataset.countFrom ?? 0);
    const to = Number(el.dataset.countTo ?? 0);
    const decimals = Number(el.dataset.countDecimals ?? 0);
    const prefix = el.dataset.countPrefix || "";
    const suffix = el.dataset.countSuffix || "";

    if (prefersReducedMotion() || QA_SCREENSHOT || !Number.isFinite(from) || !Number.isFinite(to)) {
      el.textContent = `${prefix}${to.toFixed(decimals)}${suffix}`;
      return;
    }

    const start = performance.now();
    const duration = 680;
    const tick = (now) => {
      const t = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - t, 3);
      const val = from + (to - from) * eased;
      el.textContent = `${prefix}${decimals > 0 ? val.toFixed(decimals) : Math.round(val)}${suffix}`;
      if (t < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  if (prefersReducedMotion() || QA_SCREENSHOT || typeof IntersectionObserver !== "function") {
    for (const el of reveals) el.classList.add("is-visible");
    for (const el of counters) runCounter(el);
    return;
  }

  const revealObs = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          entry.target.classList.add("is-visible");
          revealObs.unobserve(entry.target);
        }
      }
    },
    { threshold: 0.08, rootMargin: "0px 0px -40px 0px" }
  );

  for (const el of reveals) revealObs.observe(el);

  const counterObs = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting && !entry.target.closest("[hidden]")) {
          runCounter(entry.target);
          counterObs.unobserve(entry.target);
        }
      }
    },
    { threshold: 0.25 }
  );

  for (const el of counters) counterObs.observe(el);

  document.addEventListener("agyis:tabchange", (event) => {
    const panel = event.detail?.panel;
    if (!panel) return;
    panel.querySelectorAll("[data-count-to]").forEach((el) => runCounter(el));
  });
}

/* Brand route: live stage light/dark toggle + interactive Type Specimen */
function initBrandSpecimen() {
  const stageToggle = document.querySelector("[data-brand-stage-toggle]");
  const markGrid = document.getElementById("brand-mark-grid");
  if (stageToggle && markGrid) {
    const buttons = Array.from(stageToggle.querySelectorAll("[data-tone]"));
    const stages = Array.from(markGrid.querySelectorAll("[data-stage-tone]"));
    for (const btn of buttons) {
      btn.addEventListener("click", () => {
        const tone = btn.dataset.tone === "dark" ? "dark" : "light";
        for (const other of buttons) {
          other.setAttribute("aria-pressed", String(other === btn));
        }
        for (const stage of stages) {
          stage.dataset.stageTone = tone;
        }
        syncSegmentedGroup(stageToggle);
      });
    }
  }

  const typeToggle = document.querySelector("[data-type-specimen-toggle]");
  const typeStage = document.getElementById("type-specimen-stage");
  const sampleEl = document.getElementById("type-specimen-sample");
  const labelEl = document.getElementById("type-specimen-label");
  const clockEl = document.getElementById("type-specimen-clock");

  if (typeToggle && typeStage && sampleEl && labelEl) {
    const SPECS = {
      display: {
        sample: "Your agents build. You pilot.",
        label: "Instrument Sans 700 · -0.035em",
      },
      body: {
        sample: "Deterministic hooks keep autonomous coding sessions fast, verifiable, and steerable across every repository.",
        label: "Instrument Sans 400 · 17px / 1.58",
      },
      mono: {
        sample: "agyis onboard . --verify  # 3,061 tests passed in 0.72s",
        label: "JetBrains Mono 500 · tabular-nums",
      },
    };

    const buttons = Array.from(typeToggle.querySelectorAll("[data-spec-val]"));
    for (const btn of buttons) {
      btn.addEventListener("click", () => {
        const key = btn.dataset.specVal || "display";
        const spec = SPECS[key] || SPECS.display;
        typeStage.dataset.spec = key;
        sampleEl.textContent = spec.sample;
        labelEl.textContent = spec.label;
        for (const other of buttons) {
          other.setAttribute("aria-pressed", String(other === btn));
        }
        syncSegmentedGroup(typeToggle);
      });
    }
  }

  if (clockEl && !prefersReducedMotion() && !QA_SCREENSHOT) {
    let ticks = 42 * 6000 + 1840;
    const pad = (n) => String(n).padStart(2, "0");
    setInterval(() => {
      ticks += 10;
      const hrs = Math.floor(ticks / 360000) % 24;
      const mins = Math.floor((ticks % 360000) / 6000);
      const secs = Math.floor((ticks % 6000) / 100);
      const cs = ticks % 100;
      clockEl.textContent = `${pad(hrs)}:${pad(mins)}:${pad(secs)}.${pad(cs)}`;
    }, 100);
  }
}

/* Hydrate live exported telemetry counts on any page declaring [data-metric] hooks */
async function initHomeMetrics() {
  const metricNodes = document.querySelectorAll("[data-metric]");
  if (metricNodes.length === 0) return;

  try {
    const [overview, eras, deep] = await Promise.all([
      fetchBundle("overview.json"),
      fetchBundle("eras.json"),
      fetchBundle("deep_metrics.json"),
    ]);

    const totals = overview?.totals || {};
    const comp = overview?.compaction_highlights || {};
    const inv = overview?.workspace_inventory || {};
    const proto = deep?.context_dynamics?.protobuf_token_summary || {};
    const inputTok = Number(proto.total_input_tokens || 0);
    const cacheTok = Number(proto.total_cache_read_tokens || 0);
    const totalPromptTok = inputTok + cacheTok;
    const cacheHitPct = totalPromptTok > 0 ? (cacheTok / totalPromptTok) * 100 : 0;

    const values = {
      total_sessions: formatInt(totals.total_sessions),
      total_steps: formatInt(totals.total_steps),
      total_tool_calls: formatInt(totals.total_tool_calls),
      adjusted_fail_rate_pct: formatPct(totals.adjusted_fail_rate_pct, 2),
      compaction_2kb_pct: formatPct(comp["2kb_savings_pct"], 2),
      eras_count: formatInt(Array.isArray(eras?.eras) ? eras.eras.length : 0),
      aff_score: `${Number(inv?.aff?.score ?? 100).toFixed(1)}/100`,
      aff_files: formatInt(inv?.aff?.scanned_files),
      skills_count: formatInt(inv?.skills?.count),
      roles_count: formatInt(inv?.agents?.roles_count),
      hooks_count: formatInt(inv?.hooks?.count),
      protobuf_cache_hit_pct: cacheHitPct > 0 ? formatPct(cacheHitPct, 2) : "",
      protobuf_total_tokens_b:
        totalPromptTok > 0 ? `${(totalPromptTok / 1e9).toFixed(2)}B` : "",
    };

    for (const node of metricNodes) {
      const key = node.getAttribute("data-metric");
      if (key && values[key]) {
        node.textContent = values[key];
      }
    }
  } catch {
    // Keep server-rendered static fallback numbers intact if fetch fails offline.
  }
}

/* Deterministic QA hooks (?p=<0..1>, ?screenshot=1, ?reducedMotion=1, window.__QA_TEXT_BOXES__) */
function collectVisibleTextBoxes() {
  const boxes = [];
  const selectors = "h1, h2, h3, p, a, button, li, summary, .metric-figure, .proof-figure-lg";
  const nodes = document.querySelectorAll(selectors);
  for (const el of nodes) {
    if (el.closest("[hidden], .sr-only, .visually-hidden, [aria-hidden='true']")) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) continue;
    if (rect.bottom < 0 || rect.top > window.innerHeight) continue;
    const text = (el.textContent || "").trim().replace(/\s+/g, " ");
    if (!text) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === "hidden" || cs.opacity === "0") continue;
    boxes.push({
      label: text.slice(0, 64),
      color: cs.color,
      fontSize: cs.fontSize,
      fontWeight: cs.fontWeight,
      x0: Math.round(rect.left),
      y0: Math.round(rect.top),
      x1: Math.round(rect.right),
      y1: Math.round(rect.bottom),
    });
  }
  return boxes;
}

async function initQaHooks() {
  if (QA_REDUCED_MOTION) {
    document.documentElement.classList.add("is-reduced-motion");
  }
  if (QA_SCREENSHOT) {
    document.documentElement.classList.add("is-screenshot");
    const loader = document.getElementById("stage-loader");
    if (loader) loader.style.display = "none";
  }

  if (QA_PROGRESS !== null) {
    const maxScroll = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
    window.scrollTo({ top: Math.round(maxScroll * QA_PROGRESS), behavior: "instant" });
  }

  if (QA_SCREENSHOT || QA_PROGRESS !== null) {
    const imgs = Array.from(document.querySelectorAll("img")).filter(
      (img) => !img.closest("[hidden]") && img.loading !== "lazy"
    );
    await Promise.race([
      Promise.all(
        imgs.map((img) =>
          img.complete && img.naturalWidth > 0
            ? Promise.resolve()
            : new Promise((resolve) => {
                img.addEventListener("load", resolve, { once: true });
                img.addEventListener("error", resolve, { once: true });
              })
        )
      ),
      new Promise((resolve) => setTimeout(resolve, 2500)),
    ]);
    try {
      await document.fonts?.ready;
    } catch {
      // Ignore font readiness rejection.
    }
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    if (QA_PROGRESS !== null) {
      const maxScroll = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
      window.scrollTo({ top: Math.round(maxScroll * QA_PROGRESS), behavior: "instant" });
      await new Promise((resolve) => requestAnimationFrame(resolve));
    }
    window.__QA_TEXT_BOXES__ = collectVisibleTextBoxes();
    if (QA_SCREENSHOT && document.body) {
      document.body.dataset.qaReady = "1";
      document.body.id = "screenshot-ready";
    }
  } else {
    window.__QA_TEXT_BOXES__ = collectVisibleTextBoxes();
  }
}

function bootSharedShell() {
  if (QA_REDUCED_MOTION) {
    document.documentElement.classList.add("is-reduced-motion");
  }
  initThemeToggle();
  document.querySelectorAll("[data-tabs]").forEach((el) => initTabs(el));
  initSegmented(document);
  initPopovers(document);
  bindCopyButtons(document);
  initHeaderScroll();
  initNavbar();
  initDepthStages();
  initTilt(document);
  initHeroSessionStage();
  initGuardrailsWorkbench();
  initRehabWipe();
  initRevealsAndCounters();
  initChartDraw(document);
  initBrandSpecimen();
  void initHomeMetrics();
  void initQaHooks();
}

window.AgyisSite = Object.freeze({
  getDataRoot,
  fetchBundle,
  formatInt,
  formatPct,
  escapeHtml,
  bindCopyButtons,
  initTabs,
  initSegmented,
  initPopovers,
  positionTooltip,
  initChartDraw,
  initTilt,
  announce,
  getActiveTheme,
});

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", bootSharedShell, { once: true });
} else {
  bootSharedShell();
}
