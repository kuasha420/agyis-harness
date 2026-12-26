// SPDX-License-Identifier: Apache-2.0
// Keyed flicker-free DOM reconciliation, GPU ShimmerText, shared helpers, and delta feed.

(function (root, factory) {
  const api = factory();
  root.FleetBoardDom = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
"use strict";

const SVG_NS = "http://www.w3.org/2000/svg", MAX_RECONCILE_KEYS = 512, MAX_FEED_NODES = 256;
const RING_META = [
  { id: "ring1", label: "Ring 1 · Anchor Hub", accent: "var(--fb-pri)" },
  { id: "ring3", label: "Ring 3 · LAN Fleet", accent: "var(--fb-info)" },
  { id: "ring4", label: "Ring 4 · Cloud Burst", accent: "var(--fb-warn)" },
];
const stateFill = (st) => (st === "working" ? "var(--fb-ok)" : st === "waiting" ? "var(--fb-info)" : st === "stalled" ? "var(--fb-warn)" : st === "killed" ? "var(--fb-err)" : "var(--fb-mfg)");
function classifyRing(m, n) {
  const ring = String(m?.ring || n?.ring || "").toLowerCase(), tr = String(m?.transport || m?.mode || "").toLowerCase(), role = String(m?.role || n?.role || "").toLowerCase();
  if (ring.startsWith("ring4") || tr.startsWith("cloud")) return "ring4";
  if (ring === "ring3" || tr === "headless_stream" || tr === "visible") return "ring3";
  return (ring === "ring1" || role === "anchor" || m?.local === 1 || m?.local === true || tr === "local" || n?.is_local === true) ? "ring1" : "ring3";
}
function indexNodes(nodes, maxN) {
  const arr = Array.isArray(nodes) ? nodes.slice(0, maxN) : [], nodeMap = new Map(); let localAnchor = "";
  for (const n of arr) {
    if (!n?.alias) continue; const al = String(n.alias); nodeMap.set(al, n);
    if (n.is_local === true || String(n.role || "").toLowerCase() === "anchor") localAnchor = localAnchor || al;
  }
  return { nodesArr: arr, nodeMap, localAnchor };
}
function resolveHost(m, nodeMap, localAnchor) {
  const raw = String(m.node_alias || m.host_label || (m.local ? "anchor" : "remote"));
  if (m.resolved_node && nodeMap.has(String(m.resolved_node))) return String(m.resolved_node);
  if (nodeMap.has(raw)) return raw;
  return ((raw === "anchor" || raw === "local" || m.local === 1 || m.local === true) && localAnchor) ? localAnchor : raw;
}
function nodeRingId(n) {
  const isA = n.role === "anchor" || n.is_local === true;
  return String(n.ring || (isA ? "ring1" : "ring3")).toLowerCase().startsWith("ring4") ? "ring4" : (isA || n.ring === "ring1" ? "ring1" : "ring3");
}
function edgeCurve(a, b, isPeer, sameOff, crossCap, bowPx) {
  const same = a.cx === b.cx, x1 = a.cx < b.cx ? a.x + a.w : a.cx > b.cx ? a.x : a.x + a.w, x2 = a.cx < b.cx ? b.x : a.cx > b.cx ? b.x + b.w : b.x + b.w;
  const off = same ? sameOff : Math.min(crossCap, Math.abs(x2 - x1) * 0.46);
  const cx1 = same ? x1 + off : x1 + (x2 > x1 ? off : -off), cx2 = same ? x2 + off : x2 + (x2 > x1 ? -off : off);
  const bow = (!same && isPeer) ? (a.cx < b.cx ? -bowPx : bowPx) : 0, cy1 = a.cy + bow, cy2 = b.cy + bow;
  return { d: `M ${x1} ${a.cy} C ${cx1} ${cy1}, ${cx2} ${cy2}, ${x2} ${b.cy}`, x2, y2: b.cy, mx: 0.125 * x1 + 0.375 * cx1 + 0.375 * cx2 + 0.125 * x2, my: 0.125 * a.cy + 0.375 * cy1 + 0.375 * cy2 + 0.125 * b.cy };
}

const mk = (doc, tag, cls, text) => { const n = doc.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = String(text); return n; };
const add = (p, ...cs) => { for (const c of cs) if (c) p.appendChild(c); return p; };
function svgEl(doc, tag, attrs, text) {
  const n = doc.createElementNS ? doc.createElementNS(SVG_NS, tag) : doc.createElement(tag);
  if (attrs) for (const [k, v] of Object.entries(attrs)) if (v != null && v !== false) n.setAttribute(k, String(v));
  if (text != null) n.textContent = String(text);
  return n;
}
function patchText(node, text) {
  if (!node) return false; const next = text == null ? "" : String(text);
  if (node.textContent === next) return false; node.textContent = next; return true;
}
function patchAttr(node, name, val) {
  if (!node || !name) return false;
  if (val == null || val === false) {
    if (node.getAttribute && node.getAttribute(name) === null) return false;
    if (typeof node.removeAttribute === "function") node.removeAttribute(name); else node.setAttribute?.(name, "");
    return true;
  }
  const next = String(val);
  if (node.getAttribute && node.getAttribute(name) === next) return false;
  node.setAttribute?.(name, next); return true;
}
function patchAttrs(node, attrs) { let c = false; if (node && attrs) for (const [k, v] of Object.entries(attrs)) if (patchAttr(node, k, v)) c = true; return c; }
function isSvgNode(node) {
  return Boolean(node && (node.namespaceURI === SVG_NS || (typeof node.className === "object" && node.className !== null)));
}
function patchClass(node, cls) {
  if (!node) return false; const next = String(cls || "").trim(), svg = isSvgNode(node);
  const prev = typeof node._fbClsStr === "string" ? node._fbClsStr : String(svg ? (node.getAttribute?.("class") ?? node.className?.baseVal ?? "") : (node.className || "")).trim();
  if (prev === next) return false;
  if (svg) node.setAttribute?.("class", next); else node.className = next;
  node._fbClsStr = next; return true;
}
function normState(m) {
  const r = String(m?.state || m?.status || m?.phase || "waiting").toLowerCase();
  if (m?.killed || r === "killed" || r === "failed" || r === "error") return "killed";
  if (r === "running" || r === "working" || r === "active" || r === "starting") return "working";
  if (r === "stalled" || r === "needs_you" || r === "issue") return "stalled";
  return (r === "stopped" || r === "done" || r === "completed") ? "stopped" : "waiting";
}
const fmtTok = (n) => { const v = Number(n || 0); return (!Number.isFinite(v) || v <= 0) ? "0" : v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `${(v / 1e3).toFixed(1)}k` : String(Math.round(v)); };
const fmtMs = (n) => { const v = Number(n); return !Number.isFinite(v) ? "" : (v >= 10 || Number.isInteger(v) ? String(Math.round(v)) : v.toFixed(1)); };
const isDirectPeerEdge = (msg, from, to) => Boolean(msg?.direct_peer === true || (from && to && from !== "coordinator" && to !== "coordinator" && from !== to));
function isDirectPeerMsg(msg) {
  if (!msg || typeof msg !== "object") return false;
  if (msg.direct_peer === true) return true;
  const from = String(msg.agent || ""); if (!from || from === "coordinator") return false;
  const parsed = parseMentions(msg), targets = [...parsed.names, ...(Array.isArray(msg.peer_targets) ? msg.peer_targets.map((x) => String(x || "")) : [])];
  if (!targets.length) { const re = /(?:^|[\s(])@([a-z0-9][a-z0-9_-]*)/gi; let mt; while ((mt = re.exec(String(msg.text || ""))) !== null) targets.push(mt[1]); }
  return targets.some((t) => t && t !== "coordinator" && t !== "all" && t !== from);
}
function parseMentions(msg) {
  if (!msg || typeof msg !== "object") return { names: [], all: false };
  let raw = msg.mentions; if (raw === undefined && typeof msg.mentions_json === "string") { try { raw = JSON.parse(msg.mentions_json); } catch { raw = []; } }
  const hasAll = Boolean(msg.all || msg.broadcast) || /(^|\W)@all\b/i.test(String(msg.text || ""));
  if (Array.isArray(raw)) { const ns = raw.filter((x) => typeof x === "string"); return { names: ns.filter((n) => n !== "all"), all: hasAll || ns.includes("all") }; }
  if (raw && typeof raw === "object") { const ls = Array.isArray(raw.names) ? raw.names : (Array.isArray(raw.mentions) ? raw.mentions : []); return { names: ls.filter((x) => typeof x === "string"), all: Boolean(raw.all || raw.broadcast || hasAll) }; }
  return { names: [], all: hasAll };
}

function moveChildAt(container, node, index) {
  const kids = container.children || []; if (kids[index] === node) return false;
  if (typeof container.insertBefore === "function") { container.insertBefore(node, kids[index] || null); return true; }
  if (Array.isArray(container.children)) {
    const i = container.children.indexOf(node); if (i >= 0) container.children.splice(i, 1);
    container.children.splice(Math.min(index, container.children.length), 0, node); node.parentNode = container; return true;
  }
  container.appendChild?.(node); return true;
}

function reconcileList(container, items, getKey, createEl, updateEl) {
  if (!container) return { count: 0, created: 0, updated: 0, removed: 0, nodes: [] };
  if (!(container._fbKeyMap instanceof Map)) {
    const m = new Map();
    for (const ch of Array.from(container.children || [])) { const k = ch?.getAttribute?.("data-key"); if (k && m.size < MAX_RECONCILE_KEYS) m.set(String(k), ch); }
    container._fbKeyMap = m;
  }
  const keyMap = container._fbKeyMap, list = Array.isArray(items) ? items.slice(0, MAX_RECONCILE_KEYS) : [], liveKeys = new Set(), desired = [];
  let created = 0, updated = 0, removed = 0;
  for (let i = 0; i < list.length; i++) {
    const item = list[i], key = String(getKey(item, i)); if (liveKeys.has(key)) continue; liveKeys.add(key);
    let node = keyMap.get(key);
    if (!node) {
      node = createEl(item, i); if (!node) continue;
      patchAttr(node, "data-key", key); keyMap.set(key, node); created += 1; updateEl?.(node, item, i, true);
    } else { updated += 1; updateEl?.(node, item, i, false); }
    desired.push(node);
  }
  for (const [k, stale] of [...keyMap.entries()]) if (!liveKeys.has(k)) { keyMap.delete(k); if (stale?.parentNode === container) container.removeChild(stale); removed += 1; }
  const dSet = new Set(desired);
  for (const ch of Array.from(container.children || [])) if (!dSet.has(ch)) { container.removeChild(ch); removed += 1; }
  for (let i = 0; i < desired.length; i++) moveChildAt(container, desired[i], i);
  while (keyMap.size > MAX_RECONCILE_KEYS) keyMap.delete(keyMap.keys().next().value);
  return { count: desired.length, created, updated, removed, nodes: desired };
}

function createShimmerText(doc, initialText, plainCls = "") {
  const wrap = mk(doc, "span", "fb-shimmer"), text = initialText == null ? "" : String(initialText);
  const plain = mk(doc, "span", plainCls ? `fb-shimmer-plain ${plainCls}` : "fb-shimmer-plain", text);
  const mask = mk(doc, "span", "fb-shimmer-mask"), track = mk(doc, "span", "fb-shimmer-track");
  mask.setAttribute("aria-hidden", "true"); track.setAttribute("data-text", text);
  add(wrap, plain, add(mask, track)); wrap.setAttribute("data-shimmer", "0");
  wrap._fbShimmer = { plain, track, text, active: false }; return wrap;
}
function updateShimmerText(el, text, active) {
  if (!el) return false;
  const nextText = text == null ? "" : String(text), nextAct = Boolean(active) && nextText.length > 0, refs = el._fbShimmer || {};
  let changed = false;
  if (refs.text !== nextText) { patchText(refs.plain || el, nextText); if (refs.track) patchAttr(refs.track, "data-text", nextText); refs.text = nextText; changed = true; }
  if (refs.active !== nextAct) { el.classList?.toggle("is-active", nextAct); patchAttr(el, "data-shimmer", nextAct ? "1" : "0"); refs.active = nextAct; changed = true; }
  el._fbShimmer = refs; return changed;
}

function findScrollAnchor(feedEl) {
  const feedTop = typeof feedEl?.getBoundingClientRect === "function" ? feedEl.getBoundingClientRect().top : 0;
  for (const ch of Array.from(feedEl?.children || [])) {
    if (ch?.getAttribute?.("data-role") === "empty") continue;
    if (typeof ch.getBoundingClientRect === "function") { const r = ch.getBoundingClientRect(); if (r.bottom >= feedTop) return { node: ch, top: r.top }; }
    else return { node: ch, top: null };
  }
  return null;
}

function appendFeedDelta(feedEl, newItems, renderItem, opts = {}) {
  if (!feedEl) return { appended: 0, total: 0, reset: false };
  const doc = opts.doc || feedEl.ownerDocument || globalThis.document, list = Array.isArray(newItems) ? newItems : [];
  const maxItems = Math.max(1, Math.min(MAX_FEED_NODES, Number(opts.maxItems || MAX_FEED_NODES))), follow = opts.follow !== false;
  const filterKey = opts.filterKey === undefined ? null : String(opts.filterKey), hl = Number(opts.highlightSeq || 0), unread = Number(opts.unreadAfterSeq || 0);
  if (!(feedEl._fbSeqMap instanceof Map)) feedEl._fbSeqMap = new Map();
  const seqMap = feedEl._fbSeqMap, didReset = Boolean(opts.reset || (filterKey !== null && feedEl._fbFilterKey !== filterKey));
  const prevTop = Number(feedEl.scrollTop || 0), anchor = (!follow && !didReset) ? findScrollAnchor(feedEl) : null;

  if (didReset) { while (feedEl.firstChild) feedEl.removeChild(feedEl.firstChild); seqMap.clear(); feedEl._fbHasUnreadDivider = false; if (filterKey !== null) feedEl._fbFilterKey = filterKey; }
  const emptyNode = Array.from(feedEl.children || []).find((c) => c?.getAttribute?.("data-role") === "empty");
  if (list.length > 0 && emptyNode) feedEl.removeChild(emptyNode);

  let appended = 0;
  for (let i = 0; i < list.length; i++) {
    const item = list[i]; if (!item) continue;
    const seq = Number(item.seq != null ? item.seq : i + 1), existing = seqMap.get(seq);
    if (existing) { existing.classList?.toggle("is-highlight", hl > 0 && seq === hl); continue; }
    if (unread > 0 && seq > unread && !feedEl._fbHasUnreadDivider && opts.showUnreadDivider !== false && doc) {
      const div = add(mk(doc, "div", "feed-unread-divider"), mk(doc, "span", "", "New")); div.setAttribute("data-role", "unread-divider");
      feedEl.appendChild(div); feedEl._fbHasUnreadDivider = true;
    }
    const node = renderItem(item, !didReset); if (!node) continue;
    patchAttr(node, "data-seq", String(seq)); node.classList?.toggle("is-highlight", hl > 0 && seq === hl);
    if (!didReset && opts.animateNew !== false) node.classList?.add("is-new");
    feedEl.appendChild(node); seqMap.set(seq, node); appended += 1;
  }
  while (seqMap.size > maxItems) { const k = seqMap.keys().next().value, old = seqMap.get(k); seqMap.delete(k); if (old?.parentNode === feedEl) feedEl.removeChild(old); }
  if (seqMap.size === 0 && doc && !Array.from(feedEl.children || []).some((c) => c?.getAttribute?.("data-role") === "empty")) {
    const ph = mk(doc, "div", "card muted", opts.emptyText || "No board messages match the current filter."); ph.setAttribute("data-role", "empty"); feedEl.appendChild(ph);
  }
  if (follow && (appended > 0 || didReset) && feedEl.scrollHeight != null) feedEl.scrollTop = feedEl.scrollHeight;
  else if (!follow && !didReset && appended > 0) {
    if (anchor?.node && anchor.top != null && typeof anchor.node.getBoundingClientRect === "function") {
      const d = anchor.node.getBoundingClientRect().top - anchor.top; if (Number.isFinite(d) && d !== 0) feedEl.scrollTop = Math.max(0, prevTop + d);
    } else feedEl.scrollTop = prevTop;
  }
  return { appended, total: seqMap.size, reset: didReset };
}

const peerEdgeLabel = (e) => (e.relayLatencyMs != null ? `direct · ${fmtMs(e.relayLatencyMs)}ms` : `direct ×${e.count}`);
return { SVG_NS, RING_META, stateFill, classifyRing, indexNodes, resolveHost, nodeRingId, edgeCurve, peerEdgeLabel, mk, add, svgEl, patchText, patchAttr, patchAttrs, patchClass, isSvgNode, normState, fmtTok, fmtMs, isDirectPeerEdge, isDirectPeerMsg, parseMentions, reconcileList, createShimmerText, updateShimmerText, appendFeedDelta };
});
