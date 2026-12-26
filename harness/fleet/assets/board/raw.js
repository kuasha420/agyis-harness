// SPDX-License-Identifier: Apache-2.0
// Interactive Raw JSON Inspector (zero-dep, pure-DOM, tree/diff/sections/search).
(function (root, factory) {
 const d = root.FleetBoardDom || (typeof require === "function" ? require("./dom.js") : null);
 const api = factory(d);
 root.FleetBoardRaw = api;
 if (typeof module === "object" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function (domMod) {
"use strict";
const SECTION_KEYS = ["fleet", "members", "messages", "nodes", "sub_swarms", "quota", "plan", "harvests"];
const MD = 12, MN = 2000, MTG = 512, MDE = 1000, DED = 2, MSC = 12000, IDENT = /^[A-Za-z_$][A-Za-z0-9_$]*$/;
const DIFF_SYM = { added: "+", changed: "~", removed: "-" };
const { mk, add, patchText: pt, patchAttr: pa, patchAttrs: pas, patchClass: pc } = domMod;
const hid = (n, f) => n?.classList?.toggle("hidden", Boolean(f)), on = (n, e, f) => n?.addEventListener?.(e, f);
const keys = Object.keys, jStr = JSON.stringify, isArr = Array.isArray;
const own = (o, k) => Boolean(o) && Object.hasOwn(o, k), isObj = (v) => Boolean(v) && typeof v === "object";
const pl = (n, w, s = "s") => `${n} ${w}${n === 1 ? "" : s}`;
const nonEmpty = (v) => Boolean(isArr(v) ? v.length : isObj(v) ? keys(v).length : v != null && v !== "");
const under = (p, r) => r === "$" || p === r || p.startsWith(`${r}.`) || p.startsWith(`${r}[`);
const escIn = (s) => jStr(String(s)).slice(1, -1), primIn = (v) => (typeof v === "string" ? escIn(v) : v === null ? "null" : String(v));
const childPath = (p, k, i) => (i ? `${p}[${k}]` : IDENT.test(String(k)) ? `${p}.${k}` : `${p}[${jStr(String(k))}]`);
const fmtSum = (v) => (isArr(v) ? `[${pl(v.length, "item")}]` : `{${pl(keys(v).length, "key")}}`);
const fmtPrev = (v) => (v == null ? (v === null ? "null" : "") : typeof v === "string" ? (v.length > 48 ? `${v.slice(0, 45)}…` : v) : isObj(v) ? fmtSum(v) : String(v));
const subD = (de, v) => Boolean(de && (de.kind === "added" || de.kind === "removed" || (de.kind === "changed" && isObj(v))));
const clr = (n) => { while (n?.firstChild) n.removeChild(n.firstChild); };
const kidsOf = (v, p) => (isArr(v) ? v.map((x, i) => ({ k: i, v: x, p: childPath(p, i, true), idx: true, f: null })) : keys(v).map((k) => ({ k, v: v[k], p: childPath(p, k, false), idx: false, f: null })));
const setCap = (m, k, v, lim) => { m.delete(k); while (m.size >= lim) m.delete(m.keys().next().value); m.set(k, v); };
function cntSub(s, q) { if (!q) return 0; const lo = String(s).toLowerCase(); let n = 0, i = 0; while ((i = lo.indexOf(q, i)) !== -1) { n += 1; i += q.length; } return n; }
function putMark(doc, par, text, q) {
 const s = String(text); if (!q) { par.appendChild(doc.createTextNode(s)); return; }
 const lo = s.toLowerCase(); let l = 0, i;
 while ((i = lo.indexOf(q, l)) !== -1) { if (i > l) par.appendChild(doc.createTextNode(s.slice(l, i))); par.appendChild(mk(doc, "mark", "json-hit", s.slice(i, i + q.length))); l = i + q.length; }
 if (l < s.length) par.appendChild(doc.createTextNode(s.slice(l)));
}
function keepNode(p, v, inD, inS, ctx, forced) {
 const de = forced || ctx.fd?.byPath?.get(p) || null, sd = inD || subD(de, v);
 if (ctx.onlyD && !sd && !de && !ctx.fd?.ancestors?.has(p)) return null;
 const ss = inS || Boolean(ctx.sRes?.containerHits?.has(p));
 return (ctx.hasS && !ss && !ctx.sRes?.matched?.has(p) && !ctx.sRes?.ancestors?.has(p)) ? null : { de, sd, ss };
}
function computeJsonDiff(prev, curr, basePath = "$") {
 const bp = new Map(), an = new Set(), rc = new Map(), c = { added: 0, changed: 0, removed: 0 };
 if (prev == null) return { byPath: bp, ancestors: an, removedChildren: rc, count: 0, ...c };
 const walk = (a, b, p, d) => {
  if (bp.size >= MDE || Object.is(a, b)) return false;
  if (d >= MD || !isObj(a) || !isObj(b) || isArr(a) !== isArr(b)) {
   if (isObj(a) && isObj(b) && d >= MD) { try { if (jStr(a) === jStr(b)) return false; } catch {} }
   bp.set(p, { kind: "changed", prev: a, next: b }); c.changed += 1; return true;
  }
  const arr = isArr(b), bKs = arr ? b.map((_, i) => i) : keys(b), aKs = arr ? a.map((_, i) => i) : keys(a);
  let any = false;
  for (const k of bKs) {
   if (bp.size >= MDE) break;
   const cp = childPath(p, k, arr);
   if (!own(a, k)) { bp.set(cp, { kind: "added", next: b[k] }); c.added += 1; any = true; }
   else if (walk(a[k], b[k], cp, d + 1)) any = true;
  }
  for (const k of aKs) {
   if (bp.size >= MDE || own(b, k)) continue;
   const cp = childPath(p, k, arr), f = { kind: "removed", prev: a[k] };
   bp.set(cp, f); c.removed += 1; any = true;
   (rc.get(p) || rc.set(p, []).get(p)).push({ k, v: a[k], p: cp, idx: arr, f });
  }
  if (any) an.add(p);
  return any;
 };
 walk(prev, curr, basePath, 0);
 return { byPath: bp, ancestors: an, removedChildren: rc, count: c.added + c.changed + c.removed, ...c };
}
function diffInScope(fd, r) { if (!fd?.count) return 0; if (r === "$") return fd.count; let n = 0; for (const p of fd.byPath.keys()) if (under(p, r)) n += 1; return n; }
function collectSearchMatches(val, query, basePath = "$", diff = null, onlyDiff = false, maxD = MD) {
 const m = new Set(), an = new Set(), ch = new Set(), q = String(query || "").trim().toLowerCase();
 if (!q) return { matched: m, ancestors: an, containerHits: ch, totalHits: 0 };
 let tot = 0, vis = 0;
 const ctx = { fd: diff, onlyD: onlyDiff, sRes: null, hasS: false };
 const scan = (v, key, p, d, inD) => {
  if (vis >= MSC) return false;
  vis += 1;
  const f = keepNode(p, v, inD, false, ctx, null); if (!f) return false;
  const h = (key != null ? cntSub(escIn(key), q) : 0) + (!isObj(v) ? cntSub(primIn(v), q) : 0);
  if (h > 0) { tot += h; m.add(p); if (isObj(v)) ch.add(p); }
  let hit = false;
  if (isObj(v) && d < maxD) {
   for (const it of [...kidsOf(v, p), ...(diff?.removedChildren?.get(p) || [])]) {
    if (vis >= MSC) break;
    if (scan(it.v, it.idx ? null : it.k, it.p, d + 1, it.f ? true : f.sd)) hit = true;
   }
  }
  if (hit) an.add(p);
  return h > 0 || hit;
 };
 scan(val, null, basePath, 0, false);
 return { matched: m, ancestors: an, containerHits: ch, totalHits: tot };
}
function extractVisibleJson(val, basePath, opts = {}) {
 const { diff, onlyDiff, searchRes, hasSearch, maxDepth = MD } = opts;
 if (!onlyDiff && !hasSearch) return val;
 const ctx = { fd: diff, onlyD: onlyDiff, sRes: searchRes, hasS: hasSearch };
 const prune = (v, p, d, inD, inS) => {
  const f = keepNode(p, v, inD, inS, ctx, null); if (!f) return undefined;
  if (!isObj(v) || d >= maxDepth) return v;
  const o = isArr(v) ? [] : {};
  for (const it of kidsOf(v, p)) { const pv = prune(it.v, it.p, d + 1, f.sd, f.ss); if (pv !== undefined) { if (isArr(v)) o.push(pv); else o[it.k] = pv; } }
  return o;
 };
 const res = prune(val, basePath, 0, false, false);
 return res === undefined ? (isArr(val) ? [] : {}) : res;
}
function createRawInspector(els = {}, opts = {}) {
 const { container: C, meta: M, search: S, matches: MT, diffOnly: DO, diffBadge: DB, pinBtn: PB, sections: SE, expandBtn: EX, collapseBtn: CO, copyBtn: CP, copyFullBtn: CF } = els;
 const doc = opts.doc || C?.ownerDocument || globalThis.document, copyText = opts.copyText || (async () => {}), onToast = opts.onToast || (() => {});
 const maxD = Math.max(1, Number(opts.maxDepth || MD)), maxN = Math.max(10, Number(opts.maxNodes || MN));
 const T = (s) => doc.createTextNode(s), sp = (c, t) => mk(doc, "span", c, t), punc = (t) => sp("json-punc", t), dv = (c, ...cs) => add(mk(doc, "div", c), ...cs);
 const stop = (fn) => (ev) => { ev?.stopPropagation?.(); return fn(ev); };
 const btn = (c, t, at, fn) => { const b = mk(doc, "button", c, t); b.type = "button"; if (at) pas(b, at); if (fn) on(b, "click", fn); return b; };
 const st = { snap: null, prev: null, pin: null, fid: "", etag: "", sec: "all", onlyD: false, q: "", defD: DED, tog: new Map(), sTog: new Map(), cT: null, cfT: null, dCnt: 0, mCnt: 0, rN: 0, tr: 0 };
 const lsns = [], listen = (n, e, f) => { if (!n?.addEventListener) return; n.addEventListener(e, f); lsns.push([n, e, f]); };
 const clrTog = () => { st.tog.clear(); st.sTog.clear(); }, base = () => (st.pin !== null ? st.pin : st.prev);
 const scope = () => { const s = isObj(st.snap) ? st.snap : {}; return (st.sec !== "all" && own(s, st.sec)) ? { val: s[st.sec], root: childPath("$", st.sec, false), sec: st.sec } : { val: s, root: "$", sec: "all" }; };
 const viewCtx = () => {
  const snap = isObj(st.snap) ? st.snap : {}, bSnap = base(), fd = computeJsonDiff(bSnap, snap, "$");
  if (st.sec !== "all" && !own(snap, st.sec)) st.sec = "all";
  const { val, root, sec } = scope(), q = st.q.trim().toLowerCase(), hasS = q.length > 0;
  const sRes = hasS ? collectSearchMatches(val, q, root, fd, st.onlyD, maxD) : null;
  return { snap, bSnap, fd, val, root, sec, q, hasS, sRes, ctx: { fd, onlyD: st.onlyD, sRes, hasS } };
 };
 const isOpen = (p, d, aS, aD) => (st.q && st.sTog.has(p) ? st.sTog.get(p) : aS ? true : st.tog.has(p) ? st.tog.get(p) : aD ? true : d < st.defD);
 const toggle = (p, cur) => { setCap(st.q ? st.sTog : st.tog, p, !cur, MTG); render(); };
 const qStr = (c, t, q) => { const s = sp(c); s.appendChild(T('"')); putMark(doc, s, escIn(t), q); s.appendChild(T('"')); return s; };
 const mkP = (v, q) => { if (typeof v === "string") return qStr("json-str", v, q); const s = sp(v === null ? "json-null" : typeof v === "boolean" ? "json-bool" : "json-num"); putMark(doc, s, v === null ? "null" : String(v), q); return s; };
 const mkK = (k, p, q) => { const s = qStr("json-key", k, q); pas(s, { "data-path": p, title: `Copy path: ${p}` }); on(s, "click", stop(async () => { await copyText(p); onToast(`Copied path: ${p}`); })); return s; };
 const mkCp = (v, p) => btn("json-val-copy", null, { "aria-label": `Copy ${p}`, title: "Copy value", "data-copy-path": p }, stop(async () => { await copyText(typeof v === "string" ? v : jStr(v, null, 2)); onToast(`Copied value: ${p}`); }));
 const pill = (n, show, c, t) => { if (!n) return; hid(n, !show); if (show) { pc(n, c); pt(n, t); } };
 function renderSections(snap, fd) {
  if (!SE) return;
  clr(SE);
  const addSec = (sec, cnt) => {
   const act = st.sec === sec, b = btn(`ch-pill raw-sec-pill${act ? " active" : ""}`, null, { role: "tab", "data-section": sec, "aria-selected": String(act) }, () => setSection(sec));
   b.appendChild(T(sec === "all" ? "All" : sec));
   if (cnt > 0) b.appendChild(sp("raw-sec-diff", String(cnt)));
   SE.appendChild(b);
  };
  addSec("all", 0);
  for (const k of SECTION_KEYS) {
   if (!own(snap, k)) continue;
   const p = childPath("$", k, false), n = fd.count ? diffInScope(fd, p) : 0;
   if (nonEmpty(snap[k]) || n > 0 || st.sec === k) addSec(k, n);
  }
 }
 function render() {
  const { snap, bSnap, fd, val, root, sec, q, hasS, sRes, ctx } = viewCtx();
  renderSections(snap, fd);
  const dCnt = diffInScope(fd, root);
  st.dCnt = dCnt; st.mCnt = sRes ? sRes.totalHits : 0;
  if (DO) DO.checked = st.onlyD;
  pill(DB, Boolean(bSnap || dCnt), `pill ${dCnt ? "pill-warn" : "pill-muted"}`, pl(dCnt, "diff"));
  pill(MT, hasS, `pill ${st.mCnt ? "pill-info" : "pill-muted"}`, pl(st.mCnt, "match", "es"));
  if (PB) { const p = st.pin !== null; PB.classList?.toggle("is-on", p); pa(PB, "aria-pressed", String(p)); pt(PB, p ? "Reset diff" : "Pin"); }
  hid(CF, !(sec !== "all" || st.onlyD || hasS));
  if (C) {
   clr(C);
   const bg = { n: 0, tr: 0 };
   const build = (v, key, p, d, comma, inD, inS, forced) => {
    const flt = keepNode(p, v, inD, inS, ctx, forced); if (!flt) return null;
    const { de, sd, ss } = flt; bg.n += 1;
    const cont = isObj(v), arrV = isArr(v), kids = cont ? [...kidsOf(v, p), ...(fd.removedChildren.get(p) || [])] : null;
    const hasK = Boolean(kids?.length), wrap = dv("json-node"), row = dv(`json-row${de ? ` diff-${de.kind}` : ""}`);
    pas(wrap, { role: "treeitem", "data-path": p });
    if (de) { const b = sp(`json-diff-badge diff-b-${de.kind}`, DIFF_SYM[de.kind]); pas(b, { "data-diff": de.kind, title: de.kind === "changed" ? `Was ${fmtPrev(de.prev)}` : de.kind }); row.appendChild(b); }
    const kEls = key !== null ? [mkK(key, p, q), punc(": ")] : [], cm = comma ? punc(",") : null;
    if (!hasK || d >= maxD) return add(wrap, add(row, sp("json-leaf-sp"), ...kEls, !cont ? mkP(v, q) : hasK ? sp("json-trunc", `… depth limit (${fmtSum(v)})`) : punc(arrV ? "[]" : "{}"), cm, mkCp(v, p)));
    const open = isOpen(p, d, Boolean(hasS && sRes.ancestors.has(p)), Boolean(st.onlyD && fd.ancestors.has(p)));
    pa(wrap, "aria-expanded", String(open));
    const tog = btn("json-tog", open ? "▼" : "▶", { "aria-expanded": String(open), "aria-label": open ? "Collapse" : "Expand" }, stop(() => toggle(p, open)));
    if (!open) {
     const cnt = sp("json-cnt", fmtSum(v)); pa(cnt, "title", "Expand"); on(cnt, "click", stop(() => toggle(p, open)));
     return add(wrap, add(row, tog, ...kEls, cnt, cm, mkCp(v, p)));
    }
    add(row, tog, ...kEls, punc(arrV ? "[" : "{"), mkCp(v, p));
    const grp = dv("json-children"), vis = kids.filter((it) => keepNode(it.p, it.v, sd, ss, ctx, it.f));
    pa(grp, "role", "group");
    for (let i = 0; i < vis.length; i++) {
     if (bg.n >= maxN) { const left = vis.length - i; bg.tr += left; grp.appendChild(dv("json-row json-trunc-row", sp("json-trunc", `… ${pl(left, "more item")}`))); break; }
     const ch = build(vis[i].v, vis[i].idx ? null : vis[i].k, vis[i].p, d + 1, i < vis.length - 1, sd, ss, vis[i].f);
     if (ch) grp.appendChild(ch);
    }
    return add(wrap, row, grp, dv("json-row json-close", sp("json-leaf-sp"), punc(`${arrV ? "]" : "}"}${comma ? "," : ""}`)));
   };
   if (st.onlyD && dCnt === 0) C.appendChild(dv("json-empty muted", T("No changes since previous snapshot.")));
   else if (hasS && sRes.totalHits === 0) C.appendChild(dv("json-empty muted", T(`No matches for "${st.q.trim()}".`)));
   else { const rEl = build(val, null, root, 0, false, false, false, null); if (rEl) C.appendChild(rEl); }
   st.rN = bg.n; st.tr = bg.tr;
  }
  if (M) pt(M, [`ETag: ${st.etag || "-"}`, `${jStr(snap, null, 2).length} bytes`, sec !== "all" ? `section: ${sec}` : "", st.onlyD ? pl(dCnt, "diff") : "", st.tr > 0 ? `capped at ${maxN} nodes` : ""].filter(Boolean).join(" · "));
 }
 function getVisibleJson() {
  const { val, root, fd, sRes, hasS } = viewCtx();
  return (!st.onlyD && !hasS) ? val : extractVisibleJson(val, root, { diff: fd, onlyDiff: st.onlyD, searchRes: sRes, hasSearch: hasS, maxDepth: maxD });
 }
 function update(snap, prevSnap, meta) {
  const next = isObj(snap) ? snap : {}, nextFid = String(next?.fleet?.fleet_id || "");
  if (st.fid && nextFid && st.fid !== nextFid) { st.prev = null; st.pin = null; clrTog(); }
  if (prevSnap !== undefined) st.prev = prevSnap;
  else if (st.snap && st.snap !== next && st.fid === nextFid) st.prev = st.snap;
  st.fid = nextFid; st.snap = next;
  st.etag = typeof meta === "string" ? meta : (meta && typeof meta === "object" && meta.etag !== undefined) ? String(meta.etag || "") : String(next.etag || st.etag);
  if (!(meta && typeof meta === "object" && meta.render === false)) render();
 }
 const setSection = (s) => { st.sec = String(s || "all"); render(); }, setOnlyDiff = (f) => { st.onlyD = Boolean(f); render(); };
 const setSearch = (q) => { st.q = String(q || ""); st.sTog.clear(); if (S && S.value !== st.q) S.value = st.q; render(); };
 const togglePin = () => { st.pin = st.pin !== null ? null : (st.snap || {}); render(); };
 const expandAll = () => { st.defD = maxD + 1; clrTog(); render(); }, collapseAll = () => { st.defD = 1; clrTog(); render(); };
 const bindCp = (b, getD, lbl, tk, msg) => listen(b, "click", async () => { await copyText(jStr(getD(), null, 2)); if (b) { pt(b, "Copied!"); clearTimeout(st[tk]); st[tk] = setTimeout(() => pt(b, lbl), 1400); } onToast(typeof msg === "function" ? msg() : msg); });
 listen(S, "input", () => setSearch(S.value)); listen(DO, "change", () => setOnlyDiff(DO.checked));
 listen(PB, "click", togglePin); listen(EX, "click", expandAll); listen(CO, "click", collapseAll);
 bindCp(CP, getVisibleJson, "Copy JSON", "cT", () => (st.sec !== "all" || st.onlyD || st.q.trim() ? "Copied filtered JSON" : "Copied snapshot JSON"));
 bindCp(CF, () => st.snap || {}, "Copy Full", "cfT", "Copied full snapshot JSON");
 return {
  update, render, setSection, setOnlyDiff, setSearch, togglePin, expandAll, collapseAll, getVisibleJson,
  getState: () => ({ section: st.sec, onlyDiff: st.onlyD, search: st.q, pinned: st.pin !== null, diffCount: st.dCnt, matchCount: st.mCnt, renderedNodes: st.rN, truncated: st.tr, toggledCount: st.tog.size }),
  destroy() { clearTimeout(st.cT); clearTimeout(st.cfT); for (const [n, e, f] of lsns) n?.removeEventListener?.(e, f); lsns.length = 0; },
 };
}
return { SECTION_KEYS, MAX_DEPTH: MD, MAX_RENDER_NODES: MN, MAX_TOGGLED_PATHS: MTG, DEFAULT_EXPAND_DEPTH: DED, childPath, computeJsonDiff, collectSearchMatches, extractVisibleJson, createRawInspector };
});
