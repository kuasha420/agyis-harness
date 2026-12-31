// SPDX-License-Identifier: Apache-2.0
// Zero-Node sidecar host IPC bridge + SSE event stream + reactive theme probe.
(function (root, factory) {
 const api = factory();
 root.FleetBoardBridge = api;
 if (typeof module === "object" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
"use strict";
const MAX_LISTENERS = 32, MAX_SOURCES = 1, MAX_URL_LEN = 8192, THEME_KEY = "agyis_fleet_theme";
const SSE_BC_NAME = "agyis-fleet-board-sse", SSE_LEASE_MS = 6000, SSE_BEAT_MS = 2500, SSE_WAIT_MS = 120;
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
 let destroyed = false;
 const onUnload = () => bridge.destroy();
 win?.addEventListener?.("message", onMessage); win?.addEventListener?.("keydown", onKeyDown);
 win?.addEventListener?.("pagehide", onUnload); win?.addEventListener?.("beforeunload", onUnload);
 lastHostBg = readHostBgVar();
 const storedT = getStoredTheme();
 if (cfgTheme) { manualTheme = cfgTheme; applyTheme(cfgTheme, true); }
 else if (storedT) { manualTheme = storedT; applyTheme(storedT, true); }
 else probeTheme();
 const isEmbedded = () => Boolean(win?.parent && win.parent !== win);
 const bridge = {
  isEmbedded,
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
   const ES = typeof win?.EventSource === "function" ? win.EventSource : null, BC = typeof win?.BroadcastChannel === "function" ? win.BroadcastChannel : null;
   let st = "polling", closed = false, es = null, bc = null, ldr = false, ok = false, lid = "", beat = 0, bt = null, wd = null, wt = null;
   const id = Math.random().toString(36).slice(2, 10), setS = (n) => { if (!closed && st !== n) { st = n; try { onState?.(st); } catch {} } };
   if (!ES) { try { onState?.("polling"); } catch {} return { close() { closed = true; }, getState: () => st }; }
   const raw = String(url || "/api/events"), eff = token ? `${raw}${raw.includes("?") ? "&" : "?"}token=${encodeURIComponent(token)}` : raw;
   while (activeSources.size >= MAX_SOURCES) { const o = activeSources.values().next().value; try { o?.close?.(); } catch {} activeSources.delete(o); }
   const tx = (m) => { if (bc && !closed) { try { bc.postMessage(m); } catch {} } };
   const tick = (p) => { if (!closed) { setS("sse"); try { onTick?.(p); } catch {} } };
   const stepDown = (newLid) => { ldr = false; ok = false; lid = newLid; beat = Date.now(); if (bt) { clearInterval(bt); bt = null; } try { es?.close?.(); } catch {} es = null; setS("sse"); };
   const openEs = () => {
    if (closed || es) return;
    try { es = new ES(eff); } catch { es = null; ok = false; setS("polling"); return; }
    const onM = (e) => {
     if (closed) return; ok = true; let p = {};
     if (typeof e?.data === "string" && e.data.trim()) { try { p = JSON.parse(e.data); } catch { p = { raw: e.data }; } }
     if (ldr) tx({ type: "sse", id, p }); tick(p);
    };
    const onO = () => { if (!closed) { ok = true; setS("sse"); if (ldr) tx({ type: "beat", id }); } }, onE = () => { ok = false; setS("polling"); };
    if (typeof es.addEventListener === "function") { es.addEventListener("open", onO); es.addEventListener("hello", onO); es.addEventListener("tick", onM); es.addEventListener("message", onM); es.addEventListener("error", onE); }
    else { es.onopen = onO; es.onmessage = onM; es.onerror = onE; }
   };
   const claim = () => {
    if (closed || ldr) return; ldr = true; ok = true; lid = id; beat = Date.now(); tx({ type: "beat", id });
    if (bt) clearInterval(bt); bt = setInterval(() => { if (!closed && ldr && ok) tx({ type: "beat", id }); }, SSE_BEAT_MS); openEs();
   };
   if (BC) { try { bc = new BC(SSE_BC_NAME); } catch { bc = null; } }
   if (bc) {
    bc.onmessage = (e) => {
     const m = e?.data; if (!m || typeof m !== "object" || closed) return;
     if (m.type === "probe") { if (ldr && ok) tx({ type: "beat", id }); }
     else if (m.type === "beat" && m.id && m.id !== id) { if (ldr) { if (m.id < id) stepDown(m.id); } else { lid = m.id; beat = Date.now(); if (wt) { clearTimeout(wt); wt = null; } setS("sse"); } }
     else if (m.type === "sse" && m.id !== id && !ldr) { beat = Date.now(); tick(m.p || {}); }
     else if (m.type === "resign" && m.id === lid && !ldr) { lid = ""; beat = 0; if (wt) clearTimeout(wt); wt = setTimeout(() => { wt = null; if (!closed && !ldr && !lid) claim(); }, 20 + Math.floor(Math.random() * 80)); }
    };
    tx({ type: "probe", id });
    wt = setTimeout(() => { wt = null; if (!closed && !ldr && Date.now() - beat > SSE_LEASE_MS - 1000) claim(); }, SSE_WAIT_MS);
    wd = setInterval(() => { if (!closed && !ldr && Date.now() - beat > SSE_LEASE_MS) claim(); }, 2000);
   } else openEs();
   const handle = {
    close() {
     if (closed) return; if (ldr) tx({ type: "resign", id }); closed = true; activeSources.delete(handle);
     if (wt) clearTimeout(wt); if (bt) clearInterval(bt); if (wd) clearInterval(wd); wt = bt = wd = null;
     try { es?.close?.(); } catch {} try { bc?.close?.(); } catch {} es = bc = null;
    }, getState: () => st,
   };
   activeSources.add(handle); return handle;
  },
  destroy() {
   if (destroyed) return; destroyed = true;
   win?.removeEventListener?.("message", onMessage); win?.removeEventListener?.("keydown", onKeyDown);
   win?.removeEventListener?.("pagehide", onUnload); win?.removeEventListener?.("beforeunload", onUnload);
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
