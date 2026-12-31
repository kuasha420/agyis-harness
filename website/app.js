const bundleCache = new Map();
const intFormatter = new Intl.NumberFormat("en-US");
const THEME_STORAGE_KEY = "color-scheme";
const SITE_ERA_STORAGE_KEY = "agyis-site-era";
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

const DARK_PALETTE = [
  [251, 113, 133], /* Regent Rose #fb7185 */
  [220, 20, 60],   /* Crimson Regent #dc143c */
  [42, 208, 137],  /* Emerald Check #2ad089 */
  [254, 205, 211], /* Rose Quartz #fecdd3 */
  [244, 114, 182], /* Prism Orchid #f472b6 */
];

const LIGHT_PALETTE = [
  [185, 16, 50],   /* Signal Carmine #b91032 */
  [159, 18, 57],   /* Rose Garnet #9f1239 */
  [225, 29, 72],   /* Refraction Rose #e11d48 */
  [136, 19, 55],   /* Deep Wine #881337 */
  [14, 117, 74],   /* Emerald #0e754a */
];

const AEGIS_DARK_PALETTE = [
  [99, 144, 255],  /* Orbital Aegis #6390ff */
  [27, 77, 255],   /* Signal Cobalt #1b4dff */
  [38, 208, 206],  /* Prism Cyan #26d0ce */
  [147, 197, 253], /* Frost Sky #93c5fd */
  [42, 208, 137],  /* Emerald Check #2ad089 */
];

const AEGIS_LIGHT_PALETTE = [
  [27, 77, 255],   /* Signal Cobalt #1b4dff */
  [11, 124, 132],  /* Deep Cyan #0b7c84 */
  [37, 99, 235],   /* Electric Blue #2563eb */
  [15, 32, 68],    /* Slate Navy #0f2044 */
  [14, 117, 74],   /* Emerald #0e754a */
];

const XRAY_DARK_PALETTE = [
  [45, 212, 191],  /* Phosphor Teal #2dd4bf */
  [14, 124, 116],  /* Deep Phosphor #0e7c74 */
  [103, 232, 249], /* Surgical Cyan #67e8f9 */
  [42, 208, 137],  /* Emerald Check #2ad089 */
  [245, 183, 79],  /* Signal Amber #f5b74f */
];

const XRAY_LIGHT_PALETTE = [
  [15, 118, 110],  /* Clinical Teal #0f766e */
  [14, 116, 144],  /* Deep Cyan #0e7490 */
  [13, 107, 100],  /* Surgical Teal #0d6b64 */
  [10, 31, 34],    /* Radiograph Ink #0a1f22 */
  [14, 117, 74],   /* Emerald #0e754a */
];

const SITE_THEME_PALETTES = {
  xray: {
    dark: XRAY_DARK_PALETTE,
    light: XRAY_LIGHT_PALETTE,
    dotDark: "rgba(103, 232, 249, ",
    dotLight: "rgba(15, 68, 72, ",
    optics: {
      beam: "#2dd4bf",
      planeSoft: "rgba(45, 212, 191, 0.12)",
      planeMid: "rgba(14, 124, 116, 0.45)",
      planeFade: "rgba(14, 124, 116, 0)",
      planeCore: (alpha) => `rgba(103, 232, 249, ${alpha})`,
      conduit: "rgba(45, 212, 191, 0.4)",
      packet: "#67e8f9",
      ring: "#0e7c74",
      wire: "#67e8f9",
    },
  },
  crimson: {
    dark: DARK_PALETTE,
    light: LIGHT_PALETTE,
    dotDark: "rgba(244, 186, 198, ",
    dotLight: "rgba(74, 25, 40, ",
    optics: {
      beam: "#fb7185",
      planeSoft: "rgba(251, 113, 133, 0.12)",
      planeMid: "rgba(220, 20, 60, 0.45)",
      planeFade: "rgba(220, 20, 60, 0)",
      planeCore: (alpha) => `rgba(251, 113, 133, ${alpha})`,
      conduit: "rgba(220, 20, 60, 0.4)",
      packet: "#fda4af",
      ring: "#dc143c",
      wire: "#fda4af",
    },
  },
  aegis: {
    dark: AEGIS_DARK_PALETTE,
    light: AEGIS_LIGHT_PALETTE,
    dotDark: "rgba(148, 178, 230, ",
    dotLight: "rgba(15, 32, 68, ",
    optics: {
      beam: "#6390ff",
      planeSoft: "rgba(99, 144, 255, 0.12)",
      planeMid: "rgba(27, 77, 255, 0.45)",
      planeFade: "rgba(27, 77, 255, 0)",
      planeCore: (alpha) => `rgba(38, 208, 206, ${alpha})`,
      conduit: "rgba(38, 208, 206, 0.4)",
      packet: "#93c5fd",
      ring: "#26d0ce",
      wire: "#26d0ce",
    },
  },
};

function readStoredSiteEra() {
  try {
    const val = localStorage.getItem(SITE_ERA_STORAGE_KEY);
    return val && Object.hasOwn(SITE_THEME_PALETTES, val) ? val : null;
  } catch {
    return null;
  }
}

function writeStoredSiteEra(era) {
  try {
    if (era && Object.hasOwn(SITE_THEME_PALETTES, era)) {
      localStorage.setItem(SITE_ERA_STORAGE_KEY, era);
    } else {
      localStorage.removeItem(SITE_ERA_STORAGE_KEY);
    }
  } catch {
    // Ignore storage access errors in private browsing.
  }
}

function isEraLockedRoute() {
  const body = document.body;
  if (!body) return false;
  return (
    body.dataset?.route === "regent" ||
    body.dataset?.route === "xray" ||
    body.classList.contains("regent-theme-lock") ||
    body.classList.contains("xray-theme-lock")
  );
}

function getSiteThemeName() {
  const body = document.body;
  if (body?.dataset?.route === "regent" || body?.classList?.contains("regent-theme-lock")) {
    return "crimson";
  }
  if (body?.dataset?.route === "xray" || body?.classList?.contains("xray-theme-lock")) {
    return "xray";
  }
  const raw = document.documentElement?.dataset?.siteTheme || readStoredSiteEra() || "xray";
  return Object.hasOwn(SITE_THEME_PALETTES, raw) ? raw : "xray";
}

function getSiteThemePack() {
  return SITE_THEME_PALETTES[getSiteThemeName()];
}

function syncEraSwitcherButtons(activeEra) {
  const buttons = document.querySelectorAll("[data-era-option]");
  for (const btn of buttons) {
    const val = btn.getAttribute("data-era-option");
    const isActive = val === activeEra;
    btn.classList.toggle("is-active", isActive);
    btn.setAttribute("aria-pressed", String(isActive));
  }
}

function initEraSwitcher() {
  const stored = readStoredSiteEra();
  const effectiveEra = getSiteThemeName();

  if (!isEraLockedRoute() && stored && document.documentElement) {
    document.documentElement.dataset.siteTheme = stored;
  }

  syncEraSwitcherButtons(effectiveEra);

  const switchers = document.querySelectorAll("[data-era-switcher]");
  for (const switcher of switchers) {
    if (switcher.dataset.eraBound === "1") continue;
    switcher.dataset.eraBound = "1";

    switcher.querySelectorAll("[data-era-option]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextEra = btn.getAttribute("data-era-option") || "xray";
        if (!Object.hasOwn(SITE_THEME_PALETTES, nextEra)) return;
        writeStoredSiteEra(nextEra);
        if (!isEraLockedRoute() && document.documentElement) {
          document.documentElement.dataset.siteTheme = nextEra;
        }
        syncEraSwitcherButtons(isEraLockedRoute() ? getSiteThemeName() : nextEra);
        dispatchThemeChange(getActiveTheme());
        announce(`Switched release-era preview to ${nextEra}`);
      });
    });
  }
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

/* Zero-CLS single-cell CSS Grid crossfade helper */
function setCrossfadePane(stackEl, activeEl) {
  if (!stackEl) return;
  const panes = Array.from(stackEl.children).filter((el) => el.classList.contains("crossfade-pane"));
  for (const pane of panes) {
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
  const tabs = Array.from(tablist ? tablist.querySelectorAll('[role="tab"]') : []);
  const panels = Array.from(root.querySelectorAll('[role="tabpanel"]')).filter((panel) =>
    tabs.some((t) => t.id === panel.getAttribute("aria-labelledby"))
  );
  if (!tablist || tabs.length === 0 || panels.length === 0) return null;

  root.dataset.tabsBound = "1";
  const supportsFocusGroup = Object.hasOwn(HTMLElement.prototype, "focusGroup");
  const isVertical = tablist.getAttribute("aria-orientation") === "vertical";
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

    const usesCrossfade = panels.every((p) => p.classList.contains("crossfade-pane"));
    for (const panel of panels) {
      const isTarget = panel === activePanel;
      if (usesCrossfade) {
        panel.classList.toggle("is-active", isTarget);
        panel.dataset.paneActive = String(isTarget);
        panel.toggleAttribute("inert", !isTarget);
        if (isTarget) {
          panel.removeAttribute("aria-hidden");
        } else {
          panel.setAttribute("aria-hidden", "true");
        }
      } else if (isTarget) {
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

    if (scroll && !isVertical && typeof nextTab.scrollIntoView === "function") {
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
          bubbles: true,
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
  selectTab(initialTab, { focus: false, scroll: false, notify: false });

  for (const tab of tabs) {
    tab.addEventListener("click", () => {
      selectTab(tab, { focus: false, scroll: true });
    });

    tab.addEventListener("keydown", (event) => {
      const index = tabs.indexOf(tab);
      let nextIndex = -1;

      if ((!isVertical && event.key === "ArrowRight") || (isVertical && event.key === "ArrowDown")) {
        nextIndex = (index + 1) % tabs.length;
      } else if ((!isVertical && event.key === "ArrowLeft") || (isVertical && event.key === "ArrowUp")) {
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
    if (
      typeof el.getTotalLength === "function" &&
      !el.style.getPropertyValue("--path-len") &&
      el.classList.contains("chart-draw")
    ) {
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

/* Real-time 60 FPS high-DPI HTML5 canvas optics engine aligned to Nano Banana beat plates */
function createHeroOpticsEngine(canvas) {
  if (!canvas) {
    return { setState() {}, renderOnce() {} };
  }
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    return { setState() {}, renderOnce() {} };
  }

  const state = {
    beat: 0,
    wire: false,
    wireAlpha: 0,
    intercept: "payment",
    fleetPaused: false,
    holdAlpha: 0,
    approveFlash: 0,
    visible: true,
  };

  let width = 1200;
  let height = 500;
  let rafId = 0;
  let lastTime = 0;
  let elapsed = 0;

  /* Deterministic pre-allocated particles (zero per-frame allocations) */
  const ribbonSeeds = Array.from({ length: 42 }, (_, i) => ({
    phase: i / 42,
    speed: 0.22 + (i % 7) * 0.035,
    amp: 4 + (i % 5) * 4.5,
    lane: i % 2 === 0 ? 1 : -1,
    size: 1.4 + (i % 4) * 0.7,
  }));

  const sparkSeeds = Array.from({ length: 34 }, (_, i) => ({
    phase: i / 34,
    speed: 0.55 + (i % 6) * 0.14,
    spread: ((i * 37) % 100) / 100 - 0.5,
    size: 1.5 + (i % 3) * 0.85,
  }));

  const conduitSeeds = Array.from({ length: 24 }, (_, i) => ({
    lane: i % 4,
    phase: (i * 0.17) % 1,
    speed: 0.24 + (i % 3) * 0.06,
  }));

  function resize() {
    const rect = canvas.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    width = rect.width;
    height = rect.height;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  /* Match object-fit: cover + 106% beat-plate box on 1344x756 plates */
  function mapPlate(nx, ny) {
    const imgRatio = 1344 / 756;
    const viewW = width * 1.06;
    const viewH = height * 1.06;
    const viewRatio = viewW / Math.max(1, viewH);
    let drawW;
    let drawH;
    let offX;
    let offY;
    if (viewRatio > imgRatio) {
      drawW = viewW;
      drawH = viewW / imgRatio;
      offX = (width - drawW) * 0.5;
      offY = (height - drawH) * 0.5;
    } else {
      drawH = viewH;
      drawW = viewH * imgRatio;
      offX = (width - drawW) * 0.5;
      offY = (height - drawH) * 0.5;
    }
    return { x: offX + nx * drawW, y: offY + ny * drawH, drawW, drawH };
  }

  function drawGlowDot(x, y, r, color, alpha) {
    const grad = ctx.createRadialGradient(x, y, 0, x, y, r * 4);
    grad.addColorStop(0, color);
    grad.addColorStop(1, "rgba(11, 7, 9, 0)");
    ctx.save();
    ctx.globalAlpha = alpha;
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(x, y, r * 4, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  function drawBeat0(t) {
    const entry = mapPlate(0, 0.45);
    const prism = mapPlate(0.57, 0.5);

    /* Converging focus rings around intake prism */
    for (let i = 0; i < 3; i += 1) {
      const p = (t * 0.42 + i / 3) % 1;
      const radius = 14 + (1 - p) * Math.min(width, height) * 0.24;
      ctx.save();
      ctx.strokeStyle = i % 2 === 0 ? "#dc143c" : "#fb7185";
      ctx.globalAlpha = p * (1 - p) * 1.65;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.arc(prism.x, prism.y, radius, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }

    /* Flowing crimson/rose particle ribbon */
    for (const s of ribbonSeeds) {
      const u = (t * s.speed + s.phase) % 1;
      const x = entry.x + (prism.x - entry.x) * u;
      const taper = 1 - u * 0.85;
      const y = entry.y + (prism.y - entry.y) * u + Math.sin(u * 10 - t * 3.2) * s.amp * taper * s.lane;
      const alpha = Math.sin(u * Math.PI) * 0.85;
      drawGlowDot(x, y, s.size, s.lane > 0 ? "#dc143c" : "#fb7185", alpha);
    }

    drawGlowDot(prism.x, prism.y, 4.5, "#fff1f2", 0.55 + Math.sin(t * 2.8) * 0.2);
  }

  function drawBeat1(t) {
    const entry = mapPlate(0, 0.23);
    const hub = mapPlate(0.36, 0.36);
    const exits = [0.12, 0.3, 0.5, 0.73].map((ny) => mapPlate(1.0, ny));
    const colors = ["#fb7185", "#dc143c", "#fda4af", "#2ad089"];

    /* Rotating double-hexagonal optical reticle */
    const r = Math.min(width, height) * 0.14;
    ctx.save();
    ctx.translate(hub.x, hub.y);
    for (let ring = 0; ring < 2; ring += 1) {
      ctx.save();
      ctx.rotate(t * (ring === 0 ? 0.35 : -0.5) + ring * 0.52);
      ctx.strokeStyle = ring === 0 ? "#dc143c" : "#fb7185";
      ctx.globalAlpha = ring === 0 ? 0.65 : 0.45;
      ctx.lineWidth = ring === 0 ? 2 : 1.25;
      ctx.beginPath();
      const rad = ring === 0 ? r : r * 0.68;
      for (let k = 0; k < 6; k += 1) {
        const a = (k * Math.PI) / 3;
        const px = Math.cos(a) * rad;
        const py = Math.sin(a) * rad;
        if (k === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.closePath();
      ctx.stroke();
      ctx.restore();
    }
    ctx.restore();

    /* Incoming beam */
    const optics = getSiteThemePack().optics;
    ctx.save();
    ctx.strokeStyle = optics.beam;
    ctx.globalAlpha = 0.55;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(entry.x, entry.y);
    ctx.lineTo(hub.x, hub.y);
    ctx.stroke();
    ctx.restore();

    /* 4 fanned perspective Bezier lanes with gliding packets */
    exits.forEach((ex, idx) => {
      const c1x = hub.x + (ex.x - hub.x) * 0.32;
      const c1y = hub.y + (ex.y - hub.y) * 0.12;
      const c2x = hub.x + (ex.x - hub.x) * 0.68;
      const c2y = ex.y;
      ctx.save();
      ctx.strokeStyle = colors[idx];
      ctx.globalAlpha = 0.38;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.moveTo(hub.x, hub.y);
      ctx.bezierCurveTo(c1x, c1y, c2x, c2y, ex.x, ex.y);
      ctx.stroke();
      ctx.restore();

      for (let p = 0; p < 2; p += 1) {
        const u = (t * 0.38 + idx * 0.19 + p * 0.5) % 1;
        const inv = 1 - u;
        const bx = inv * inv * inv * hub.x + 3 * inv * inv * u * c1x + 3 * inv * u * u * c2x + u * u * u * ex.x;
        const by = inv * inv * inv * hub.y + 3 * inv * inv * u * c1y + 3 * inv * u * u * c2y + u * u * u * ex.y;
        drawGlowDot(bx, by, 2.8, colors[idx], Math.sin(u * Math.PI) * 0.92);
      }
    });
  }

  function drawBeat2(t) {
    const ys = [0.28, 0.4, 0.52, 0.64];
    const left = mapPlate(0.08, 0.5).x;
    const right = mapPlate(0.93, 0.5).x;
    const fence = mapPlate(0.57, 0.5).x;

    /* 4 synchronized horizontal energy conduits */
    const optics = getSiteThemePack().optics;
    for (const ny of ys) {
      const y = mapPlate(0.5, ny).y;
      const grad = ctx.createLinearGradient(left, y, right, y);
      grad.addColorStop(0, optics.planeSoft);
      grad.addColorStop(0.5, optics.planeMid);
      grad.addColorStop(1, "rgba(42, 208, 137, 0.18)");
      ctx.save();
      ctx.strokeStyle = grad;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(left, y);
      ctx.lineTo(right, y);
      ctx.stroke();
      ctx.restore();
    }

    for (const s of conduitSeeds) {
      const u = (t * s.speed + s.phase) % 1;
      const x = left + (right - left) * u;
      const y = mapPlate(0.5, ys[s.lane]).y;
      const verified = x > fence;
      drawGlowDot(x, y, 2.5, verified ? "#2ad089" : optics.packet, Math.sin(u * Math.PI) * 0.85);
    }

    /* Shimmering vertical verification plane at x~57% */
    const pulse = 0.45 + Math.sin(t * 2.4) * 0.2;
    const vGrad = ctx.createLinearGradient(fence, 0, fence, height);
    vGrad.addColorStop(0, optics.planeFade);
    vGrad.addColorStop(0.5, optics.planeCore(pulse.toFixed(2)));
    vGrad.addColorStop(1, optics.planeFade);
    ctx.save();
    ctx.strokeStyle = vGrad;
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(fence, height * 0.1);
    ctx.lineTo(fence, height * 0.86);
    ctx.stroke();
    ctx.restore();
  }

  function drawBeat3(t) {
    const impact = mapPlate(0.33, 0.44);
    const conduitStart = mapPlate(0.52, 0.5);
    const conduitEnd = mapPlate(1.0, 0.5);
    const isFake = state.intercept === "fake";
    const isLoop = state.intercept === "loop";
    const sparkColor = isFake ? "#ff6b6b" : isLoop ? "#fb923c" : "#f59e0b";
    const speedMul = isLoop ? 1.55 : isFake ? 1.25 : 1.0;

    /* Incoming anomaly sparks deflecting off angled barrier left face */
    for (const s of sparkSeeds) {
      const u = (t * s.speed * speedMul + s.phase) % 1;
      let sx;
      let sy;
      if (u < 0.48) {
        const k = u / 0.48;
        sx = impact.x * k;
        sy = impact.y + s.spread * (isLoop ? Math.sin(k * 9) * 90 : 120) * (1 - k * 0.5);
      } else {
        const k = (u - 0.48) / 0.52;
        sx = impact.x - k * (isFake ? 130 : 95) * (0.4 + Math.abs(s.spread));
        sy = impact.y + s.spread * 240 * k - (1 - k) * 18;
      }
      drawGlowDot(sx, sy, s.size, sparkColor, (1 - Math.abs(u - 0.5) * 1.9) * 0.9);
    }

    /* Shimmering impact ripple arcs */
    for (let i = 0; i < 3; i += 1) {
      const p = (t * 0.9 * speedMul + i / 3) % 1;
      ctx.save();
      ctx.strokeStyle = sparkColor;
      ctx.globalAlpha = (1 - p) * 0.72;
      ctx.lineWidth = isFake ? 1.4 : 2;
      if (isFake) ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.arc(impact.x, impact.y, 12 + p * 68, Math.PI * 0.62, Math.PI * 1.38);
      ctx.stroke();
      ctx.restore();
    }

    /* Calm verified emerald/accent packets gliding right */
    const optics = getSiteThemePack().optics;
    ctx.save();
    ctx.strokeStyle = optics.conduit;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(conduitStart.x, conduitStart.y);
    ctx.lineTo(conduitEnd.x, conduitEnd.y);
    ctx.stroke();
    ctx.restore();

    for (let i = 0; i < 6; i += 1) {
      const u = (t * 0.34 + i / 6) % 1;
      const px = conduitStart.x + (conduitEnd.x - conduitStart.x) * u;
      drawGlowDot(px, conduitStart.y, 2.8, "#2ad089", Math.sin(u * Math.PI) * 0.9);
    }
  }

  function drawBeat4(t) {
    const center = mapPlate(0.5, 0.43);
    const rx = center.drawW * 0.22;
    const ry = center.drawH * 0.25;
    const spin = state.fleetPaused ? 0 : t * 0.48;
    const arcColor = state.holdAlpha > 0.5 ? "#f59e0b" : "#2ad089";

    /* Calibrated concentric rotary horizon telemetry ellipse */
    ctx.save();
    ctx.translate(center.x, center.y);
    ctx.strokeStyle = arcColor;
    ctx.globalAlpha = 0.68;
    ctx.lineWidth = 2.4;
    ctx.beginPath();
    ctx.ellipse(0, 0, rx, ry, 0, spin, spin + Math.PI * (state.holdAlpha > 0.5 ? 1.9 : 1.15));
    ctx.stroke();

    ctx.strokeStyle = getSiteThemePack().optics.ring;
    ctx.globalAlpha = 0.38;
    ctx.lineWidth = 1.25;
    ctx.setLineDash([3, 9]);
    ctx.beginPath();
    ctx.ellipse(0, 0, rx * 1.12, ry * 1.12, 0, -spin * 0.6, -spin * 0.6 + Math.PI * 2);
    ctx.stroke();
    ctx.setLineDash([]);

    /* Expanding emerald confirmation ring on Approve & Ship */
    if (state.approveFlash > 0.01) {
      const expand = 1 + (1 - state.approveFlash) * 0.55;
      ctx.strokeStyle = "#2ad089";
      ctx.globalAlpha = state.approveFlash * 0.9;
      ctx.lineWidth = 3.5;
      ctx.beginPath();
      ctx.ellipse(0, 0, rx * expand, ry * expand, 0, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.restore();
  }

  function drawWireAnchors(t) {
    if (state.wireAlpha < 0.02) return;
    const anchors =
      state.beat === 0
        ? [mapPlate(0.57, 0.5)]
        : state.beat === 1
          ? [mapPlate(0.36, 0.36)]
          : state.beat === 2
            ? [mapPlate(0.57, 0.4), mapPlate(0.57, 0.52)]
            : state.beat === 3
              ? [mapPlate(0.33, 0.44), mapPlate(0.72, 0.5)]
              : [mapPlate(0.5, 0.43)];

    ctx.save();
    ctx.globalAlpha = state.wireAlpha * (0.65 + Math.sin(t * 4) * 0.2);
    ctx.strokeStyle = getSiteThemePack().optics.wire;
    ctx.lineWidth = 1.2;
    for (const pt of anchors) {
      ctx.beginPath();
      ctx.arc(pt.x, pt.y, 11, 0, Math.PI * 2);
      ctx.moveTo(pt.x - 16, pt.y);
      ctx.lineTo(pt.x - 7, pt.y);
      ctx.moveTo(pt.x + 7, pt.y);
      ctx.lineTo(pt.x + 16, pt.y);
      ctx.stroke();
    }
    ctx.restore();
  }

  function renderFrame(dt) {
    elapsed += dt;
    state.wireAlpha += ((state.wire ? 1 : 0) - state.wireAlpha) * Math.min(1, dt * 8);
    state.holdAlpha += ((state.fleetPaused ? 1 : 0) - state.holdAlpha) * Math.min(1, dt * 6);
    if (state.approveFlash > 0) {
      state.approveFlash = Math.max(0, state.approveFlash - dt * 1.15);
    }

    ctx.clearRect(0, 0, width, height);
    if (state.beat === 0) drawBeat0(elapsed);
    else if (state.beat === 1) drawBeat1(elapsed);
    else if (state.beat === 2) drawBeat2(elapsed);
    else if (state.beat === 3) drawBeat3(elapsed);
    else drawBeat4(elapsed);
    drawWireAnchors(elapsed);
  }

  function loop(now) {
    rafId = 0;
    if (!state.visible || prefersReducedMotion()) return;
    const dt = lastTime ? Math.min(0.05, (now - lastTime) / 1000) : 0.016;
    lastTime = now;
    renderFrame(dt);
    rafId = requestAnimationFrame(loop);
  }

  function start() {
    if (prefersReducedMotion()) {
      renderFrame(0.016);
      return;
    }
    if (!rafId && state.visible) {
      lastTime = 0;
      rafId = requestAnimationFrame(loop);
    }
  }

  resize();
  if (typeof ResizeObserver === "function") {
    new ResizeObserver(() => {
      resize();
      if (prefersReducedMotion()) renderFrame(0.016);
    }).observe(canvas);
  }

  if (typeof IntersectionObserver === "function") {
    new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          state.visible = entry.isIntersecting;
          if (state.visible) start();
        }
      },
      { threshold: 0.02 }
    ).observe(canvas);
  }

  window.addEventListener("agyis-theme-change", () => {
    if (prefersReducedMotion()) renderFrame(0.016);
  });

  start();

  return {
    setState(patch) {
      Object.assign(state, patch);
      if (prefersReducedMotion()) renderFrame(0.016);
      else start();
    },
    renderOnce() {
      resize();
      renderFrame(0.016);
    },
  };
}

/* Zero-CLS audience typewriter eyebrow on Hero stage */
function initHeroTypewriter() {
  const el = document.getElementById("hero-typewriter-text");
  if (!el) return;

  const PHRASES = [
    "For vibecoders,",
    "For solo builders,",
    "For mom-and-pop dev shops,",
    "For staff engineers,",
    "For reverse engineers,",
    "For multi-agent fleets,",
  ];

  el.textContent = PHRASES[0];
  if (prefersReducedMotion() || QA_SCREENSHOT) return;

  let phraseIdx = 0;
  let charCount = PHRASES[0].length;
  let deleting = false;
  let timerId = 0;
  let active = true;

  function tick() {
    if (!active || prefersReducedMotion() || QA_SCREENSHOT) {
      el.textContent = PHRASES[0];
      return;
    }

    const current = PHRASES[phraseIdx];
    let delay = 44;

    if (!deleting) {
      if (charCount < current.length) {
        charCount += 1;
        el.textContent = current.slice(0, charCount);
        delay = charCount >= current.length ? 1850 : 42;
        if (charCount >= current.length) deleting = true;
      } else {
        deleting = true;
        delay = 1850;
      }
    } else if (charCount > 0) {
      charCount -= 1;
      el.textContent = current.slice(0, charCount);
      delay = charCount === 0 ? 220 : 24;
      if (charCount === 0) {
        deleting = false;
        phraseIdx = (phraseIdx + 1) % PHRASES.length;
      }
    }

    timerId = setTimeout(tick, delay);
  }

  timerId = setTimeout(() => {
    deleting = true;
    tick();
  }, 1900);

  if (typeof reducedMotionQuery.addEventListener === "function") {
    reducedMotionQuery.addEventListener("change", () => {
      if (prefersReducedMotion()) {
        active = false;
        clearTimeout(timerId);
        el.textContent = PHRASES[0];
      }
    });
  }
}

/* Home Hero: 5-Beat Cinema Stage + zero-CLS Plain/Wire HUD lens + 60 FPS canvas */
function initHeroSessionStage() {
  const stage = document.getElementById("session-stage");
  if (!stage) return;

  const BEAT_MS = 2800;
  const captionStack = document.getElementById("cinema-caption-stack");
  const consoleDeck = document.getElementById("cinema-console-deck");
  const plates = Array.from(stage.querySelectorAll("[data-beat-plate]"));
  const panels = Array.from(stage.querySelectorAll("[data-beat]"));
  const tabs = Array.from(stage.querySelectorAll("[data-beat-tab]"));
  const playBtn = document.getElementById("stage-play-btn");
  const playLabel = playBtn?.querySelector("[data-play-label]");
  const modeButtons = Array.from(stage.querySelectorAll("[data-mode-val]"));
  const modeGroup = stage.querySelector("[data-stage-mode]");
  const teleBadge = document.getElementById("cinema-tele-badge");
  const teleCtx = document.getElementById("cinema-tele-ctx");
  const teleCache = document.getElementById("cinema-tele-cache");
  const teleRate = document.getElementById("cinema-tele-rate");
  const ribbonSegs = Object.fromEntries(
    Array.from(stage.querySelectorAll("#cinema-mini-ribbon [data-seg]")).map((el) => [
      el.getAttribute("data-seg"),
      el,
    ])
  );
  const presetButtons = Array.from(stage.querySelectorAll("[data-prompt-preset]"));
  const promptCaptionTitle = document.getElementById("prompt-caption-title");
  const promptCaptionSub = document.getElementById("prompt-caption-sub");
  const promptWireText = document.getElementById("prompt-wire-text");
  const laneButtons = Array.from(stage.querySelectorAll("[data-fleet-lane]"));
  const reviewBtn = document.getElementById("hero-review-btn");
  const interceptButtons = Array.from(stage.querySelectorAll("[data-intercept]"));
  const interceptGroup = stage.querySelector("[data-intercepts]");
  const blockedEl = document.getElementById("guardrail-blocked");
  const patchedEl = document.getElementById("guardrail-patched");
  const guardrailWireEl = document.getElementById("guardrail-wire");
  const guardrailWireSub = document.getElementById("guardrail-wire-sub");
  const steerStatus = document.getElementById("steer-status");
  const steerSub = document.getElementById("steer-sub");
  const steerWire = document.getElementById("steer-wire");
  const steerWireSub = document.getElementById("steer-wire-sub");
  const approveBtn = document.getElementById("steer-approve");
  const pauseBtn = document.getElementById("steer-pause");
  const pauseGlyph = pauseBtn?.querySelector(".steer-pause-glyph");
  const pauseLabel = pauseBtn?.querySelector("[data-pause-label]");
  const injectBtn = document.getElementById("steer-inject");
  const constraintEl = document.getElementById("fleet-constraint");
  const wireConstraintEl = document.getElementById("fleet-wire-constraint");
  const wireHudReadout = document.getElementById("wire-hud-readout");

  const optics = createHeroOpticsEngine(document.getElementById("hero-optics-canvas"));

  const TELEMETRY = [
    {
      badge: "PrePrompt · route:auto",
      tone: "cobalt",
      ctx: "ctx 3.5%",
      cache: "Cache 14k",
      rate: "1.1k tok/m",
      segs: { cobalt: 5, cyan: 4, emerald: 8, amber: 1, coral: 0 },
    },
    {
      badge: "Hook Json PreInvocation > · 14s",
      tone: "cyan",
      ctx: "ctx 19.4%",
      cache: "Cache 82k",
      rate: "2.4k tok/m",
      segs: { cobalt: 10, cyan: 9, emerald: 17, amber: 4, coral: 0 },
    },
    {
      badge: "share · worktree · 30 Child Subagents",
      tone: "cobalt",
      ctx: "ctx 46.8%",
      cache: "Cache 214k",
      rate: "3.6k tok/m",
      segs: { cobalt: 14, cyan: 18, emerald: 24, amber: 8, coral: 1 },
    },
    {
      badge: "$ ./agyis test --mutation --staged · 20/20 KILLED",
      tone: "emerald",
      ctx: "ctx 69.7%",
      cache: "Cache 353k",
      rate: "4.2k tok/m",
      segs: { cobalt: 14, cyan: 18, emerald: 25, amber: 11, coral: 7 },
    },
    {
      badge: "Compaction Checkpoint #2 · 45 ms",
      tone: "emerald",
      ctx: "ctx 31.2%",
      cache: "Cache 198k",
      rate: "0.8k tok/m",
      segs: { cobalt: 8, cyan: 9, emerald: 19, amber: 3, coral: 0 },
    },
  ];

  const DEFAULT_PROMPT = {
    title: '"Add Stripe webhook verification and upgrade-safe checkout tests."',
    sub: "Scoped request enters the planner prism.",
    wire: "root /c/9bbbcf1e · ctx 18k/512k (3.5%) · route: auto",
    badge: "PrePrompt · route:auto",
  };

  const PROMPT_PRESETS = {
    grill: {
      title: '"/grill-me on migrating checkout webhooks without double-charging retries."',
      sub: "Interactive interview resolves edge cases before edits start.",
      wire: "root /c/9bbbcf1e · preset: /grill-me · route: interview",
      badge: "PrePrompt · /grill-me interview",
    },
    crosstalk: {
      title: '"/crosstalk hand off failing checkout tests to a clean reviewer thread."',
      sub: "Sanitized baton moves cleanly with author-verifier separation.",
      wire: "root /c/9bbbcf1e · preset: /crosstalk · protocol: CROSSTALK-V1",
      badge: "PrePrompt · /crosstalk baton",
    },
    reops: {
      title: '"/re-ops quarantine legacy binary and map packet framing in a ledger."',
      sub: "Untrusted artifacts stay isolated inside .dirtyroom with SHA-256 evidence.",
      wire: "root /c/9bbbcf1e · preset: /re-ops · gate: PSL-RE-001",
      badge: "PrePrompt · /re-ops quarantine",
    },
  };

  const FLEET_LANES = {
    builder: "Builder edits in an isolated worktree with zero self-approval.",
    reviewer: "Reviewer audits diffs read-only and cannot modify product files.",
    custodian: "Custodian runs staged mutation gates and owns clean local commits.",
    auditor: "Auditor verifies Gate 2 fitness and signs off independent test runs.",
  };

  const INTERCEPTS = {
    payment: {
      blocked: "Blocked unverified webhook replay before merge.",
      patched: "BLOCKED 12 surviving mutants -> 20/20 KILLED · APPROVED.",
      wire: "PreCommit · ./agyis test --mutation --staged -> 20/20 killed",
      wireSub: "aegis barrier deflected anomaly at gate before merge",
      badge: "$ ./agyis test --mutation --staged · 20/20 KILLED",
    },
    fake: {
      blocked: "Rejected tautology assertion hiding broken refund.",
      patched: "BLOCKED 3 mock-only checks -> 20/20 KILLED · APPROVED.",
      wire: "Stop · ./agyis verify --anti-synthetic -> 20/20 killed",
      wireSub: "replaced tautology check with real fixture verification",
      badge: "$ ./agyis verify --anti-synthetic · 20/20 KILLED",
    },
    loop: {
      blocked: "Stopped fourth identical file read immediately.",
      patched: "BLOCKED 4th identical read -> pivoted cleanly to line slice.",
      wire: "PreToolUse · decision: deny · repeat 4/3 -> pivoted",
      wireSub: "anti-loop hook halted thrashing without burning context",
      badge: "$ agyis hook anti-loop --window 15 · PIVOTED",
    },
  };

  const WIRE_READOUTS = [
    "/c/9bbbcf1e · ctx 18k/512k (3.5%)",
    "/c/9bbbcf1e · route B · 4 lanes",
    "/c/9bbbcf1e · 30 subagents · RO lock",
    "/c/9bbbcf1e · ctx 69.7% · Cache 353k",
    "/c/9bbbcf1e · checkpoint #2 · 45 ms",
  ];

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
  let reviewOpen = false;
  let activePreset = null;
  let activeIntercept = "payment";
  let constraintIdx = 0;
  let handoffPulseTimer = 0;

  stage.style.setProperty("--beat-ms", `${BEAT_MS}ms`);

  function setMode(mode) {
    const isWire = mode === "wire";
    stage.dataset.mode = isWire ? "wire" : "plain";
    for (const btn of modeButtons) {
      btn.setAttribute("aria-pressed", String(btn.dataset.modeVal === stage.dataset.mode));
    }
    for (const panel of panels) {
      const plainPane = panel.querySelector(".mode-plain");
      const wirePane = panel.querySelector(".mode-wire");
      const modeStack = plainPane?.parentElement;
      if (modeStack) {
        setCrossfadePane(modeStack, isWire ? wirePane : plainPane);
      }
    }
    optics.setState({ wire: isWire });
    syncSegmentedGroup(modeGroup);
  }

  function resolveTelemetryBadge(index) {
    const snap = TELEMETRY[index] || TELEMETRY[0];
    if (index === 0 && activePreset && PROMPT_PRESETS[activePreset]) {
      return { text: PROMPT_PRESETS[activePreset].badge, tone: "cobalt" };
    }
    if (index === 3 && INTERCEPTS[activeIntercept]) {
      return { text: INTERCEPTS[activeIntercept].badge, tone: "emerald" };
    }
    if (index === 4 && fleetPaused) {
      return { text: "Paused · 0 workers killed · 45 ms checkpoint", tone: "amber" };
    }
    return { text: snap.badge, tone: snap.tone };
  }

  function updateTelemetryBar(index) {
    const snap = TELEMETRY[index] || TELEMETRY[0];
    if (teleBadge) {
      const b = resolveTelemetryBadge(index);
      teleBadge.textContent = b.text;
      teleBadge.dataset.tone = b.tone;
    }
    if (teleCtx) teleCtx.textContent = snap.ctx;
    if (teleCache) teleCache.textContent = snap.cache;
    if (teleRate) teleRate.textContent = snap.rate;
    let offset = 0;
    for (const [key, pct] of Object.entries(snap.segs)) {
      const seg = ribbonSegs[key];
      if (seg) {
        seg.style.setProperty("--seg-x", `${offset}%`);
        seg.style.setProperty("--seg-s", (pct / 100).toFixed(3));
      }
      offset += pct;
    }
  }

  function showBeat(index, { focus = false } = {}) {
    activeBeat = ((index % panels.length) + panels.length) % panels.length;
    setCrossfadePane(captionStack, panels[activeBeat]);
    for (let i = 0; i < panels.length; i += 1) {
      const isCurrent = i === activeBeat;
      plates[i]?.classList.toggle("is-active", isCurrent);
      tabs[i]?.setAttribute("aria-selected", String(isCurrent));
      if (tabs[i]) tabs[i].tabIndex = isCurrent ? 0 : -1;
    }
    updateTelemetryBar(activeBeat);
    if (wireHudReadout) {
      wireHudReadout.textContent = WIRE_READOUTS[activeBeat] || WIRE_READOUTS[0];
    }
    optics.setState({ beat: activeBeat });
    if (focus && tabs[activeBeat]) {
      tabs[activeBeat].focus({ preventScroll: true });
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
    if (document.hidden || prefersReducedMotion() || userPaused || !playing) return;
    stage.classList.add("is-playing");
    timerId = setInterval(() => {
      showBeat(activeBeat + 1);
    }, BEAT_MS);
  }

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopTimer();
    } else if (!userPaused && playing && !prefersReducedMotion()) {
      startTimer();
    }
  });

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
      if (playing && !userPaused) pauseAuto(true);
      else resumeAuto();
    });
  }

  for (const btn of presetButtons) {
    btn.addEventListener("click", () => {
      pauseAuto(true);
      const key = btn.dataset.promptPreset || "";
      activePreset = activePreset === key ? null : key;
      const spec = (activePreset && PROMPT_PRESETS[activePreset]) || DEFAULT_PROMPT;
      for (const other of presetButtons) {
        const isOn = other.dataset.promptPreset === activePreset;
        other.setAttribute("aria-pressed", String(isOn));
        other.classList.toggle("is-active", isOn);
      }
      if (promptCaptionTitle) promptCaptionTitle.textContent = spec.title;
      if (promptCaptionSub) promptCaptionSub.textContent = spec.sub;
      if (promptWireText) promptWireText.textContent = spec.wire;
      updateTelemetryBar(activeBeat);
      announce(activePreset ? `Selected prompt preset ${btn.textContent.trim()}.` : "Restored default prompt.");
    });
  }

  for (const btn of laneButtons) {
    btn.addEventListener("click", () => {
      pauseAuto(true);
      const key = btn.dataset.fleetLane || "builder";
      const summary = FLEET_LANES[key] || FLEET_LANES.builder;
      for (const other of laneButtons) {
        const isOn = other === btn;
        other.setAttribute("aria-pressed", String(isOn));
        other.classList.toggle("is-active", isOn);
      }
      if (constraintEl) constraintEl.textContent = summary;
      announce(summary);
    });
  }

  for (const btn of interceptButtons) {
    btn.addEventListener("click", () => {
      pauseAuto(true);
      const key = btn.dataset.intercept || "payment";
      activeIntercept = key;
      const item = INTERCEPTS[key] || INTERCEPTS.payment;
      for (const other of interceptButtons) {
        other.setAttribute("aria-pressed", String(other === btn));
      }
      if (blockedEl) blockedEl.textContent = item.blocked;
      if (patchedEl) patchedEl.textContent = item.patched;
      if (guardrailWireEl) guardrailWireEl.textContent = item.wire;
      if (guardrailWireSub) guardrailWireSub.textContent = item.wireSub;
      updateTelemetryBar(activeBeat);
      optics.setState({ intercept: key });
      syncSegmentedGroup(interceptGroup);
    });
  }

  function syncPauseControl() {
    if (!pauseBtn) return;
    pauseBtn.setAttribute("aria-pressed", String(fleetPaused));
    if (pauseGlyph) pauseGlyph.textContent = fleetPaused ? "\u25B6" : "\u25A0";
    if (pauseLabel) pauseLabel.textContent = fleetPaused ? "Resume" : "Pause";
  }

  function setReviewState(open) {
    reviewOpen = open;
    if (!reviewBtn) return;
    reviewBtn.setAttribute("aria-pressed", String(open));
    reviewBtn.classList.toggle("is-active", open);
    if (open) {
      if (steerStatus) {
        steerStatus.textContent = "Diff preview: 3 files (+84 -12)";
        steerStatus.dataset.tone = "cyan";
      }
      if (steerSub) {
        steerSub.textContent = "webhooks.py +52 -8 · test_checkout.py +32 -4 · 0 unverified lines.";
      }
      if (steerWireSub) {
        steerWireSub.textContent = "diff open · webhooks.py (+52/-8), test_checkout.py (+32/-4)";
      }
    } else {
      if (steerStatus) {
        steerStatus.textContent = fleetPaused
          ? "Fleet paused · 45 ms checkpoint saved."
          : "Ready for your decision.";
        steerStatus.dataset.tone = fleetPaused ? "warn" : "";
      }
      if (steerSub) {
        steerSub.textContent = fleetPaused
          ? "Frozen · 0 workers killed · Compaction Checkpoint #2 sealed."
          : "0 workers killed · verified commit db0a4e5 awaits your signal.";
      }
      if (steerWireSub) {
        steerWireSub.textContent = fleetPaused
          ? "state: paused · 0 workers killed"
          : "human-in-command · [CROSSTALK-V1] ready";
      }
    }
  }

  if (reviewBtn) {
    reviewBtn.addEventListener("click", () => {
      pauseAuto(true);
      setReviewState(!reviewOpen);
    });
  }

  if (approveBtn) {
    approveBtn.addEventListener("click", () => {
      pauseAuto(true);
      fleetPaused = false;
      syncPauseControl();
      setReviewState(false);
      if (steerStatus) {
        steerStatus.textContent = "Verified commit db0a4e5 · 3,906 tests passed.";
        steerStatus.dataset.tone = "pass";
      }
      if (steerSub) steerSub.textContent = "0 workers killed · Compaction Checkpoint #2 archived cleanly.";
      if (steerWire) steerWire.textContent = "gate: PASS · commit db0a4e5 · 3,906/3,906";
      if (steerWireSub) steerWireSub.textContent = "[GATE-2] PASS · verified commit db0a4e5";
      if (teleBadge) {
        teleBadge.textContent = "[GATE-2] PASS · commit db0a4e5";
        teleBadge.dataset.tone = "emerald";
      }
      optics.setState({ approveFlash: 1, fleetPaused: false });
      announce("Approved and verified commit db0a4e5 with 3,906 tests passed.");
    });
  }

  if (pauseBtn) {
    pauseBtn.addEventListener("click", () => {
      pauseAuto(true);
      fleetPaused = !fleetPaused;
      syncPauseControl();
      reviewOpen = false;
      if (reviewBtn) {
        reviewBtn.setAttribute("aria-pressed", "false");
        reviewBtn.classList.remove("is-active");
      }
      if (steerStatus) {
        steerStatus.textContent = fleetPaused
          ? "Fleet paused · 45 ms checkpoint saved."
          : "Warm resume complete · four lanes restored.";
        steerStatus.dataset.tone = fleetPaused ? "warn" : "cyan";
      }
      if (steerSub) {
        steerSub.textContent = fleetPaused
          ? "Frozen · 0 workers killed · working trees preserved cleanly."
          : "4 isolated lanes reattached · ready for your signal.";
      }
      if (steerWire) {
        steerWire.textContent = fleetPaused
          ? "state: paused · 0 workers killed · checkpoint 45 ms"
          : "state: active · reattached 4 lanes";
      }
      if (steerWireSub) {
        steerWireSub.textContent = fleetPaused
          ? "state: paused · 0 killed · press Resume anytime"
          : "human-in-command · [CROSSTALK-V1] ready";
      }
      updateTelemetryBar(activeBeat);
      optics.setState({ fleetPaused });
    });
  }

  if (injectBtn) {
    injectBtn.addEventListener("click", () => {
      pauseAuto(true);
      fleetPaused = false;
      syncPauseControl();
      reviewOpen = false;
      if (reviewBtn) {
        reviewBtn.setAttribute("aria-pressed", "false");
        reviewBtn.classList.remove("is-active");
      }
      const text = CONSTRAINTS[constraintIdx % CONSTRAINTS.length];
      constraintIdx += 1;
      const hopNum = ((constraintIdx - 1) % 2) + 1;
      if (constraintEl) constraintEl.textContent = `Constraint active: ${text}`;
      if (wireConstraintEl) wireConstraintEl.textContent = `constraint: "${text}"`;
      if (steerStatus) {
        steerStatus.textContent = `Steered: ${text}`;
        steerStatus.dataset.tone = "cyan";
      }
      if (steerSub) steerSub.textContent = `[CROSSTALK-V1] hop ${hopNum}/2 · constraint forwarded to Builder lane.`;
      if (steerWire) steerWire.textContent = `[CROSSTALK-V1] hop ${hopNum}/2 · "${text}"`;
      if (steerWireSub) steerWireSub.textContent = `handoff pulse dispatched · select Steer to cycle`;
      if (teleBadge) {
        teleBadge.textContent = `[CROSSTALK-V1] hop ${hopNum}/2 · steered`;
        teleBadge.dataset.tone = "cyan";
      }
      if (consoleDeck && !prefersReducedMotion()) {
        consoleDeck.classList.remove("is-handoff-pulse");
        void consoleDeck.offsetHeight;
        consoleDeck.classList.add("is-handoff-pulse");
        clearTimeout(handoffPulseTimer);
        handoffPulseTimer = setTimeout(() => consoleDeck.classList.remove("is-handoff-pulse"), 680);
      }
      optics.setState({ fleetPaused: false });
      announce(`Steered with constraint: ${text} via CROSSTALK-V1 hop ${hopNum} of 2.`);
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

    const updateFlatten = () => {
      const vh = window.innerHeight || 900;
      flatten = Math.max(0, 1 - window.scrollY / (vh * 0.55));
      if (!tiltRaf) tiltRaf = requestAnimationFrame(tickTilt);
    };

    hero.addEventListener("pointermove", (event) => {
      if (prefersReducedMotion() || event.pointerType === "touch") return;
      const rect = hero.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const nx = ((event.clientX - rect.left) / rect.width) * 2 - 1;
      const ny = ((event.clientY - rect.top) / rect.height) * 2 - 1;
      targetRx = -ny * 2.2;
      targetRy = nx * 2.8;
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

/* Home Cockpit Portal: concentric gate-glow pulse on dock switch */
function initCockpitPortal() {
  const portal = document.getElementById("cockpit");
  if (!portal) return;
  let pulseTimer = 0;
  portal.addEventListener("agyis:tabchange", () => {
    if (prefersReducedMotion()) return;
    portal.classList.remove("is-pulsing");
    void portal.offsetHeight;
    portal.classList.add("is-pulsing");
    clearTimeout(pulseTimer);
    pulseTimer = setTimeout(() => portal.classList.remove("is-pulsing"), 720);
  });
}

/* Home Guardrails Workbench: step-by-step simulation playhead + crimson/emerald flash */
function initGuardrailsWorkbench() {
  const root = document.getElementById("guardrails-workbench-root");
  const wb = document.getElementById("guardrails-workbench");
  const statusEl = document.getElementById("wb-status");
  if (!wb || !root) return;
  const runBtn = document.getElementById("wb-run-sim");
  const OUTCOMES = ["Blocked (deny)", "Compacted (-62%)", "Rewritten safely", "Paused (continue)"];
  let flashTimer = 0;
  let simTimer = 0;
  let activeIdx = 0;

  function triggerFlash() {
    if (prefersReducedMotion()) return;
    wb.classList.remove("is-flashing");
    void wb.offsetHeight;
    wb.classList.add("is-flashing");
    clearTimeout(flashTimer);
    flashTimer = setTimeout(() => wb.classList.remove("is-flashing"), 580);
  }

  function runSimulation() {
    wb.classList.remove("is-simulating");
    void wb.offsetHeight;
    wb.classList.add("is-simulating");
    if (statusEl) {
      statusEl.textContent = "Inspecting...";
      statusEl.dataset.state = "block";
    }
    clearTimeout(simTimer);
    simTimer = setTimeout(() => {
      wb.classList.remove("is-simulating");
      if (statusEl) {
        statusEl.textContent = OUTCOMES[activeIdx] || "Protected";
        statusEl.dataset.state = "pass";
      }
      triggerFlash();
    }, prefersReducedMotion() ? 20 : 920);
  }

  root.addEventListener("agyis:tabchange", (event) => {
    activeIdx = event.detail?.index ?? 0;
    if (statusEl) {
      statusEl.textContent = "Ready";
      statusEl.dataset.state = "pass";
    }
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

  const tagBefore = document.getElementById("rehab-tag-before");
  const tagAfter = document.getElementById("rehab-tag-after");

  let pct = 52;
  let dragging = false;
  let userInteracted = false;

  function setPct(next) {
    pct = Math.max(12, Math.min(88, next));
    const rounded = Math.round(pct);
    wipe.style.setProperty("--wipe", `${pct.toFixed(1)}%`);
    handle.setAttribute("aria-valuenow", String(rounded));
    handle.setAttribute("aria-valuetext", `${rounded}% Without Agyis, ${100 - rounded}% With Agyis`);
    if (tagBefore) tagBefore.classList.toggle("is-faded", rounded < 24);
    if (tagAfter) tagAfter.classList.toggle("is-faded", rounded > 76);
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

  let scrollRaf = 0;
  const onScroll = () => {
    scrollRaf = 0;
    if (userInteracted || prefersReducedMotion()) return;
    const rect = wipe.getBoundingClientRect();
    const vh = window.innerHeight || 1;
    if (rect.bottom < 0 || rect.top > vh) return;
    const progress = Math.max(0, Math.min(1, (vh - rect.top) / (vh + rect.height)));
    setPct(24 + progress * 54);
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

  /* Sync #rehab-wipe imagery when switching Self-rehab <-> Production rescue tabs */
  const proofCases = wipe.closest('[data-tabs="proof-cases"]');
  if (proofCases) {
    const studyLinks = Array.from(proofCases.querySelectorAll("[data-study-link]"));
    const syncStudy = (isProd) => {
      const activeStudy = isProd ? "prod" : "self";
      wipe.dataset.study = activeStudy;
      for (const layer of wipe.querySelectorAll("[data-wipe-study]")) {
        const isActive = layer.getAttribute("data-wipe-study") === activeStudy;
        if (isActive) layer.removeAttribute("aria-hidden");
        else layer.setAttribute("aria-hidden", "true");
      }
      for (const link of studyLinks) {
        link.classList.toggle("is-active", link.getAttribute("data-study-link") === activeStudy);
      }
    };
    const prodTab = document.getElementById("proof-tab-prod");
    syncStudy(prodTab?.getAttribute("aria-selected") === "true");
    proofCases.addEventListener("agyis:tabchange", (event) => {
      syncStudy(event.detail?.tab?.id === "proof-tab-prod");
    });
  }
}

/* Home Optics: hover/focus/click callouts slide the optical caliper blade */
function initOpticsCallouts() {
  const stage = document.getElementById("optics-stage");
  const list = document.getElementById("optics-callouts");
  if (!stage || !list) return;
  const items = Array.from(list.querySelectorAll("[data-beam-pos]"));

  function activate(item) {
    const pos = item.dataset.beamPos || "50%";
    stage.style.setProperty("--beam-x", pos);
    for (const other of items) {
      other.classList.toggle("is-active", other === item);
    }
  }

  for (const item of items) {
    item.addEventListener("mouseenter", () => activate(item));
    item.addEventListener("focus", () => activate(item));
    item.addEventListener("click", () => activate(item));
  }
}

/* Home Ecosystem: hover/focus satellite nodes brightens radial SVG spline */
function initOrbitalConstellation() {
  const wrap = document.getElementById("orbital-constellation");
  if (!wrap) return;
  const nodes = Array.from(wrap.querySelectorAll("[data-orbit-node]"));
  const splines = new Map(
    Array.from(wrap.querySelectorAll("[data-orbit-spline]")).map((el) => [
      el.getAttribute("data-orbit-spline"),
      el,
    ])
  );

  for (const node of nodes) {
    const idx = node.getAttribute("data-orbit-node");
    const spline = splines.get(idx);
    if (!spline) continue;
    const on = () => spline.classList.add("is-lit");
    const off = () => spline.classList.remove("is-lit");
    node.addEventListener("mouseenter", on);
    node.addEventListener("focus", on);
    node.addEventListener("mouseleave", off);
    node.addEventListener("blur", off);
  }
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
        if (entry.isIntersecting && !entry.target.closest("[hidden], [inert]")) {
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

    const tab = event.detail?.tab;
    if (tab && (tab.id === "qs-tab-agent" || tab.id === "qs-tab-terminal")) {
      const hint = document.getElementById("qs-mode-hint");
      if (hint) {
        hint.textContent =
          tab.id === "qs-tab-terminal"
            ? "SHA-256 verified installer · auto-runs agyis doctor"
            : "Paste into Antigravity, Claude Code, or Codex";
      }
    }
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
        sample: "Build at the speed of thought.",
        label: "Instrument Sans 700 · -0.035em",
      },
      body: {
        sample: "Stay in the pilot's seat. Deterministic hooks keep autonomous coding sessions fast, verifiable, and steerable across every repository.",
        label: "Instrument Sans 400 · 17px / 1.58",
      },
      mono: {
        sample: "agyis onboard . && agyis test  # 3,906 tests passed in 0.72s",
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
    let clockTimerId = 0;
    const pad = (n) => String(n).padStart(2, "0");
    const stopClock = () => {
      if (clockTimerId) {
        clearInterval(clockTimerId);
        clockTimerId = 0;
      }
    };
    const startClock = () => {
      stopClock();
      if (document.hidden || prefersReducedMotion() || QA_SCREENSHOT) return;
      clockTimerId = setInterval(() => {
        ticks += 10;
        const hrs = Math.floor(ticks / 360000) % 24;
        const mins = Math.floor((ticks % 360000) / 6000);
        const secs = Math.floor((ticks % 6000) / 100);
        const cs = ticks % 100;
        clockEl.textContent = `${pad(hrs)}:${pad(mins)}:${pad(secs)}.${pad(cs)}`;
      }, 100);
    };
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) stopClock();
      else startClock();
    });
    startClock();
  }
}

/* Hydrate live exported telemetry and surface counts on any page declaring [data-metric] hooks */
async function initHomeMetrics() {
  const metricNodes = document.querySelectorAll("[data-metric]");
  if (metricNodes.length === 0) return;

  try {
    const [overviewRes, erasRes, deepRes, surfacesRes, xrayRes] = await Promise.allSettled([
      fetchBundle("overview.json"),
      fetchBundle("eras.json"),
      fetchBundle("deep_metrics.json"),
      fetchBundle("surfaces.json"),
      fetchBundle("xray.json"),
    ]);

    const overview = overviewRes.status === "fulfilled" ? overviewRes.value : null;
    const eras = erasRes.status === "fulfilled" ? erasRes.value : null;
    const deep = deepRes.status === "fulfilled" ? deepRes.value : null;
    const surfaces = surfacesRes.status === "fulfilled" ? surfacesRes.value : null;
    const xray = xrayRes.status === "fulfilled" ? xrayRes.value : null;

    const totals = overview?.totals || {};
    const comp = overview?.compaction_highlights || {};
    const inv = overview?.workspace_inventory || {};
    const surfInv = surfaces?.inventory || {};
    const surfTests = surfaces?.tests || {};
    const xrayConsts = xray?.constants || {};
    const xrayComp = xray?.compactor_benchmarks?.summary || {};
    const proto = deep?.context_dynamics?.protobuf_token_summary || {};
    const inputTok = Number(proto.total_input_tokens || 0);
    const cacheTok = Number(proto.total_cache_read_tokens || 0);
    const totalPromptTok = inputTok + cacheTok;
    const cacheHitPct = totalPromptTok > 0 ? (cacheTok / totalPromptTok) * 100 : 0;

    const affScore = surfInv.aff ?? inv?.aff?.score ?? 100;
    const values = {
      total_sessions: totals.total_sessions != null ? formatInt(totals.total_sessions) : "",
      total_steps: totals.total_steps != null ? formatInt(totals.total_steps) : "",
      total_tool_calls: totals.total_tool_calls != null ? formatInt(totals.total_tool_calls) : "",
      adjusted_fail_rate_pct:
        totals.adjusted_fail_rate_pct != null ? formatPct(totals.adjusted_fail_rate_pct, 2) : "",
      compaction_2kb_pct:
        comp["2kb_savings_pct"] != null ? formatPct(comp["2kb_savings_pct"], 2) : "",
      eras_count: Array.isArray(eras?.eras) ? formatInt(eras.eras.length) : "",
      aff_score: `${Number(affScore).toFixed(1)}/100`,
      aff_score_short: Number(affScore).toFixed(1),
      aff_files: inv?.aff?.scanned_files != null ? formatInt(inv.aff.scanned_files) : "",
      skills_count:
        surfInv.skills_count != null
          ? formatInt(surfInv.skills_count)
          : inv?.skills?.count != null
            ? formatInt(inv.skills.count)
            : "",
      roles_count:
        surfInv.roles_count != null
          ? formatInt(surfInv.roles_count)
          : inv?.agents?.roles_count != null
            ? formatInt(inv.agents.roles_count)
            : "",
      hooks_count:
        surfInv.hooks_count != null
          ? formatInt(surfInv.hooks_count)
          : inv?.hooks?.count != null
            ? formatInt(inv.hooks.count)
            : "",
      cli_subcommands: surfInv.cli_subcommands != null ? formatInt(surfInv.cli_subcommands) : "",
      live_tests: surfTests.live_tests != null ? formatInt(surfTests.live_tests) : "",
      live_modules: surfTests.live_modules != null ? formatInt(surfTests.live_modules) : "",
      re_subcommands: surfInv.re_subcommands != null ? formatInt(surfInv.re_subcommands) : "",
      fleet_mcp_tools:
        surfInv.fleet_mcp_tools != null
          ? formatInt(surfInv.fleet_mcp_tools)
          : xrayConsts.fleet_mcp_tools_count != null
            ? formatInt(xrayConsts.fleet_mcp_tools_count)
            : "",
      code_index_warm_ms:
        xrayConsts.code_index_warm_ms != null
          ? `${Number(xrayConsts.code_index_warm_ms).toFixed(2)} ms`
          : "",
      peer_wakeup_latency_ms:
        xrayConsts.peer_wakeup_latency_ms != null
          ? `${formatInt(xrayConsts.peer_wakeup_latency_ms)} ms`
          : "",
      compactor_l3_saved_pct:
        xrayComp.l3_saved_pct != null ? `-${Number(xrayComp.l3_saved_pct).toFixed(2)}%` : "",
      compactor_l2_saved_pct:
        xrayComp.l2_saved_pct != null ? `-${Number(xrayComp.l2_saved_pct).toFixed(2)}%` : "",
      compactor_l1_saved_pct:
        xrayComp.l1_saved_pct != null ? `-${Number(xrayComp.l1_saved_pct).toFixed(2)}%` : "",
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
    if (el.closest("[hidden], [inert], .sr-only, .visually-hidden, [aria-hidden='true']")) continue;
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
  }
}

function orbitalHash2(c, r) {
  const n = Math.sin(c * 127.1 + r * 311.7) * 43758.5453123;
  return n - Math.floor(n);
}

function sampleOrbitalPalette(palette, normPhase) {
  const p = ((normPhase % 1) + 1) % 1;
  const scaled = p * palette.length;
  const idx = Math.floor(scaled) % palette.length;
  const next = (idx + 1) % palette.length;
  const frac = scaled - Math.floor(scaled);
  const a = palette[idx];
  const b = palette[next];
  return [
    Math.round(a[0] + (b[0] - a[0]) * frac),
    Math.round(a[1] + (b[1] - a[1]) * frac),
    Math.round(a[2] + (b[2] - a[2]) * frac),
  ];
}

function initOrbitalCursor() {
  if (!document.body || document.getElementById("orbital-cursor-canvas")) return;

  const canvas = document.createElement("canvas");
  canvas.id = "orbital-cursor-canvas";
  canvas.className = "orbital-cursor-canvas";
  canvas.setAttribute("aria-hidden", "true");
  document.body.prepend(canvas);

  const ctx = canvas.getContext("2d");
  if (!ctx) {
    canvas.remove();
    return;
  }

  const SPACING = 30;
  const IDLE_TIMEOUT_MS = 3200;
  let width = 0;
  let height = 0;
  let dpr = 1;
  let dots = [];
  let activeTheme = getActiveTheme();

  let targetX = window.innerWidth * 0.56;
  let targetY = window.innerHeight * 0.34;
  let curX = targetX;
  let curY = targetY;
  let hasMoved = false;
  let lastPointerMove = 0;
  let rafId = 0;
  let lastTs = 0;
  let elapsed = 0;

  function isDisabled() {
    return coarsePointerQuery.matches || prefersReducedMotion();
  }

  function isIdleSettled(nowMs) {
    if (!hasMoved) return true;
    return nowMs - lastPointerMove > IDLE_TIMEOUT_MS && Math.hypot(targetX - curX, targetY - curY) < 0.4;
  }

  function rebuildGrid() {
    width = Math.max(1, window.innerWidth);
    height = Math.max(1, window.innerHeight);
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const cols = Math.ceil(width / SPACING) + 2;
    const rows = Math.ceil(height / SPACING) + 2;
    const built = [];
    for (let r = -1; r < rows; r += 1) {
      for (let c = -1; c < cols; c += 1) {
        const jx = (orbitalHash2(c, r) - 0.5) * 9.5;
        const jy = (orbitalHash2(r + 19, c + 37) - 0.5) * 9.5;
        const baseX = (c + 0.5) * SPACING + jx;
        const baseY = (r + 0.5) * SPACING + jy;
        if (baseX < -SPACING || baseX > width + SPACING || baseY < -SPACING || baseY > height + SPACING) {
          continue;
        }
        built.push({ x: baseX, y: baseY, jitter: orbitalHash2(c * 3 + 7, r * 5 + 11) });
      }
    }
    dots = built;
    if (!hasMoved) {
      targetX = width * 0.54;
      targetY = height * 0.34;
      curX = targetX;
      curY = targetY;
    }
  }

  function drawFrame() {
    ctx.clearRect(0, 0, width, height);
    const isDark = activeTheme === "dark";
    const sitePack = getSiteThemePack();
    const palette = sitePack[isDark ? "dark" : "light"];
    const dotPrefix = isDark ? sitePack.dotDark : sitePack.dotLight;
    const baseRadius = 1.25;
    const rotPhase = elapsed * 0.085;
    const activeItems = [];
    let ringCapsules = 0;

    ctx.fillStyle = `${dotPrefix}0.085)`;
    ctx.beginPath();
    for (let i = 0; i < dots.length; i += 1) {
      const d = dots[i];
      const dx = d.x - curX;
      const dy = d.y - curY;
      const dist = Math.hypot(dx, dy);
      if (dist < 44) continue;
      if (dist > 395) {
        ctx.moveTo(d.x + baseRadius, d.y);
        ctx.arc(d.x, d.y, baseRadius, 0, Math.PI * 2);
        continue;
      }
      const angle = Math.atan2(dy, dx);
      const outerR =
        336 +
        Math.sin(angle * 3 + elapsed * 0.65) * 28 +
        Math.cos(angle * 2 - elapsed * 0.45) * 20;
      if (dist >= outerR) {
        ctx.moveTo(d.x + baseRadius, d.y);
        ctx.arc(d.x, d.y, baseRadius, 0, Math.PI * 2);
        continue;
      }
      const innerR = 74 + Math.sin(angle * 2 + elapsed * 0.5) * 7;
      const u = Math.max(0, Math.min(1, (dist - innerR) / Math.max(1, outerR - innerR)));
      const bell = dist < innerR ? 0 : Math.sin(u * Math.PI);
      const coreFade = Math.max(0, Math.min(1, (dist - 44) / 36));
      activeItems.push({ d, angle, coreFade, energy: bell * (0.72 + d.jitter * 0.28) });
    }
    ctx.fill();

    for (let i = 0; i < activeItems.length; i += 1) {
      const { d, angle, coreFade, energy } = activeItems[i];
      if (energy < 0.04) {
        const dotAlpha = 0.085 * (0.25 + 0.75 * coreFade);
        ctx.fillStyle = `${dotPrefix}${dotAlpha.toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(d.x, d.y, baseRadius, 0, Math.PI * 2);
        ctx.fill();
        continue;
      }
      const rgb = sampleOrbitalPalette(palette, (angle + Math.PI) / (Math.PI * 2) + rotPhase);
      const len = 3.2 + energy * 7.2;
      const alpha = (isDark ? 0.56 : 0.48) * Math.pow(energy, 0.9);
      ringCapsules += 1;
      ctx.save();
      ctx.translate(d.x, d.y);
      ctx.rotate(angle);
      ctx.strokeStyle = `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${alpha.toFixed(3)})`;
      ctx.lineWidth = 1.55 + energy * 0.55;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(-len * 0.45, 0);
      ctx.lineTo(len * 0.55, 0);
      ctx.stroke();
      ctx.restore();
    }

    window.__ORBITAL_CURSOR_STATE__ = {
      active: true,
      theme: activeTheme,
      curX: Math.round(curX * 10) / 10,
      curY: Math.round(curY * 10) / 10,
      targetX: Math.round(targetX * 10) / 10,
      targetY: Math.round(targetY * 10) / 10,
      dots: dots.length,
      ringCapsules,
    };
  }

  function tick(now) {
    rafId = 0;
    if (document.hidden || isDisabled()) {
      lastTs = 0;
      return;
    }
    if (isIdleSettled(performance.now())) {
      curX = targetX;
      curY = targetY;
      lastTs = 0;
      drawFrame();
      return;
    }
    const dt = lastTs ? Math.min(0.05, Math.max(0.001, (now - lastTs) / 1000)) : 0.016;
    lastTs = now;
    elapsed += dt;

    /* Frame-rate independent damping matching ~0.06 per 60fps tick (smooth 1.0-1.3s glide) */
    const alpha = 1 - Math.pow(1 - 0.06, dt * 60);
    curX += (targetX - curX) * alpha;
    curY += (targetY - curY) * alpha;

    drawFrame();
    rafId = requestAnimationFrame(tick);
  }

  function startLoop() {
    if (!rafId && !QA_SCREENSHOT && !document.hidden && !isDisabled()) {
      lastTs = 0;
      rafId = requestAnimationFrame(tick);
    }
  }

  function stopLoop() {
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
    }
    lastTs = 0;
  }

  const handleCapabilityChange = () => {
    if (isDisabled()) {
      stopLoop();
      ctx.clearRect(0, 0, width, height);
      canvas.style.display = "none";
      window.__ORBITAL_CURSOR_STATE__ = { active: false, theme: activeTheme };
      return;
    }
    canvas.style.display = "";
    rebuildGrid();
    drawFrame();
    if (hasMoved && !isIdleSettled(performance.now())) {
      startLoop();
    }
  };

  if (typeof reducedMotionQuery.addEventListener === "function") {
    reducedMotionQuery.addEventListener("change", handleCapabilityChange);
  }
  if (typeof coarsePointerQuery.addEventListener === "function") {
    coarsePointerQuery.addEventListener("change", handleCapabilityChange);
  }

  window.addEventListener("pointermove", (event) => {
    if (event.pointerType === "touch" || isDisabled()) return;
    targetX = event.clientX;
    targetY = event.clientY;
    hasMoved = true;
    lastPointerMove = performance.now();
    startLoop();
  }, { passive: true });

  window.addEventListener("resize", () => {
    if (!isDisabled()) {
      rebuildGrid();
      drawFrame();
    }
  }, { passive: true });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopLoop();
    } else if (!isDisabled() && hasMoved && !isIdleSettled(performance.now())) {
      startLoop();
    }
  });

  const syncTheme = () => {
    activeTheme = getActiveTheme();
    if (!isDisabled()) drawFrame();
  };

  window.addEventListener("agyis-theme-change", syncTheme);

  const meta = getColorSchemeMeta();
  if (meta && typeof MutationObserver === "function") {
    const mo = new MutationObserver(syncTheme);
    mo.observe(meta, { attributes: true, attributeFilter: ["content"] });
  }

  handleCapabilityChange();
}

function initImmortalRelic() {
  const body = document.body;
  if (!body || !body.hasAttribute("data-immortal-relic")) return;

  const STORAGE_KEY = "agyis-immortal-relic";
  const toggleBtn = document.querySelector("[data-immortal-relic-toggle]");
  const noteEl = document.getElementById("immortal-relic-note");

  let initialState = body.dataset.immortalRelic === "off" ? "off" : "on";
  try {
    const stored = localStorage.getItem(STORAGE_KEY);
    if (stored === "on" || stored === "off") {
      initialState = stored;
    }
  } catch {
    // Ignore storage access errors in restricted contexts.
  }

  function applyRelicState(state, { persist = false } = {}) {
    const normalized = state === "off" ? "off" : "on";
    body.dataset.immortalRelic = normalized;
    if (toggleBtn) {
      const isOn = normalized === "on";
      toggleBtn.setAttribute("aria-pressed", String(isOn));
      toggleBtn.classList.toggle("is-active", isOn);
    }
    if (persist) {
      try {
        localStorage.setItem(STORAGE_KEY, normalized);
      } catch {
        // Ignore storage write errors in restricted contexts.
      }
    }
  }

  function syncExpanded() {
    if (toggleBtn && noteEl) {
      toggleBtn.setAttribute("aria-expanded", String(!noteEl.hidden));
    }
  }

  applyRelicState(initialState, { persist: false });
  syncExpanded();

  if (!toggleBtn || toggleBtn.dataset.relicBound === "1") return;
  toggleBtn.dataset.relicBound = "1";

  toggleBtn.addEventListener("click", () => {
    const nextState = body.dataset.immortalRelic === "on" ? "off" : "on";
    applyRelicState(nextState, { persist: true });
    let noteVisible = false;
    if (noteEl) {
      noteVisible = noteEl.hidden;
      noteEl.hidden = !noteVisible;
    }
    syncExpanded();
    const cursorMsg = nextState === "on" ? "Realm Reticle cursor enabled" : "Realm Reticle cursor disabled";
    const noteMsg = noteVisible ? "Standby beacon note shown." : "Standby beacon note hidden.";
    announce(`${cursorMsg}. ${noteMsg}`);
  });
}

function loadLazyVideoSources(video) {
  if (!video || video.dataset.lazyLoaded === "1") return;
  let changed = false;
  if (video.dataset.src && !video.getAttribute("src")) {
    video.setAttribute("src", video.dataset.src);
    changed = true;
  }
  const sources = video.querySelectorAll ? video.querySelectorAll("source[data-src]") : [];
  sources.forEach((source) => {
    const nextSrc = source.getAttribute("data-src");
    if (nextSrc && !source.getAttribute("src")) {
      source.setAttribute("src", nextSrc);
      changed = true;
    }
  });
  if (changed && typeof video.load === "function") {
    video.load();
  }
  video.dataset.lazyLoaded = "1";
}

function setVideoToggleLabel(btn, isPlaying) {
  if (!btn) return;
  const isMotionTarget = btn.hasAttribute("data-video-target");
  const label = isMotionTarget
    ? (isPlaying ? "Pause motion" : "Play motion")
    : (isPlaying ? "Pause" : "Play");
  const labelEl = btn.querySelector ? btn.querySelector("[data-video-toggle-label]") : null;
  if (labelEl) {
    labelEl.textContent = label;
  } else {
    btn.textContent = label;
  }
  btn.setAttribute(
    "aria-label",
    isMotionTarget
      ? (isPlaying ? "Pause ambient motion" : "Play ambient motion")
      : (isPlaying ? "Pause video" : "Play video")
  );
  if (isMotionTarget && btn.hasAttribute("aria-pressed")) {
    btn.removeAttribute("aria-pressed");
  }
}

function unwrapVideoElement(el) {
  if (!el) return null;
  if (String(el.tagName || "").toUpperCase() === "VIDEO") return el;
  if (typeof el.querySelector === "function") {
    return el.querySelector("video") || el;
  }
  return el;
}

function resolveToggleVideo(btn) {
  if (!btn) return null;
  const targetId =
    btn.getAttribute("data-video-target") ||
    btn.getAttribute("aria-controls") ||
    btn.getAttribute("data-video-toggle");
  if (targetId && typeof document.getElementById === "function") {
    const byId = document.getElementById(targetId);
    if (byId) return unwrapVideoElement(byId);
  }
  if (typeof btn.closest === "function") {
    const container = btn.closest(".hero-studio, .studio-video-frame, .media-video-card, .ui-pane, [data-ui-showcase]");
    if (container && typeof container.querySelector === "function") {
      return unwrapVideoElement(container.querySelector("[data-studio-video]"));
    }
  }
  return null;
}

function initStudioVideos(root = document) {
  const rawVideos = Array.from(root.querySelectorAll ? root.querySelectorAll("[data-studio-video]") : []);
  const videos = rawVideos.map(unwrapVideoElement).filter(Boolean);
  const toggles = Array.from(
    root.querySelectorAll ? root.querySelectorAll("[data-video-toggle], [data-video-target]") : []
  );
  if (!videos.length && !toggles.length) return;

  const reduced = prefersReducedMotion();
  const hasNativeLazy = typeof HTMLMediaElement !== "undefined"
    && typeof Object.hasOwn === "function"
    && Object.hasOwn(HTMLMediaElement.prototype, "loading");

  const videoState = new Map();

  videos.forEach((video) => {
    const state = { manuallyPaused: reduced, inView: true };
    videoState.set(video, state);

    if (reduced) {
      video.removeAttribute("autoplay");
      if (typeof video.pause === "function") {
        try {
          video.pause();
        } catch {
          // Ignore pause errors on unmounted/stub media elements.
        }
      }
    }

    if (!hasNativeLazy) {
      if (typeof IntersectionObserver !== "function") {
        loadLazyVideoSources(video);
      }
    } else if (video.dataset.lazyLoaded !== "1" && !video.getAttribute("loading")) {
      loadLazyVideoSources(video);
    }
  });

  toggles.forEach((btn) => {
    if (btn.dataset.videoToggleBound === "1") return;
    btn.dataset.videoToggleBound = "1";
    const video = resolveToggleVideo(btn);
    if (!video) return;

    const initialPlaying = !reduced && !video.paused;
    setVideoToggleLabel(btn, initialPlaying);

    if (typeof video.addEventListener === "function") {
      video.addEventListener("play", () => setVideoToggleLabel(btn, true));
      video.addEventListener("pause", () => setVideoToggleLabel(btn, false));
    }

    btn.addEventListener("click", () => {
      const state = videoState.get(video) || { manuallyPaused: false, inView: true };
      videoState.set(video, state);
      loadLazyVideoSources(video);
      if (video.paused) {
        state.manuallyPaused = false;
        const result = typeof video.play === "function" ? video.play() : null;
        if (result && typeof result.catch === "function") {
          result.catch(() => setVideoToggleLabel(btn, false));
        }
        setVideoToggleLabel(btn, true);
      } else {
        state.manuallyPaused = true;
        if (typeof video.pause === "function") video.pause();
        setVideoToggleLabel(btn, false);
      }
    });
  });

  if (typeof IntersectionObserver === "function" && videos.length) {
    const observer = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        const video = entry.target;
        const state = videoState.get(video);
        if (!state) return;
        state.inView = entry.isIntersecting;

        if (entry.isIntersecting) {
          if (!hasNativeLazy) {
            loadLazyVideoSources(video);
          }
          const inHiddenPane = typeof video.closest === "function" && Boolean(video.closest("[hidden]"));
          if (!reduced && !state.manuallyPaused && !inHiddenPane && typeof video.play === "function") {
            const playResult = video.play();
            if (playResult && typeof playResult.catch === "function") {
              playResult.catch(() => {});
            }
          }
        } else if (typeof video.pause === "function" && !video.paused) {
          video.pause();
        }
      });
    }, { threshold: 0.15 });

    videos.forEach((video) => observer.observe(video));
  }
}

function initUiShowcase(root = document) {
  const showcases = Array.from(root.querySelectorAll ? root.querySelectorAll("[data-ui-showcase]") : []);
  if (!showcases.length) return;

  const reduced = prefersReducedMotion();

  showcases.forEach((showcase) => {
    if (showcase.dataset.uiShowcaseBound === "1") return;
    showcase.dataset.uiShowcaseBound = "1";

    const tabs = Array.from(showcase.querySelectorAll("[data-ui-tab]"));
    const panes = Array.from(showcase.querySelectorAll("[data-ui-pane]"));
    if (!tabs.length || !panes.length) return;

    function resolvePane(tab) {
      const key = tab.getAttribute("data-ui-tab");
      const controlsId = tab.getAttribute("aria-controls");
      return panes.find((pane) => {
        if (controlsId && pane.id === controlsId) return true;
        return key && pane.getAttribute("data-ui-pane") === key;
      }) || null;
    }

    function activateTab(nextTab, { focus = false } = {}) {
      const activePane = resolvePane(nextTab);
      tabs.forEach((tab) => {
        const isSelected = tab === nextTab;
        tab.setAttribute("aria-selected", String(isSelected));
        tab.setAttribute("tabindex", isSelected ? "0" : "-1");
        tab.classList.toggle("is-active", isSelected);
      });

      panes.forEach((pane) => {
        const isMatch = pane === activePane;
        pane.hidden = !isMatch;
        pane.classList.toggle("is-active", isMatch);

        const paneVideos = pane.querySelectorAll ? Array.from(pane.querySelectorAll("video")) : [];
        paneVideos.forEach((video) => {
          if (!isMatch) {
            if (typeof video.pause === "function" && !video.paused) {
              video.pause();
            }
          } else {
            loadLazyVideoSources(video);
            if (!reduced && video.hasAttribute("data-studio-video") && typeof video.play === "function") {
              const res = video.play();
              if (res && typeof res.catch === "function") {
                res.catch(() => {});
              }
            }
          }
        });
      });

      if (focus && typeof nextTab.focus === "function") {
        nextTab.focus();
      }
    }

    const initialTab = tabs.find((t) => t.getAttribute("aria-selected") === "true" || t.classList.contains("is-active")) || tabs[0];
    activateTab(initialTab, { focus: false });

    tabs.forEach((tab, index) => {
      tab.addEventListener("click", () => activateTab(tab, { focus: false }));
      tab.addEventListener("keydown", (event) => {
        let nextIndex = -1;
        if (event.key === "ArrowRight") nextIndex = (index + 1) % tabs.length;
        else if (event.key === "ArrowLeft") nextIndex = (index - 1 + tabs.length) % tabs.length;
        else if (event.key === "Home") nextIndex = 0;
        else if (event.key === "End") nextIndex = tabs.length - 1;
        if (nextIndex >= 0) {
          event.preventDefault();
          activateTab(tabs[nextIndex], { focus: true });
        }
      });
    });
  });
}

function bootSharedShell() {
  if (QA_REDUCED_MOTION) {
    document.documentElement.classList.add("is-reduced-motion");
  }
  initThemeToggle();
  initEraSwitcher();
  initImmortalRelic();
  document.querySelectorAll("[data-tabs]").forEach((el) => initTabs(el));
  initUiShowcase(document);
  initStudioVideos(document);
  initSegmented(document);
  initPopovers(document);
  bindCopyButtons(document);
  initHeaderScroll();
  initNavbar();
  initOrbitalCursor();
  initDepthStages();
  initTilt(document);
  initHeroTypewriter();
  initHeroSessionStage();
  initCockpitPortal();
  initGuardrailsWorkbench();
  initRehabWipe();
  initOpticsCallouts();
  initOrbitalConstellation();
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
  initUiShowcase,
  initStudioVideos,
  initSegmented,
  setCrossfadePane,
  initPopovers,
  positionTooltip,
  initChartDraw,
  initTilt,
  announce,
  getActiveTheme,
  getSiteThemeName,
});

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", bootSharedShell, { once: true });
} else {
  bootSharedShell();
}
