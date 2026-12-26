// SPDX-License-Identifier: Apache-2.0
// Zero-Node sidecar host IPC bridge (sidecar_sdk/preload.js protocol).

(function (root, factory) {
  const api = factory();
  root.FleetBoardBridge = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const MAX_LISTENERS = 32;
const MAX_URL_LEN = 8192;
const PURE_MODS = new Set(["Control", "Meta", "Alt", "Shift", "AltGraph"]);
const TABS = ["overview", "board", "members", "graph", "raw"];

function readConfig(w) {
  const c = w && typeof w.__ANTIGRAVITY_SIDECAR_CONFIG__ === "object" ? w.__ANTIGRAVITY_SIDECAR_CONFIG__ : null;
  const s = (w && typeof w.__ANTIGRAVITY_SIDECAR_SEARCH__ === "string" && w.__ANTIGRAVITY_SIDECAR_SEARCH__) || w?.location?.search || "";
  const p = new URLSearchParams(s && !s.startsWith("?") ? `?${s}` : s);
  return { token: (typeof c?.token === "string" ? c.token : null) ?? p.get("token") ?? "", conversationId: (typeof c?.conversationId === "string" ? c.conversationId : null) ?? p.get("conversationId") ?? "" };
}

function bgLum(raw) {
  if (typeof raw !== "string") return null;
  const s = raw.trim().toLowerCase();
  if (s.startsWith("#")) {
    const h = s.length === 4 ? s.slice(1).split("").map((x) => x + x).join("") : s.slice(1);
    if (h.length !== 6) return null;
    const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
    return Number.isFinite(r + g + b) ? 0.2126 * r + 0.7152 * g + 0.0722 * b : null;
  }
  const n = (s.match(/[\d.]+/g) || []).map(Number);
  if (n.length < 3) return null;
  const sc = s.startsWith("color(") ? 1 : 255;
  return 0.2126 * (n[0] / sc) + 0.7152 * (n[1] / sc) + 0.0722 * (n[2] / sc);
}

function isEditable(t) {
  const tag = String(t?.tagName || "").toUpperCase();
  return (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") ? (!t.disabled && !t.readOnly) : Boolean(t?.isContentEditable);
}

function safeHttp(raw) {
  if (typeof raw !== "string") return null;
  const s = raw.trim();
  if (!s || s.length > MAX_URL_LEN) return null;
  try {
    const u = new URL(s);
    return (u.protocol === "https:" || u.protocol === "http:") && !u.username && !u.password && u.href.length <= MAX_URL_LEN ? u.href : null;
  } catch { return null; }
}

function createFleetBridge(win = globalThis.window, doc = globalThis.document, fetchFn = win?.fetch || globalThis.fetch) {
  let { token, conversationId } = readConfig(win);
  const syncConfig = () => {
    if (!token || !conversationId) {
      const next = readConfig(win);
      if (!token && next.token) token = next.token;
      if (!conversationId && next.conversationId) conversationId = next.conversationId;
    }
  };
  let workspaceUris = [];
  const themeSubs = new Set(), wsSubs = new Set(), focusSubs = new Set();

  const sub = (set, fn) => {
    if (typeof fn !== "function") return () => {};
    while (set.size >= MAX_LISTENERS) set.delete(set.values().next().value);
    set.add(fn);
    return () => set.delete(fn);
  };
  const emit = (set, val) => { for (const fn of [...set]) { try { fn(val); } catch {} } };
  const postHost = (type, payload) => {
    if (win?.parent && win.parent !== win && typeof win.parent.postMessage === "function") {
      win.parent.postMessage(payload === undefined ? { type } : { type, payload }, "*");
      return true;
    }
    return false;
  };

  function onMessage(ev) {
    const m = ev?.data;
    if (!m || typeof m !== "object") return;
    if (m.type === "theme-change" && m.payload?.cssVariables && typeof m.payload.cssVariables === "object") {
      const vars = m.payload.cssVariables, st = doc?.documentElement?.style;
      for (const [k, v] of Object.entries(vars)) if (k.startsWith("--") && typeof v === "string" && st?.setProperty) st.setProperty(k, v);
      const lum = bgLum(vars["--background"]);
      if (lum !== null && doc?.documentElement?.dataset) doc.documentElement.dataset.theme = lum < 0.5 ? "dark" : "light";
      emit(themeSubs, { ...vars });
    } else if (m.type === "workspace-change") {
      workspaceUris = Array.isArray(m.payload?.workspaceUris) ? m.payload.workspaceUris.filter((u) => typeof u === "string") : [];
      emit(wsSubs, [...workspaceUris]);
    } else if (m.type === "focus-fleet") {
      emit(focusSubs, m.payload && typeof m.payload === "object" ? m.payload : {});
    }
  }

  function onKeyDown(ev) {
    if (!ev || ev.defaultPrevented || ev.isComposing || typeof ev.key !== "string") return;
    const ed = isEditable(ev.target);
    if (ev.altKey && !ev.ctrlKey && !ev.metaKey && !ed && /^[1-5]$/.test(ev.key)) {
      ev.preventDefault(); emit(focusSubs, { tab: TABS[Number(ev.key) - 1] }); return;
    }
    if (!win?.parent || win.parent === win || PURE_MODS.has(ev.key) || (!ev.ctrlKey && !ev.metaKey && !ev.altKey)) return;
    const k = ev.key.toLowerCase();
    if (((ev.ctrlKey || ev.metaKey) && !ev.altKey && (k === "c" || k === "v" || k === "x")) || (ed && !ev.ctrlKey && !ev.metaKey)) return;
    postHost("sidecar-key-event", { eventType: "keydown", key: ev.key, code: ev.code || "", ctrlKey: Boolean(ev.ctrlKey), metaKey: Boolean(ev.metaKey), altKey: Boolean(ev.altKey), shiftKey: Boolean(ev.shiftKey), repeat: Boolean(ev.repeat) });
  }

  win?.addEventListener?.("message", onMessage);
  win?.addEventListener?.("keydown", onKeyDown);

  const bridge = {
    getToken: () => { syncConfig(); return token; },
    getConversationId: () => { syncConfig(); return conversationId; },
    getWorkspaceUris: () => [...workspaceUris],
    onThemeChange: (fn) => sub(themeSubs, fn),
    onWorkspaceChange: (fn) => sub(wsSubs, fn),
    onFocusFleet: (fn) => sub(focusSubs, fn),
    toggleConversation: (cid, opts) => (typeof cid === "string" && cid.trim() ? postHost("toggle-conversation", opts && typeof opts === "object" ? { conversationId: cid, ...opts } : { conversationId: cid }) : false),
    toggleAuxPane: (req) => postHost("toggle-aux-pane", req),
    setTabTitle: (title) => postHost("set-tab-title", { title: typeof title === "string" && title.trim() ? title.trim() : null }),
    openExternal(url) {
      const safe = safeHttp(url);
      if (!safe) return false;
      if (postHost("open-external", { url: safe })) return true;
      if (typeof win?.open === "function") { win.open(safe, "_blank", "noopener,noreferrer"); return true; }
      return false;
    },
    async copyText(text) {
      const val = String(text ?? ""), nav = win?.navigator || globalThis.navigator;
      if (nav?.clipboard?.writeText) { try { await nav.clipboard.writeText(val); return true; } catch {} }
      if (doc?.body && doc.createElement && doc.execCommand) {
        const ta = doc.createElement("textarea");
        ta.value = val; ta.setAttribute("readonly", "readonly"); ta.style.position = "fixed"; ta.style.opacity = "0";
        doc.body.appendChild(ta); ta.select?.();
        let ok = false; try { ok = Boolean(doc.execCommand("copy")); } catch {}
        doc.body.removeChild(ta); return ok;
      }
      return false;
    },
    async getJson(url, opts = {}) {
      syncConfig();
      const headers = { Accept: "application/json", ...(opts.headers || {}) };
      if (token) headers["X-Sidecar-Token"] = token;
      const res = await fetchFn(url, { method: "GET", headers, signal: opts.signal });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return res.json();
    },
    async postJson(url, body, opts = {}) {
      syncConfig();
      const headers = { "Content-Type": "application/json", Accept: "application/json", ...(opts.headers || {}) };
      if (token) headers["X-Sidecar-Token"] = token;
      const res = await fetchFn(url, { method: "POST", headers, body: JSON.stringify(body ?? {}), signal: opts.signal });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      return data;
    },
    destroy() {
      win?.removeEventListener?.("message", onMessage);
      win?.removeEventListener?.("keydown", onKeyDown);
      themeSubs.clear(); wsSubs.clear(); focusSubs.clear();
    },
  };

  if (win && typeof win === "object") {
    win.FleetBridge = bridge;
    if (!win.sidecar) {
      win.sidecar = { get conversationId() { return bridge.getConversationId(); }, getWorkspaceUris: async () => bridge.getWorkspaceUris(), onWorkspaceChange: bridge.onWorkspaceChange, ui: { toggleConversation: bridge.toggleConversation, toggleAuxPane: bridge.toggleAuxPane, setTabTitle: bridge.setTabTitle, openExternal: bridge.openExternal } };
    }
  }
  return bridge;
}

let defaultBridge = null;
function getFleetBridge() {
  if (!defaultBridge && typeof globalThis.window !== "undefined") defaultBridge = globalThis.window.FleetBridge || createFleetBridge(globalThis.window, globalThis.document, globalThis.fetch);
  return defaultBridge;
}
if (typeof globalThis.window !== "undefined" && !globalThis.window.FleetBridge) defaultBridge = createFleetBridge(globalThis.window, globalThis.document, globalThis.fetch);

return { createFleetBridge, getFleetBridge };
});
