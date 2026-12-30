// SPDX-License-Identifier: Apache-2.0
// Zero-Node sidecar host IPC bridge + SSE event stream + reactive theme probe.
(function (root, factory) {
 const api = factory();
 root.FleetBoardBridge = api;
 if (typeof module === "object" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
"use strict";
const MAX_LISTENERS = 32, MAX_SOURCES = 8, MAX_URL_LEN = 8192, THEME_KEY = "agyis_fleet_theme";
const PURE_MODS = new Set(["Control", "Meta", "Alt", "Shift", "AltGraph"]);
const TABS = ["overview", "board", "members", "graph", "raw"];
function readConfig(w) {
 const c = w && typeof w.__ANTIGRAVITY_SIDECAR_CONFIG__ === "object" ? w.__ANTIGRAVITY_SIDECAR_CONFIG__ : null;
 const hs = (w && w.sidecar && typeof w.sidecar === "object" && !w.sidecar.__agyisBridgeShim) ? w.sidecar : null;
 const s = (w && typeof w.__ANTIGRAVITY_SIDECAR_SEARCH__ === "string" && w.__ANTIGRAVITY_SIDECAR_SEARCH__) || w?.location?.search || "";
 const p = new URLSearchParams(s && !s.startsWith("?") ? `?${s}` : s);
 const rt = String((typeof c?.theme === "string" ? c.theme : "") || p.get("theme") || "").trim().toLowerCase();
 const cid = (typeof c?.conversationId === "string" && c.conversationId.trim() ? c.conversationId : null)
  ?? (typeof hs?.conversationId === "string" && hs.conversationId.trim() ? hs.conversationId : null)
  ?? p.get("conversationId") ?? p.get("conversation_id") ?? p.get("cid") ?? "";
 return {
  token: (typeof c?.token === "string" ? c.token : null) ?? p.get("token") ?? "",
  conversationId: String(cid).trim(),
  theme: (rt === "light" || rt === "dark") ? rt : "",
 };
}
function bgLum(raw) {
 if (typeof raw !== "string") return null;
 const s = raw.trim().toLowerCase();
 if (!s) return null;
 if (s.startsWith("#")) {
  const h = s.length === 4 ? s.slice(1).split("").map((x) => x + x).join("") : s.slice(1);
  if (h.length !== 6) return null;
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
  return Number.isFinite(r + g + b) ? 0.2126 * r + 0.7152 * g + 0.0722 * b : null;
 }
 const n = (s.match(/[\d.]+/g) || []).map(Number);
 if (n.length < 3) return null;
 const sc = s.startsWith("color(") ? 1 : 255, lum = 0.2126 * (n[0] / sc) + 0.7152 * (n[1] / sc) + 0.0722 * (n[2] / sc);
 return Number.isFinite(lum) ? lum : null;
}
const isEditable = (t) => { const g = String(t?.tagName || "").toUpperCase(); return (g === "INPUT" || g === "TEXTAREA" || g === "SELECT") ? (!t.disabled && !t.readOnly) : Boolean(t?.isContentEditable); };
function safeHttp(raw) {
 if (typeof raw !== "string") return null;
 const s = raw.trim();
 if (!s || s.length > MAX_URL_LEN) return null;
 try { const u = new URL(s); return (u.protocol === "https:" || u.protocol === "http:") && !u.username && !u.password && u.href.length <= MAX_URL_LEN ? u.href : null; } catch { return null; }
}
function createFleetBridge(win = globalThis.window, doc = globalThis.document, fetchFn = win?.fetch || globalThis.fetch) {
 let { token, conversationId, theme: cfgTheme } = readConfig(win), lastCfgCid = conversationId, workspaceUris = [], manualTheme = "", lastHostBg = "";
 const syncConfig = () => {
  const n = readConfig(win);
  if (!token && n.token) token = n.token;
  if (n.conversationId && n.conversationId !== lastCfgCid) { lastCfgCid = n.conversationId; conversationId = n.conversationId; }
 };
 const themeSubs = new Set(), wsSubs = new Set(), convSubs = new Set(), focusSubs = new Set(), activeSources = new Set();
 const sub = (set, fn) => { if (typeof fn !== "function") return () => {}; while (set.size >= MAX_LISTENERS) set.delete(set.values().next().value); set.add(fn); return () => set.delete(fn); };
 const emit = (set, val) => { for (const fn of [...set]) { try { fn(val); } catch {} } };
 const postHost = (type, payload) => (win?.parent && win.parent !== win && typeof win.parent.postMessage === "function") ? (win.parent.postMessage(payload === undefined ? { type } : { type, payload }, "*"), true) : false;
 const getStoredTheme = () => { try { const v = win?.localStorage?.getItem?.(THEME_KEY); return (v === "light" || v === "dark") ? v : ""; } catch { return ""; } };
 function applyTheme(t, isUser) {
  const r = doc?.documentElement; if (!r || (t !== "light" && t !== "dark")) return null;
  if (r.dataset) {
   if (r.dataset.theme !== t) r.dataset.theme = t;
   if (isUser) r.dataset.themeUser = t; else delete r.dataset.themeUser;
  }
  if (r.style && r.style.colorScheme !== t) r.style.colorScheme = t;
  return t;
 }
 const getTheme = () => (doc?.documentElement?.dataset?.theme === "light" ? "light" : "dark");
 function setTheme(next, persist = true) {
  const t = String(next || "").trim().toLowerCase(); if (t !== "light" && t !== "dark") return null;
  manualTheme = t; lastHostBg = readHostBgVar();
  if (persist) { try { win?.localStorage?.setItem?.(THEME_KEY, t); } catch {} }
  applyTheme(t, true); emit(themeSubs, { theme: t }); return t;
 }
 function readHostBgVar() {
  const r = doc?.documentElement; if (!r) return "";
  let v = "";
  if (typeof r.style?.getPropertyValue === "function") v = r.style.getPropertyValue("--background") || "";
  if (!v && typeof win?.getComputedStyle === "function") { try { v = win.getComputedStyle(r)?.getPropertyValue?.("--background") || ""; } catch {} }
  return String(v || "").trim();
 }
 function probeTheme(explicitBg) {
  const r = doc?.documentElement; if (!r) return null;
  let rawBg = typeof explicitBg === "string" && explicitBg.trim() ? explicitBg.trim() : readHostBgVar();
  if (!rawBg && typeof win?.getComputedStyle === "function") { try { rawBg = win.getComputedStyle(r)?.backgroundColor || ""; } catch {} }
  const lum = bgLum(rawBg); if (lum === null) return null;
  lastHostBg = rawBg; manualTheme = "";
  return applyTheme(lum < 0.5 ? "dark" : "light", false);
 }
 let styleObserver = null;
 const MO = win?.MutationObserver || globalThis.MutationObserver;
 if (typeof MO === "function" && doc?.documentElement) {
  try {
   styleObserver = new MO(() => {
    const curBg = readHostBgVar();
    if (manualTheme && (!curBg || curBg === lastHostBg)) return;
    const n = probeTheme(curBg || undefined); if (n) emit(themeSubs, { theme: n });
   });
   styleObserver.observe(doc.documentElement, { attributes: true, attributeFilter: ["style"] });
  } catch { styleObserver = null; }
 }
 function onMessage(ev) {
  const m = ev?.data; if (!m || typeof m !== "object") return;
  if (m.type === "theme-change" && m.payload?.cssVariables && typeof m.payload.cssVariables === "object") {
   const vars = m.payload.cssVariables, st = doc?.documentElement?.style;
   for (const [k, v] of Object.entries(vars)) if (k.startsWith("--") && typeof v === "string" && st?.setProperty) st.setProperty(k, v);
   probeTheme(vars["--background"]); emit(themeSubs, { ...vars });
  } else if (m.type === "workspace-change") {
   workspaceUris = Array.isArray(m.payload?.workspaceUris) ? m.payload.workspaceUris.filter((u) => typeof u === "string") : [];
   emit(wsSubs, [...workspaceUris]);
  } else if (m.type === "conversation-change" || (m.type === "context-change" && typeof m.payload?.conversationId === "string")) {
   const p = m.payload || {}, raw = typeof p.conversationId === "string" ? p.conversationId : (typeof p.conversation_id === "string" ? p.conversation_id : (typeof p.cid === "string" ? p.cid : ""));
   const nextCid = String(raw).trim();
   lastCfgCid = readConfig(win).conversationId;
   if (nextCid !== conversationId) { conversationId = nextCid; emit(convSubs, conversationId); }
  } else if (m.type === "focus-fleet") emit(focusSubs, m.payload && typeof m.payload === "object" ? m.payload : {});
 }
 function onKeyDown(ev) {
  if (!ev || ev.defaultPrevented || ev.isComposing || typeof ev.key !== "string") return;
  const ed = isEditable(ev.target);
  if (ev.altKey && !ev.ctrlKey && !ev.metaKey && !ed && /^[1-5]$/.test(ev.key)) { ev.preventDefault(); emit(focusSubs, { tab: TABS[Number(ev.key) - 1] }); return; }
  if (!win?.parent || win.parent === win || PURE_MODS.has(ev.key) || (!ev.ctrlKey && !ev.metaKey && !ev.altKey)) return;
  const k = ev.key.toLowerCase();
  if (((ev.ctrlKey || ev.metaKey) && !ev.altKey && (k === "c" || k === "v" || k === "x")) || (ed && !ev.ctrlKey && !ev.metaKey)) return;
  postHost("sidecar-key-event", { eventType: "keydown", key: ev.key, code: ev.code || "", ctrlKey: Boolean(ev.ctrlKey), metaKey: Boolean(ev.metaKey), altKey: Boolean(ev.altKey), shiftKey: Boolean(ev.shiftKey), repeat: Boolean(ev.repeat) });
 }
 win?.addEventListener?.("message", onMessage); win?.addEventListener?.("keydown", onKeyDown);
 lastHostBg = readHostBgVar();
 const storedT = getStoredTheme();
 if (cfgTheme) { manualTheme = cfgTheme; applyTheme(cfgTheme, true); }
 else if (storedT) { manualTheme = storedT; applyTheme(storedT, true); }
 else probeTheme();
 const bridge = {
  getToken: () => { syncConfig(); return token; },
  getConversationId: () => { syncConfig(); return conversationId; },
  getWorkspaceUris: () => [...workspaceUris],
  getTheme, setTheme, probeTheme, onThemeChange: (fn) => sub(themeSubs, fn), onWorkspaceChange: (fn) => sub(wsSubs, fn), onConversationChange: (fn) => sub(convSubs, fn), onFocusFleet: (fn) => sub(focusSubs, fn),
  toggleConversation: (cid, opts) => (typeof cid === "string" && cid.trim() ? postHost("toggle-conversation", opts && typeof opts === "object" ? { conversationId: cid, ...opts } : { conversationId: cid }) : false),
  toggleAuxPane: (req) => postHost("toggle-aux-pane", req),
  setTabTitle: (title) => postHost("set-tab-title", { title: typeof title === "string" && title.trim() ? title.trim() : null }),
  openExternal(url) {
   const safe = safeHttp(url); if (!safe) return false;
   if (postHost("open-external", { url: safe })) return true;
   if (typeof win?.open === "function") { win.open(safe, "_blank", "noopener,noreferrer"); return true; }
   return false;
  },
  async copyText(text) {
   const val = String(text ?? ""), nav = win?.navigator || globalThis.navigator;
   if (nav?.clipboard?.writeText) { try { await nav.clipboard.writeText(val); return true; } catch {} }
   if (doc?.body && doc.createElement && doc.execCommand) {
    const ta = doc.createElement("textarea"); ta.value = val; ta.setAttribute("readonly", "readonly"); ta.style.position = "fixed"; ta.style.opacity = "0";
    doc.body.appendChild(ta); ta.select?.(); let ok = false; try { ok = Boolean(doc.execCommand("copy")); } catch {} doc.body.removeChild(ta); return ok;
   }
   return false;
  },
  async getJson(url, opts = {}) {
   syncConfig(); const headers = { Accept: "application/json", ...(opts.headers || {}) }; if (token) headers["X-Sidecar-Token"] = token;
   const res = await fetchFn(url, { method: "GET", headers, signal: opts.signal }); if (!res.ok) throw new Error(`HTTP ${res.status}`); return res.json();
  },
  async postJson(url, body, opts = {}) {
   syncConfig(); const headers = { "Content-Type": "application/json", Accept: "application/json", ...(opts.headers || {}) }; if (token) headers["X-Sidecar-Token"] = token;
   const res = await fetchFn(url, { method: "POST", headers, body: JSON.stringify(body ?? {}), signal: opts.signal });
   const data = await res.json().catch(() => ({})); if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`); return data;
  },
  connectEvents(url, handlers = {}) {
   syncConfig();
   const onTick = typeof handlers.onTick === "function" ? handlers.onTick : null, onState = typeof handlers.onState === "function" ? handlers.onState : null;
   const ES = typeof win?.EventSource === "function" ? win.EventSource : null;
   let state = "polling", closed = false;
   const setState = (n) => { if (closed || state === n) return; state = n; try { onState?.(state); } catch {} };
   if (!ES) { try { onState?.("polling"); } catch {} return { close() { closed = true; }, getState: () => state }; }
   const rawUrl = String(url || "/api/events"), effUrl = token ? `${rawUrl}${rawUrl.includes("?") ? "&" : "?"}token=${encodeURIComponent(token)}` : rawUrl;
   let es; try { es = new ES(effUrl); } catch { try { onState?.("polling"); } catch {} return { close() { closed = true; }, getState: () => state }; }
   while (activeSources.size >= MAX_SOURCES) { const old = activeSources.values().next().value; try { old?.close?.(); } catch {} activeSources.delete(old); }
   const onMsg = (ev) => {
    if (closed) return; setState("sse"); let p = {};
    if (typeof ev?.data === "string" && ev.data.trim()) { try { p = JSON.parse(ev.data); } catch { p = { raw: ev.data }; } }
    try { onTick?.(p); } catch {}
   };
   const onOpen = () => { if (!closed) setState("sse"); }, onErr = () => { if (!closed) setState("polling"); };
   if (typeof es.addEventListener === "function") { es.addEventListener("open", onOpen); es.addEventListener("hello", onOpen); es.addEventListener("tick", onMsg); es.addEventListener("message", onMsg); es.addEventListener("error", onErr); }
   else { es.onopen = onOpen; es.onmessage = onMsg; es.onerror = onErr; }
   const handle = { close() { if (closed) return; closed = true; activeSources.delete(handle); try { es.close?.(); } catch {} }, getState: () => state };
   activeSources.add(handle); return handle;
  },
  destroy() {
   win?.removeEventListener?.("message", onMessage); win?.removeEventListener?.("keydown", onKeyDown);
   try { styleObserver?.disconnect?.(); } catch {}
   for (const h of [...activeSources]) { try { h.close(); } catch {} }
   activeSources.clear(); themeSubs.clear(); wsSubs.clear(); convSubs.clear(); focusSubs.clear();
  },
 };
 if (win && typeof win === "object") {
  win.FleetBridge = bridge;
  if (!win.sidecar) win.sidecar = { __agyisBridgeShim: true, get conversationId() { return bridge.getConversationId(); }, getWorkspaceUris: async () => bridge.getWorkspaceUris(), onWorkspaceChange: bridge.onWorkspaceChange, ui: { toggleConversation: bridge.toggleConversation, toggleAuxPane: bridge.toggleAuxPane, setTabTitle: bridge.setTabTitle, openExternal: bridge.openExternal } };
 }
 return bridge;
}
let defaultBridge = null;
function getFleetBridge() { if (!defaultBridge && typeof globalThis.window !== "undefined") defaultBridge = globalThis.window.FleetBridge || createFleetBridge(globalThis.window, globalThis.document, globalThis.fetch); return defaultBridge; }
if (typeof globalThis.window !== "undefined" && !globalThis.window.FleetBridge) defaultBridge = createFleetBridge(globalThis.window, globalThis.document, globalThis.fetch);
return { createFleetBridge, getFleetBridge, bgLum };
});
