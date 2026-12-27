// SPDX-License-Identifier: Apache-2.0
// Native Fleet Board Frontend (zero-dep vanilla JS, keyed DOM diff, SSE + fallback).
(function (root, factory) {
 const b = root.FleetBoardBridge || (typeof require === "function" ? require("./bridge.js") : null);
 const d = root.FleetBoardDom || (typeof require === "function" ? require("./dom.js") : null);
 const h = root.FleetBoardHive || (typeof require === "function" ? require("./hive.js") : null);
 const g = root.FleetBoardGraph || (typeof require === "function" ? require("./graph.js") : null);
 const r = root.FleetBoardRaw || (typeof require === "function" ? require("./raw.js") : null);
 const api = factory(b, d, h, g, r);
 root.FleetBoardApp = api;
 if (typeof module === "object" && module.exports) module.exports = api;
 if (typeof root.document !== "undefined" && root.document.getElementById?.("board")) api.createFleetBoardApp();
})(typeof globalThis !== "undefined" ? globalThis : this, function (bridgeMod, domMod, hiveMod, graphMod, rawMod) {
"use strict";
const POLL_ACTIVE_MS = 1500, POLL_IDLE_MS = 5000, POLL_HIDDEN_MS = 60000, SSE_TICK_DEBOUNCE_MS = 250;
const MAX_MESSAGES = 200, MAX_SCREENSHOTS = 24, MAX_ALERTS = 32, MAX_HARVESTS = 64, MAX_NODES = 64;
const MD_INLINE_RE = /(?:^|(?<=\n))[ \t]*#{1,6}[ \t]+([^\n]+)|`([^`\n]+)`|\*\*((?:[^*\n]|\*(?!\*))+)\*\*|(@#[a-z][a-z0-9-]{0,23}|@[\w-]+|#[1-9]\d{0,7})/gi;
const MD_INNER_RE = /`([^`\n]+)`|(@#[a-z][a-z0-9-]{0,23}|@[\w-]+|#[1-9]\d{0,7})/gi;
const { arr, lo, trunc, resolveHost, fmtHostLabel, fmtWorkspaceLabel, fmtQuotaSummary, mk, add, svgEl, patchText: pt, patchAttr: pa, patchClass: pc, normState, fmtMemberTok, fmtGpuShort, stripMdInline, fmtMs, isDirectPeerMsg, parseMentions, reconcileList: rec, createShimmerText: mkShim, updateShimmerText: upShim, appendFeedDelta } = domMod;
const hid = (n, f) => n?.classList?.toggle("hidden", Boolean(f));
const on = (n, ev, fn) => n?.addEventListener?.(ev, fn);
const mkBtn = (doc, cls, text, fn) => { const b = mk(doc, "button", cls, text); b.type = "button"; if (fn) b.addEventListener("click", fn); return b; };
const shSq = (s) => `'${String(s).replace(/'/g, "'\\''")}'`;
function fmtTime(raw) {
 if (!raw) return "";
 const ms = typeof raw === "number" ? raw : Date.parse(String(raw).replace(" ", "T"));
 if (!Number.isFinite(ms)) return String(raw);
 try { return new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); } catch { return String(raw); }
}
function safeFrameUrl(s) {
 const raw = (typeof s?.url === "string" && s.url) || (typeof s?.path === "string" && s.path.startsWith("/") ? `/api/frame?path=${encodeURIComponent(s.path)}` : "");
 return (raw.startsWith("/api/") || raw.startsWith("./api/")) ? raw : "";
}
function stripCodeSpans(raw) {
 const s = String(raw || "");
 return s.includes("`") ? s.replace(/```[\s\S]*?```/g, "\n").replace(/``[^\n]*?``/g, " ").replace(/`[^`\n]*`/g, " ") : s;
}
function parseTags(m) {
 const out = [], k = lo(m?.kind), isB = k === "brief", clean = isB ? "" : stripCodeSpans(m?.text);
 if (!isB && (k === "done" || (typeof m?.is_done === "boolean" ? m.is_done : /\[done\]/i.test(clean)))) out.push("done");
 if (!isB && (k === "stall" || (typeof m?.is_stall === "boolean" ? m.is_stall : /\[stall\]/i.test(clean)))) out.push("stall");
 if (!isB && (k === "blocker" || (typeof m?.is_blocker === "boolean" ? m.is_blocker : /\[(?:blocker|need-human)\]/i.test(clean)))) out.push("blocker");
 if (k === "error") out.push("error");
 return out;
}
function memberMatchesMention(memberLower, tokenLower) {
 if (!memberLower || !tokenLower) return false;
 if (memberLower === tokenLower) return true;
 return memberLower.startsWith(`${tokenLower}-`) && /^\d+$/.test(memberLower.slice(tokenLower.length + 1));
}
function extractExplicitMentions(m) {
 const parsed = parseMentions(m), out = new Set(parsed.names.map(lo).filter((n) => n && n !== "all"));
 const clean = stripCodeSpans(m?.text);
 if (!out.size) {
  const re = /(?:^|[^\w.-])@([a-z0-9][a-z0-9_-]{0,63})(?![a-z0-9_-])/gi;
  let mt; while ((mt = re.exec(clean)) !== null) { const tok = lo(mt[1]); if (tok && tok !== "all") out.add(tok); }
 }
 const hasAll = typeof m?.broadcast === "boolean" ? m.broadcast : (typeof m?.all === "boolean" ? m.all : /(?:^|[^\w.-])@all(?![a-z0-9_-])/i.test(clean));
 return { names: [...out], all: hasAll };
}
function buildDoneTracker(messages, members) {
 const latestDoneSeq = new Map(), latestAssignSeq = new Map(), roster = arr(members).map((m) => lo(m?.name)).filter(Boolean);
 for (let i = 0; i < arr(messages).length; i++) {
  const m = messages[i]; if (!m || typeof m !== "object") continue;
  const seq = Number(m.seq || i + 1), sender = lo(m.agent), k = lo(m.kind), tags = parseTags(m);
  if (tags.includes("done") && sender) latestDoneSeq.set(sender, Math.max(latestDoneSeq.get(sender) || 0, seq));
  if (tags.includes("blocker") && sender) latestAssignSeq.set(sender, Math.max(latestAssignSeq.get(sender) || 0, seq));
  if (!(k === "brief" || (!tags.includes("done") && !tags.includes("stall") && !/^(?:fleet-)?monitor(?:-\d+)?$/i.test(sender)))) continue;
  const ment = extractExplicitMentions(m);
  for (const tok of ment.names) {
   if (tok === sender) continue;
   let hit = false;
   for (const rName of roster) if (rName !== sender && memberMatchesMention(rName, tok)) { latestAssignSeq.set(rName, Math.max(latestAssignSeq.get(rName) || 0, seq)); hit = true; }
   if (!hit) latestAssignSeq.set(tok, Math.max(latestAssignSeq.get(tok) || 0, seq));
  }
  if (k === "brief" && ment.all) for (const rName of roster) if (rName !== sender) latestAssignSeq.set(rName, Math.max(latestAssignSeq.get(rName) || 0, seq));
 }
 return { latestDoneSeq, latestAssignSeq };
}
function isTaskDone(name, mem, tracker, fleetDone) {
 const rawSt = lo(mem?.state || mem?.status || mem?.phase || "waiting"), st = normState(mem), key = lo(name);
 if (rawSt === "failed" || rawSt === "error" || st === "working" || st === "stalled") return false;
 const doneSeq = tracker?.latestDoneSeq?.get(key) || 0, assignSeq = tracker?.latestAssignSeq?.get(key) || 0;
 const hasFreshDone = doneSeq > 0 && doneSeq > assignSeq;
 if (st === "stopped") return rawSt === "done" || rawSt === "completed" || doneSeq === 0 || hasFreshDone;
 if (st === "killed") return hasFreshDone || Boolean(fleetDone);
 return hasFreshDone;
}
function dedupeHarvests(list) {
 const byW = new Map(), order = [];
 for (let i = 0; i < list.length; i++) {
  const h = list[i]; if (!h || typeof h !== "object") continue;
  const k = lo(h.worker_name) || lo(h.branch_name) || `#${i}`, id = Number(h.id || 0), ts = String(h.updated_at || h.created_at || "");
  const prev = byW.get(k);
  if (!prev) { byW.set(k, { h, id, ts }); order.push(k); }
  else if (id > prev.id || (id === prev.id && ts > prev.ts)) byW.set(k, { h, id, ts });
 }
 return order.map((k) => byW.get(k).h);
}
function mergeMessages(prev, next) {
 const bySeq = new Map();
 for (const m of prev || []) if (m?.seq != null) bySeq.set(Number(m.seq), m);
 for (const m of next || []) if (m?.seq != null) bySeq.set(Number(m.seq), m);
 const res = [...bySeq.values()].sort((a, b) => Number(a.seq || 0) - Number(b.seq || 0));
 return res.length > MAX_MESSAGES ? res.slice(res.length - MAX_MESSAGES) : res;
}
function fleetTs(f) {
 const raw = f?.updated_at || f?.created_at || f?.ts || 0;
 if (typeof raw === "number") return Number.isFinite(raw) ? raw : 0;
 const ms = Date.parse(String(raw).replace(" ", "T")); return Number.isFinite(ms) ? ms : 0;
}
function sortFleets(list) {
 return arr(list).map((f, i) => ({ f, i })).sort((a, b) => {
  const aA = lo(a.f?.status) === "active" ? 0 : 1, bA = lo(b.f?.status) === "active" ? 0 : 1;
  if (aA !== bA) return aA - bA;
  const d = fleetTs(b.f) - fleetTs(a.f); return d !== 0 ? d : a.i - b.i;
 }).map((x) => x.f);
}
function sanitizeActivityLabel(raw) {
 const s = String(raw ?? "").replace(/\s+/g, " ").trim(); if (!s) return "";
 const tm = /^turn\s*#(\d+)\s*:\s*(.*)$/i.exec(s), turnNum = tm ? tm[1] : "", rest = tm ? tm[2].trim() : s;
 if (tm && !rest) return `running turn #${turnNum}`;
 const bm = /^\[FLEET-BOARD\s+#(\d+)\b[^\]]*\]/i.exec(rest);
 if (bm) return `handling board #${bm[1]}`;
 if (/^\[FLEET-WAKE\b/i.test(rest)) return "processing wakeup";
 if (/^\/swarm(?:\s|$)/i.test(rest)) return turnNum ? `running sub-swarm turn #${turnNum}` : "running sub-swarm";
 if (/^@[A-Za-z0-9][A-Za-z0-9_-]{0,63}\b/.test(rest)) return turnNum ? `running turn #${turnNum}` : ((/you are /i.test(rest) || rest.length > 48) ? "processing brief" : rest.slice(0, 120));
 return rest.slice(0, 120);
}
const isImmediateSseKind = (k) => { const s = lo(k).trim(); return s === "done" || s.startsWith("action:") || s === "post" || s === "board:peer"; };
function deriveOverviewThreads(plan, membersArr, nodeByAlias, localAnchor) {
 const p = plan && typeof plan === "object" ? plan : {};
 if (arr(p.threads).length) return { threads: p.threads, autoDerived: false };
 if (p.tasks && typeof p.tasks === "object" && Object.keys(p.tasks).length) return { threads: [{ id: "default", title: "Active Assignments", goal: "", tasks: Object.keys(p.tasks) }], autoDerived: false };
 const list = arr(membersArr).filter((m) => m && m.name); if (!list.length) return { threads: [], autoDerived: false };
 const rRank = (r) => (r === "coordinator" ? 0 : r === "lead" ? 1 : r === "monitor" ? 3 : 2), byHost = new Map();
 for (const m of list) {
  const host = resolveHost(m, nodeByAlias || new Map(), localAnchor || ""), lbl = fmtHostLabel(m.node_alias || m.host_label || host, m.resolved_node, localAnchor || "");
  if (!byHost.has(host)) byHost.set(host, { host, lbl, members: [] });
  byHost.get(host).members.push(m);
 }
 const gs = [...byHost.values()];
 return {
  autoDerived: true,
  threads: gs.map((g) => {
   g.members.sort((a, b) => rRank(lo(a.role)) - rRank(lo(b.role)) || String(a.name).localeCompare(String(b.name)));
   const roles = [...new Set(g.members.map((m) => String(m.role || "worker")))].join(", ");
   return {
    id: gs.length === 1 ? "auto:roster" : `auto:roster:${g.host}`, title: gs.length === 1 ? "Active Fleet Roster" : `Active Fleet Roster · ${g.lbl}`,
    goal: `${g.members.length} member${g.members.length === 1 ? "" : "s"} · ${roles}`,
    tasks: g.members.map((m) => ({ id: String(m.name), name: String(m.name), member: String(m.name), title: [String(m.role || "worker"), sanitizeActivityLabel(m.activity) || normState(m)].filter(Boolean).join(" · "), node: g.lbl, status: normState(m) })),
   };
  }),
 };
}
function formatTaskDesc(val, mem, st) {
 if (typeof val === "string" && val.trim()) return sanitizeActivityLabel(val.trim());
 if (val && typeof val === "object") {
  let stDisp = val.status ? String(val.status) : "";
  if (stDisp && mem && normState({ state: stDisp }) !== st) stDisp = st;
  const rawT = val.title || val.summary || val.description || val.task || "";
  const p = [rawT ? sanitizeActivityLabel(rawT) : "", val.node ? `@${val.node}` : "", stDisp ? `[${stDisp}]` : ""].filter(Boolean).join(" · ");
  if (p) return p;
 }
 return sanitizeActivityLabel(mem?.activity) || st;
}
function deriveAlerts(snap) {
 const out = [], seen = new Set();
 const push = (a) => {
  if (!a || out.length >= MAX_ALERTS) return;
  const k = String(a.id || (a.kind === "stall" && a.member ? `stall:${a.member}` : (a.kind === "harvest_fail" && a.member ? `harvest_fail:${lo(a.member)}` : ((a.kind === "blocker_post" || a.kind === "stall_post") && a.seq ? `${a.kind}:${a.seq}` : `${a.kind || "a"}:${a.member || ""}:${a.title || a.message || ""}`))));
  if (!seen.has(k)) { seen.add(k); out.push({ ...a, _key: k }); }
 };
 for (const a of arr(snap?.alerts)) push(a);
 const q = snap?.quota;
 if (q && (q.decision === "block" || q.decision === "soft_warn")) {
  const hasDual = q.gemini_remaining_pct != null && q.third_party_remaining_pct != null;
  const pct = hasDual
   ? `Gemini ${Number(q.gemini_remaining_pct).toFixed(0)}% · 3P ${Number(q.third_party_remaining_pct).toFixed(0)}%`
   : (q.remaining_pct != null ? `${Number(q.remaining_pct).toFixed(1)}%` : "low");
  push({ id: `quota:${q.decision}`, severity: q.decision === "block" ? "danger" : "warn", kind: "quota", title: q.decision === "block" ? "Quota Floor Reached" : "Quota Soft Warning", message: `Ultra 20x headroom ${pct}${q.recommended_effort ? ` · effort -> ${q.recommended_effort}` : ""}` });
 }
 for (const n of arr(snap?.nodes)) if (n?.reachable === false) push({ id: `node:${n.alias}`, severity: "danger", kind: "unreachable", title: `Node Unreachable: ${n.alias}`, message: n.error || "SSH probe failed", node_alias: n.alias });
 for (const m of arr(snap?.members)) if (normState(m) === "stalled") push({ id: `stall:${m.name}`, severity: "warn", kind: "stall", title: `Member Stalled: ${m.name}`, message: m.activity || "No recent heartbeat", member: m.name });
 return out;
}
function createFleetBoardApp(options = {}) {
 const doc = options.doc || globalThis.document, win = options.win || globalThis.window;
 const bridge = options.bridge || bridgeMod?.getFleetBridge?.() || null, autoPoll = options.autoPoll !== false;
 const $ = (id) => doc.getElementById(id), sp = (c, t) => mk(doc, "span", c, t), dv = (c, ...cs) => add(mk(doc, "div", c), ...cs);
 const computeTelemetryBars = hiveMod?.computeTelemetryBars, resolveSubSwarm = hiveMod?.resolveSubSwarm;
 const el = {};
 for (const tok of "loading empty:empty-state board fleet-select live-pill live-label quota-pill nodes-pill theme-toggle wsStrip:workspace-strip wsLabel:workspace-label wsClear:workspace-clear tabBadgeOv:tab-badge-overview tab-count-board tab-count-members ov-alerts ov-goal ov-threads ov-harvests ov-shots f-search f-expand-msgs f-follow channel-pills feed jumpLatest:btn-jump-latest composer compCh:composer-channel compIn:composer-input compSend:composer-send compSt:composer-status m-summary m-hide-killed members-list viewHiveBtn:view-hive viewGraphBtn:view-graph hive-zoom-controls hive-stage hive-viewport hive-svg hive-shimmer-strip graph-stage fleet-graph g-slider gStart:g-step-start gBack:g-step-back g-play gFwd:g-step-fwd g-live g-expand-all g-hide-killed g-replay-label g-caption raw-meta raw-copy raw-json inspDrawer:inspector-drawer insp-title insp-badges insp-close insp-meta insp-shimmer insp-actions insp-subworkers insp-feed insp-shots insp-steer-form insp-steer-target insp-steer-input inspSteerDryRun:insp-steer-dryrun insp-steer-send insp-steer-status lb:lightbox lbImg:lightbox-img lbCap:lightbox-caption lbSeq:lightbox-seq lbClose:lightbox-close lb-prev lb-next lb-compare-btn lb-compare-stage lb-compare-before lb-compare-after lb-compare-line lb-compare-range lb-strip toast".split(" ")) {
  const [a, b] = tok.split(":");
  el[b ? a : a.replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = $(b || a);
 }
 const state = {
  fleetId: "", etag: "", lastSeq: 0, userPinnedFleet: false, autoSwitchedFleetId: "", tab: "overview", topologyView: el.hiveSvg ? "hive" : "graph", transportMode: "polling",
  channel: "all", search: "", follow: true, unreadAfterSeq: 0, hideKilled: false, workspaceFilter: "", highlightSeq: 0,
  expandedSeqs: new Set(), expandAllMsgs: false,
  snap: null, prevSnap: null, pollTimer: null, sseTickTimer: null, toastTimer: null, flashTimer: null, copyTimer: null, pollingInFlight: false, pendingPoll: false, destroyed: false,
  inspectTarget: null, lbShots: [], lbIdx: 0, lbCompare: false, localAnchor: "", msgBySeq: new Map(), nodeByAlias: new Map(), memberByName: new Map(),
 };
 const hiveCtrl = hiveMod?.createHiveController && el.hiveSvg ? hiveMod.createHiveController({
  doc, win, svg: el.hiveSvg, stage: el.hiveStage, viewport: el.hiveViewport, shimmerStrip: el.hiveShimmerStrip,
  zoomInBtn: $("h-zoom-in"), zoomOutBtn: $("h-zoom-out"), zoomFitBtn: $("h-zoom-fit"), zoomPct: $("h-zoom-pct"), unfocusBtn: $("h-unfocus"),
  slider: el.gSlider, playBtn: el.gPlay, liveBtn: el.gLive, paceBtn: $("g-pace"), speedSelect: $("g-speed"),
  expandAll: el.gExpandAll, hideKilled: el.gHideKilled, replayLabel: el.gReplayLabel, caption: el.gCaption,
 }, { onJumpSeq: (s) => jumpToSeq(s), onInspect: (t) => openInspector(t), onRecoverNode: (a) => runAction({ action: "recover", node_alias: a }) }) : null;
 const graphCtrl = graphMod?.createGraphController ? graphMod.createGraphController({
  doc, svg: el.fleetGraph, slider: el.gSlider, startBtn: el.gStart, backBtn: el.gBack, playBtn: el.gPlay, fwdBtn: el.gFwd,
  liveBtn: el.gLive, expandAll: el.gExpandAll, hideKilled: el.gHideKilled, replayLabel: el.gReplayLabel, caption: el.gCaption,
 }, {
  onJumpSeq: (s) => jumpToSeq(s),
  onSelectMember: (name) => {
   if (el.fSearch) el.fSearch.value = name; state.search = name;
   const m = arr(state.snap?.members).find((x) => String(x?.name) === name);
   if (m) openInspector({ kind: "lead", host: String(m.resolved_node || m.node_alias || m.host_label || ""), member: m });
  },
 }, { bindControls: false }) : null;
 const activeTopo = () => (state.topologyView === "hive" && hiveCtrl ? hiveCtrl : graphCtrl);
 const showToast = (msg) => { if (!el.toast) return; pt(el.toast, msg); hid(el.toast, false); if (state.toastTimer) clearTimeout(state.toastTimer); state.toastTimer = setTimeout(() => hid(el.toast, true), 2400); };
 const rawCtrl = rawMod?.createRawInspector && el.rawJson ? rawMod.createRawInspector({
  container: el.rawJson, meta: el.rawMeta, search: $("raw-search"), matches: $("raw-matches"),
  diffOnly: $("raw-diff-only"), diffBadge: $("raw-diff-badge"), pinBtn: $("raw-pin"), sections: $("raw-sections"),
  expandBtn: $("raw-expand"), collapseBtn: $("raw-collapse"), copyBtn: el.rawCopy, copyFullBtn: $("raw-copy-full"),
 }, { doc, copyText: (txt) => bridge?.copyText?.(txt), onToast: showToast }) : null;
 const flashLive = () => { if (!el.livePill) return; el.livePill.classList.add("flash"); if (state.flashTimer) clearTimeout(state.flashTimer); state.flashTimer = setTimeout(() => el.livePill?.classList.remove("flash"), 500); };
 const setLive = (mode, label) => { if (!el.livePill || !el.liveLabel) return; el.livePill.classList.toggle("is-stale", mode === "stale"); el.livePill.classList.toggle("is-offline", mode === "offline"); pt(el.liveLabel, mode === "live" ? (state.transportMode === "sse" ? "Live · SSE" : "Live · Poll") : label); };
 const syncThemeBtn = () => {
  if (!el.themeToggle) return;
  const cur = bridge?.getTheme ? bridge.getTheme() : (doc?.documentElement?.dataset?.theme === "light" ? "light" : "dark");
  pt(el.themeToggle, cur === "light" ? "Dark" : "Light"); pa(el.themeToggle, "aria-pressed", String(cur === "light")); pa(el.themeToggle, "data-theme-mode", cur);
 };
 function setTopologyView(view) {
  const next = (view === "hive" && hiveCtrl) ? "hive" : "graph";
  if (state.topologyView !== next) { activeTopo()?.stopPlay?.(); state.topologyView = next; }
  el.viewHiveBtn?.classList.toggle("is-on", next === "hive"); pa(el.viewHiveBtn, "aria-pressed", String(next === "hive"));
  el.viewGraphBtn?.classList.toggle("is-on", next === "graph"); pa(el.viewGraphBtn, "aria-pressed", String(next === "graph"));
  hid(el.hiveZoomControls, next !== "hive"); hid(el.hiveStage, next !== "hive");
  hid(el.hiveShimmerStrip, next !== "hive" || !(el.hiveShimmerStrip?.children?.length)); hid(el.graphStage, next !== "graph");
  if (state.snap && state.tab === "graph") activeTopo()?.update(state.snap);
 }
 function switchTab(next) {
  const valid = new Set(["overview", "board", "members", "graph", "raw"]); if (!valid.has(next)) return;
  state.tab = next;
  doc.querySelectorAll(".tab").forEach((b) => { const isOn = b.getAttribute("data-tab") === next; b.classList.toggle("active", isOn); pa(b, "aria-selected", String(isOn)); pa(b, "tabindex", isOn ? "0" : "-1"); });
  for (const id of valid) $(`tab-${id}`)?.classList.toggle("active", id === next);
  if (next === "board" && state.follow && el.feed) el.feed.scrollTop = el.feed.scrollHeight;
  if (next === "graph" && state.snap) { setTopologyView(state.topologyView); activeTopo()?.update(state.snap); }
  if (next === "raw" && state.snap) renderRaw();
 }
 const isExp = (s) => state.expandAllMsgs || state.expandedSeqs.has(s);
 function setExp(s, open) {
  const n = Number(s); if (!n) return;
  if (open) { state.expandedSeqs.add(n); while (state.expandedSeqs.size > MAX_MESSAGES) state.expandedSeqs.delete(state.expandedSeqs.values().next().value); }
  else state.expandedSeqs.delete(n);
 }
 function appendMdTokens(parent, text, mode) {
  const re = mode === "inner" ? MD_INNER_RE : MD_INLINE_RE;
  let last = 0, mt; re.lastIndex = 0;
  while ((mt = re.exec(text)) !== null) {
   if (mt.index > last) parent.appendChild(doc.createTextNode(text.slice(last, mt.index)));
   if (mode !== "inner" && mt[1] !== undefined) {
    const hd = mk(doc, "strong", "md-heading");
    appendMdTokens(hd, mt[1].replace(/\*\*((?:[^*\n]|\*(?!\*))+)\*\*/g, "$1"), "inner");
    parent.appendChild(hd);
   } else if ((mode === "inner" ? mt[1] : mt[2]) !== undefined) {
    parent.appendChild(mk(doc, "code", "md-code", mode === "inner" ? mt[1] : mt[2]));
   } else if (mode !== "inner" && mt[3] !== undefined) {
    if (mt[3].trim()) {
     const st = mk(doc, "strong", "");
     appendMdTokens(st, mt[3], "inner");
     parent.appendChild(st);
    } else parent.appendChild(doc.createTextNode(mt[0]));
   } else {
    const tok = mode === "inner" ? mt[2] : mt[4];
    if (tok.startsWith("#")) {
     const num = Number(tok.slice(1)), b = mkBtn(doc, "seq-pill", tok, (ev) => { ev?.stopPropagation?.(); jumpToSeq(num); });
     pa(b, "data-seq-ref", String(num)); parent.appendChild(b);
    } else parent.appendChild(sp("mention-chip", tok));
   }
   last = mt.index + mt[0].length;
  }
  if (last < text.length) parent.appendChild(doc.createTextNode(text.slice(last)));
 }
 function fillMsgBody(body, src) {
  while (body.firstChild) body.removeChild(body.firstChild);
  appendMdTokens(body, String(src ?? ""), "full");
 }
 function syncCard(card, seq) {
  if (!card) return;
  const o = isExp(seq); card.classList?.toggle("is-collapsed", !o); pa(card, "aria-expanded", String(o));
  if (card._chev) { pa(card._chev, "aria-expanded", String(o)); pa(card._chev, "aria-label", o ? "Collapse message" : "Expand message"); pt(card._chev, o ? "▾" : "▸"); }
  if (card._body && card._rawText != null && card._openState !== o) {
   card._openState = o;
   fillMsgBody(card._body, o ? card._rawText : card._rawText.replace(/\r?\n(?:[ \t]*\r?\n)+/g, "\n"));
  }
 }
 function syncCards() {
  if (el.fExpandMsgs) { pt(el.fExpandMsgs, state.expandAllMsgs ? "Collapse all" : "Expand all"); el.fExpandMsgs.classList.toggle("is-on", state.expandAllMsgs); pa(el.fExpandMsgs, "aria-pressed", String(state.expandAllMsgs)); }
  for (const ch of Array.from(el.feed?.children || [])) { const s = Number(ch?.getAttribute?.("data-seq") || 0); if (s) syncCard(ch, s); }
 }
 function togCard(seq) {
  const n = Number(seq); if (!n) return;
  if (isExp(n)) {
   if (state.expandAllMsgs) { state.expandAllMsgs = false; for (const m of arr(state.snap?.messages)) if (m?.seq != null && Number(m.seq) !== n) setExp(Number(m.seq), true); }
   setExp(n, false);
  } else setExp(n, true);
  syncCards();
 }
 function jumpToSeq(seq) {
  const n = Number(seq) || 0; if (n) setExp(n, true);
  state.channel = "all"; state.search = ""; if (el.fSearch) el.fSearch.value = "";
  state.highlightSeq = n; switchTab("board"); renderBoard();
  el.feed?.querySelector?.(`[data-seq="${state.highlightSeq}"]`)?.scrollIntoView?.({ block: "center" });
 }
 function rebuildIndexes(snap) {
  state.msgBySeq.clear(); for (const m of arr(snap?.messages).slice(-MAX_MESSAGES)) if (m?.seq != null) state.msgBySeq.set(Number(m.seq), m);
  state.nodeByAlias.clear(); state.localAnchor = "";
  for (const n of arr(snap?.nodes).slice(0, MAX_NODES)) {
   if (!n?.alias) continue; const al = String(n.alias); state.nodeByAlias.set(al, n);
   if (n.is_local === true || lo(n.role) === "anchor") state.localAnchor = state.localAnchor || al;
  }
  state.memberByName.clear();
  for (const m of arr(snap?.members)) {
   if (m?.name) state.memberByName.set(String(m.name), m);
   if (!state.localAnchor && m?.resolved_node) state.localAnchor = String(m.resolved_node);
  }
 }
 function renderHeader() {
  const snap = state.snap, fleets = sortFleets(snap?.fleets), active = snap?.fleet || null;
  rec(el.fleetSelect, fleets.length ? fleets : (active ? [active] : []), (f) => String(f.fleet_id || ""), (f) => {
   const o = mk(doc, "option", "", `${f.title || f.fleet_id} (${f.status || "active"})`); o.value = String(f.fleet_id || ""); return o;
  }, (o, f) => { pt(o, `${f.title || f.fleet_id} (${f.status || "active"})`); o.value = String(f.fleet_id || ""); o.selected = Boolean(active && o.value === String(active.fleet_id || "")); });
  if (active && el.fleetSelect) el.fleetSelect.value = String(active.fleet_id || "");
  if (active) { const t = `Fleet · ${active.title || active.fleet_id}`; if (doc && doc.title !== t) doc.title = t; bridge?.setTabTitle?.(t); }
  const q = snap?.quota || null;
  if (el.quotaPill) {
   const qi = fmtQuotaSummary(q);
   pc(el.quotaPill, `pill ${qi.cls}`);
   pt(el.quotaPill, qi.text);
   pa(el.quotaPill, "title", qi.title || null);
  }
  const nodes = arr(snap?.nodes), hosts = new Set(arr(snap?.members).map((m) => String(m?.node_alias || m?.host_label || "")).filter(Boolean));
  const tot = nodes.length || hosts.size, online = nodes.length ? nodes.filter((n) => n && n.reachable !== false).length : hosts.size;
  if (el.nodesPill) { pc(el.nodesPill, `pill ${tot && online === tot ? "pill-ok" : tot ? "pill-warn" : "pill-muted"}`); pt(el.nodesPill, `${online}/${tot} nodes`); }
  pt(el.tabCountBoard, String(arr(snap?.messages).length)); pt(el.tabCountMembers, String(arr(snap?.members).length));
 }
 function renderOverview() {
  const snap = state.snap, alerts = deriveAlerts(snap);
  if (el.tabBadgeOv) { pt(el.tabBadgeOv, String(alerts.length)); hid(el.tabBadgeOv, !alerts.length); }
  if (el.ovAlerts) {
   hid(el.ovAlerts, !alerts.length);
   rec(el.ovAlerts, alerts, (a) => a._key, (a) => {
    const badge = sp("pill pill-danger alert-pill hidden", ""), strong = mk(doc, "strong", ""), span = sp("", "");
    const seqB = mkBtn(doc, "seq-pill hidden", "", () => { if (row._a?.seq) jumpToSeq(row._a.seq); });
    const recB = mkBtn(doc, "btn btn-sm btn-danger hidden", "Recover", () => { if (row._a?.node_alias) runAction({ action: "recover", node_alias: row._a.node_alias }, recB); });
    const row = dv("alert-row", dv("alert-copy", badge, strong, span), dv("btn-grp", seqB, recB)); row.setAttribute("role", "listitem");
    row._r = { badge, strong, span, seqB, recB }; row._a = a; return row;
   }, (row, a) => {
    row._a = a; const sev = (a.severity === "danger" || a.severity === "error") ? "danger" : (a.severity === "warn" || a.severity === "warning") ? "warn" : "info";
    const isBlk = a.kind === "blocker_post" || a.kind === "blocker";
    pc(row, `alert-row alert-${sev}`); hid(row._r.badge, !isBlk); pt(row._r.badge, isBlk ? "[blocker]" : "");
    pt(row._r.strong, `${a.title || (a.member ? `${a.kind || "Alert"} (${a.member})` : (a.kind || "Alert"))}: `);
    pt(row._r.span, String(a.message || "")); hid(row._r.seqB, !a.seq); if (a.seq) pt(row._r.seqB, `#${a.seq}`);
    hid(row._r.recB, a.kind !== "unreachable" || !a.node_alias);
   });
  }
  const plan = snap?.plan || {}, goal = plan.goal && typeof plan.goal === "object" ? plan.goal : {};
  const membersArr = arr(snap?.members), byName = new Map(membersArr.map((m) => [String(m.name), m]));
  const tracker = buildDoneTracker(snap?.messages, membersArr);
  const fleetDone = lo(snap?.fleet?.status) === "done", fleetActive = lo(snap?.fleet?.status || "active") === "active";
  const taskDone = (name, mem) => isTaskDone(name, mem, tracker, fleetDone);
 const { threads, autoDerived: autoDerivedThreads } = deriveOverviewThreads(plan, membersArr, state.nodeByAlias, state.localAnchor);
  const tKeyOf = (n) => (n && typeof n === "object" ? String(n.id || n.name || n.member || "") : String(n));
  let totT = 0, doneT = 0;
  for (const th of threads) { const ts = arr(th.tasks); totT += ts.length; doneT += ts.filter((n) => { const k = tKeyOf(n); return taskDone(k, byName.get(k)); }).length; }
  const doneM = membersArr.filter((m) => taskDone(m.name, m)).length;
  const pct = totT > 0 ? doneT / totT : (membersArr.length ? doneM / membersArr.length : 0);
  let activeMembers = 0, activeSubs = 0;
  for (const m of membersArr) {
   if (normState(m) === "working") activeMembers += 1;
   const sub = resolveSubSwarm ? resolveSubSwarm(m, snap?.sub_swarms) : (m.sub_swarm || null);
   if (sub) activeSubs += Number(sub.active_count || 0);
  }
  const totalWorking = activeMembers + activeSubs, showWork = fleetActive && totalWorking > 0;
  if (el.ovGoal) {
   if (!el.ovGoal._r) {
    const h2 = mk(doc, "h2", "goal-title", ""), p = mk(doc, "p", "goal-line", ""), pill = sp("pill pill-muted", "");
    const workDot = sp("dot dot-working goal-working-dot"), workLbl = sp("", ""), workPill = add(sp("pill pill-ok goal-working-pill hidden"), workDot, workLbl);
    const rFg = svgEl(doc, "circle", { class: "goal-ring-fg", cx: "18", cy: "18", r: "14", pathLength: "1", "stroke-dasharray": "0 1" });
    const rSvg = add(svgEl(doc, "svg", { class: "goal-ring", viewBox: "0 0 36 36", "aria-hidden": "true" }), svgEl(doc, "circle", { class: "goal-ring-bg", cx: "18", cy: "18", r: "14" }), rFg);
    add(el.ovGoal, dv("goal-row", rSvg, dv("goal-copy", h2, p), dv("goal-pills", workPill, pill))); el.ovGoal._r = { h2, p, pill, workPill, workLbl, rFg };
   }
   const authoredGoal = goal.line || goal.summary || goal.description || (typeof plan.goal === "string" ? plan.goal.trim() : "");
   const nodeCount = new Set(membersArr.map((m) => resolveHost(m, state.nodeByAlias, state.localAnchor)).filter(Boolean)).size || 1;
   const autoGoal = membersArr.length ? `${membersArr.length} member${membersArr.length === 1 ? "" : "s"} across ${nodeCount} node${nodeCount === 1 ? "" : "s"} · ${activeMembers} working · ${doneM} done` : "";
   const gLine = authoredGoal || autoGoal || "No plan.json goal recorded yet. Run fleet_plan to publish threads.";
   pt(el.ovGoal._r.h2, goal.title || snap?.fleet?.title || "Fleet Goal"); pt(el.ovGoal._r.p, gLine);
   hid(el.ovGoal._r.workPill, !showWork); pa(el.ovGoal._r.workPill, "data-working-count", String(showWork ? totalWorking : 0));
   pt(el.ovGoal._r.workLbl, activeMembers > 0 ? (activeSubs > 0 ? `${activeMembers} working · ${activeSubs} sub` : `${activeMembers} working`) : `${activeSubs} sub working`);
   const hasProg = totT > 0 ? doneT > 0 : doneM > 0;
   pc(el.ovGoal._r.pill, `pill ${(fleetDone || hasProg) ? "pill-ok" : "pill-muted"}`);
   pt(el.ovGoal._r.pill, totT ? `${doneT}/${totT}` : (doneM > 0 ? `${doneM}/${membersArr.length}` : `${activeMembers} active`));
   pc(el.ovGoal._r.rFg, `goal-ring-fg${(fleetDone || pct > 0) ? " is-done" : ""}`);
   pa(el.ovGoal._r.rFg, "stroke-dasharray", `${Math.max(0.04, pct).toFixed(2)} 1`);
  }
  if (el.ovThreads) {
   if (!el.ovThreads._list) add(el.ovThreads, el.ovThreads._title = mk(doc, "h3", "section-title", "Plan Threads"), el.ovThreads._list = dv(""));
   pt(el.ovThreads._title, autoDerivedThreads ? "Active Fleet Roster" : "Plan Threads");
   rec(el.ovThreads._list, threads.length ? threads : [{ _e: true, id: "__e__" }], (th, i) => String(th.id || th.title || i), (th) => {
    if (th._e) return mk(doc, "div", "card muted", "No threads defined in plan.json.");
    const title = sp("thread-title", ""), cnt = sp("pill pill-muted", ""), fill = dv("thread-bar-fill"), gEl = dv("muted hidden"), tEl = dv("thread-tasks");
    const card = dv("thread-card", dv("thread-head", title, cnt), dv("thread-bar", fill), gEl, tEl); card._r = { title, cnt, fill, gEl, tEl }; return card;
   }, (card, th) => {
    if (th._e || !card._r) return;
    const ts = arr(th.tasks), done = ts.filter((n) => { const k = tKeyOf(n); return taskDone(k, byName.get(k)); }).length;
    pt(card._r.title, th.title || th.id || "Thread"); pc(card._r.cnt, `pill ${done > 0 ? "pill-ok" : "pill-muted"}`); pt(card._r.cnt, `${done}/${ts.length}`);
    card._r.fill.style.transform = `scaleX(${(ts.length ? done / ts.length : 0).toFixed(3)})`;
    const g = typeof th.goal === "string" ? th.goal : (th.goal?.line || th.goal?.summary || th.goal?.description || th.goal?.title || "");
    card._r.gEl.classList.toggle("hidden", !g); pt(card._r.gEl, g);
    rec(card._r.tEl, ts, (tn, i) => `${tKeyOf(tn)}:${i}`, () => {
     const dot = sp("dot"), nm = sp("task-member"), shim = mkShim(doc, "", "task-desc"), row = dv("task-row", dot, nm, shim);
     row._r = { dot, nm, shim }; return row;
    }, (row, tn) => {
     const k = tKeyOf(tn), mem = byName.get(k), st = normState(mem), isD = taskDone(k, mem);
     pc(row._r.dot, `dot dot-${isD ? "done" : st}`); pt(row._r.nm, k); upShim(row._r.shim, formatTaskDesc(tn && typeof tn === "object" ? tn : plan.tasks?.[k], mem, isD ? "done" : st), st === "working");
    });
   });
  }
  if (el.ovHarvests) {
   if (!el.ovHarvests._list) add(el.ovHarvests, mk(doc, "h3", "section-title", "Gate 2 Harvests"), el.ovHarvests._list = dv(""));
   const hs = dedupeHarvests(arr(snap?.harvests)).slice(0, MAX_HARVESTS);
   rec(el.ovHarvests._list, hs.length ? hs : [{ _e: true, worker_name: "__e__" }], (h, i) => String(h.worker_name || h.branch_name || i), (h) => {
    if (h._e) return mk(doc, "div", "card muted", "No worker branches queued for Gate 2 landing.");
    const nm = sp("thread-title", ""), pill = sp("pill", ""), br = dv("harvest-branch");
    const landB = mkBtn(doc, "btn btn-sm btn-primary", "Land / Gate 2", () => runAction({ action: "land", fleet_id: state.fleetId, worker_name: card._h.w, branch_name: card._h.br }, landB));
    landB.setAttribute("data-action", "land");
    const copyB = mkBtn(doc, "btn btn-sm", "Copy GPG Merge", async () => { await bridge.copyText(card._h.cmd); showToast("Copied GPG merge command"); });
    const card = dv("harvest-card", dv("harvest-head", nm, pill), br, dv("harvest-actions", landB, copyB)); card._r = { nm, pill, br }; return card;
   }, (card, h) => {
    if (h._e || !card._r) return;
    const v = String(h.gate2_verdict || h.status || "pending").toUpperCase(), br = String(h.branch_name || `fleet/${snap?.fleet?.fleet_id || "id"}/${h.worker_name || "worker"}`);
    card._h = { w: h.worker_name, br, cmd: String(h.merge_command || `git merge --no-ff -S ${br}`) };
    pt(card._r.nm, h.worker_name || "worker"); pc(card._r.pill, `pill ${v === "PASS" ? "pill-ok" : v === "FAIL" ? "pill-danger" : "pill-warn"}`); pt(card._r.pill, `Gate 2: ${v}`); pt(card._r.br, br);
   });
  }
  if (el.ovShots) {
   const shots = arr(snap?.screenshots).map((s) => ({ ...s, safeUrl: safeFrameUrl(s) })).filter((s) => Boolean(s.safeUrl)).slice(-MAX_SCREENSHOTS);
   state.lbShots = shots; hid(el.ovShots, !shots.length);
   if (shots.length) {
    if (!el.ovShots._grid) add(el.ovShots, el.ovShots._title = mk(doc, "h3", "section-title", ""), el.ovShots._grid = dv("shot-grid"));
    pt(el.ovShots._title, `Progress Reel (${shots.length}/${MAX_SCREENSHOTS})`);
    rec(el.ovShots._grid, shots, (s, i) => `${s.safeUrl}:${s.seq || i}`, () => {
     const btn = mkBtn(doc, "shot-item", "", () => openLightbox(btn._i)), img = doc.createElement("img"), cap = dv("shot-cap");
     img.className = "shot-thumb"; add(btn, img, cap); btn._r = { img, cap }; btn._i = 0; return btn;
    }, (btn, s, i) => { btn._i = i; if (btn._r.img.src !== s.safeUrl) btn._r.img.src = s.safeUrl; btn._r.img.alt = String(s.caption || s.agent || "Fleet screenshot"); pt(btn._r.cap, s.caption || `${s.agent || "worker"} #${s.seq || "?"}`); });
   }
  }
 }
 function renderMsgCard(m) {
  const seq = Number(m.seq || 0), open = isExp(seq), tags = parseTags(m);
  const card = mk(doc, "article", `msg-card${open ? "" : " is-collapsed"}${seq === state.highlightSeq ? " is-highlight" : ""}${tags.includes("blocker") ? " is-blocker" : ""}`);
  pa(card, "data-seq", String(seq)); pa(card, "aria-expanded", String(open));
  const chev = mkBtn(doc, "msg-chev", open ? "▾" : "▸", (ev) => { ev?.stopPropagation?.(); togCard(seq); });
  pa(chev, "aria-expanded", String(open)); pa(chev, "aria-label", open ? "Collapse message" : "Expand message"); card._chev = chev;
  const head = dv("msg-head", chev, sp("msg-seq", `#${seq}`), mkBtn(doc, "msg-agent", m.agent || "unknown", (ev) => {
   ev?.stopPropagation?.();
   const mem = arr(state.snap?.members).find((x) => String(x?.name) === String(m.agent || ""));
   if (mem) openInspector({ kind: "lead", host: String(mem.resolved_node || mem.node_alias || mem.host_label || ""), member: mem });
  }));
  if (m.node_alias) {
   const mem = state.memberByName.get(String(m.agent || ""));
   head.appendChild(sp("pill pill-muted", fmtHostLabel(m.node_alias, mem?.resolved_node, state.localAnchor)));
  }
  if (m.channel && m.channel !== "main") head.appendChild(sp("pill pill-muted", `#${m.channel}`));
  if (isDirectPeerMsg(m)) {
   const msTxt = m.relay_latency_ms != null && Number.isFinite(Number(m.relay_latency_ms)) ? `direct · ${fmtMs(m.relay_latency_ms)}ms` : "direct";
   head.appendChild(sp("pill pill-peer", msTxt));
  }
  for (const tag of tags) head.appendChild(sp(`pill ${tag === "done" ? "pill-ok" : tag === "stall" ? "pill-warn" : "pill-danger"}`, `[${tag}]`));
  head.appendChild(sp("msg-time", fmtTime(m.ts || m.created_at)));
  const body = dv("msg-body"), rawText = String(m.text || "").replace(/^(?:[ \t]*\r?\n)+/, "");
  card._body = body; card._rawText = rawText; card._openState = open;
  fillMsgBody(body, open ? rawText : rawText.replace(/\r?\n(?:[ \t]*\r?\n)+/g, "\n"));
  on(card, "click", (ev) => {
   const tgt = ev?.target;
   if (tgt && tgt !== card && (tgt.closest?.("button,a,.seq-pill,.msg-agent") || /^(BUTTON|A)$/i.test(String(tgt.tagName || "")))) return;
   if (win?.getSelection?.()?.toString?.()) return;
   togCard(seq);
  });
  return add(card, head, body);
 }
 function renderBoard() {
  const snap = state.snap, msgs = arr(snap?.messages), chans = new Set(["main"]);
  for (const c of arr(snap?.channels)) if (c?.name) chans.add(String(c.name));
  for (const m of msgs) if (m?.channel) chans.add(String(m.channel));
  const chList = [...chans];
  rec(el.channelPills, ["all", ...chList], (ch) => ch, (ch) => {
   const b = mkBtn(doc, "ch-pill", ch === "all" ? "All" : `#${ch}`, () => { state.channel = ch; renderBoard(); });
   pa(b, "role", "tab"); pa(b, "data-channel", ch); return b;
  }, (b, ch) => pc(b, `ch-pill${state.channel === ch ? " active" : ""}`));
  if (el.compCh) {
   const prev = el.compCh.value || "main";
   rec(el.compCh, chList, (ch) => ch, (ch) => { const o = mk(doc, "option", "", `#${ch}`); o.value = ch; return o; }, (o, ch) => { o.value = ch; o.selected = ch === prev; });
  }
  const q = lo(state.search.trim());
  const filtered = msgs.filter((m) => m && (state.channel === "all" || String(m.channel || "main") === state.channel)
   && (!q || lo(m.text).includes(q) || lo(m.agent).includes(q) || `#${m.seq}`.includes(q) || lo(m.channel).includes(q)));
  appendFeedDelta(el.feed, filtered, renderMsgCard, { doc, filterKey: `${state.fleetId}|${state.channel}|${q}`, follow: state.follow, highlightSeq: state.highlightSeq, unreadAfterSeq: state.follow ? 0 : state.unreadAfterSeq, maxItems: MAX_MESSAGES });
  syncCards();
 }
 function renderMembers() {
  const raw = arr(state.snap?.members), list = raw.filter((m) => m && (!state.hideKilled || normState(m) !== "killed"));
  pt(el.mSummary, `${raw.filter((m) => normState(m) === "working").length} working · ${raw.length} total members`);
  if (!el.membersList) return;
  const groups = new Map();
  for (const m of list) { const h = resolveHost(m, state.nodeByAlias, state.localAnchor); if (!groups.has(h)) groups.set(h, []); groups.get(h).push(m); }
  const gArr = groups.size ? [...groups.entries()].map(([host, members]) => ({ host, members })) : [{ _e: true, host: "__e__" }];
  rec(el.membersList, gArr, (g) => g.host, (g) => {
   if (g._e) return mk(doc, "div", "card muted", "No fleet members registered yet.");
   const dot = sp("dot"), nameS = sp("", g.host), hwTxt = sp("host-hw", ""), hwMeta = sp("host-hw-meta", ""), bars = sp("hw-bars-inline"), bRefs = [];
   for (const lbl of ["CPU", "RAM", "GPU"]) { const f = sp("hw-mini-fill hw-muted"); add(bars, add(sp("hw-mini"), sp("", lbl), add(sp("hw-mini-track"), f))); bRefs.push(f); }
   const recB = mkBtn(doc, "btn btn-sm btn-danger hidden", "Recover", () => runAction({ action: "recover", node_alias: wrap._host }, recB));
   recB.setAttribute("data-action", "recover");
   const grid = dv("member-grid"), wrap = dv("host-group", dv("host-header", add(sp("host-title"), dot, nameS), add(sp("host-hw-wrap"), hwTxt, hwMeta, bars, recB)), grid);
   wrap.setAttribute("role", "listitem"); wrap._r = { dot, nameS, hwTxt, hwMeta, bRefs, recB, grid }; wrap._host = g.host; return wrap;
  }, (wrap, g) => {
   if (g._e || !wrap._r) return;
   wrap._host = g.host;
   const resNode = g.members.find((m) => m.resolved_node)?.resolved_node || "", dispHost = fmtHostLabel(g.host, resNode, state.localAnchor);
   const node = state.nodeByAlias.get(g.host) || state.nodeByAlias.get(resNode) || g.members.find((m) => m.hw)?.hw || null;
   pc(wrap._r.dot, `dot ${node?.reachable === false ? "dot-killed" : "dot-working"}`); pt(wrap._r.nameS, dispHost);
   const rawGpu = String(node?.gpu || "").trim(), shortGpu = fmtGpuShort(rawGpu);
   const ram = node?.ram_used_mb != null && node?.ram_total_mb ? `${(node.ram_used_mb / 1024).toFixed(1)}/${(node.ram_total_mb / 1024).toFixed(0)}G` : "";
   const metaStr = [ram, node?.cpu_load ? `load ${node.cpu_load}` : ""].filter(Boolean).join(" · ");
   const gpuDisp = shortGpu || (!metaStr ? "telemetry pending" : "");
   pt(wrap._r.hwTxt, gpuDisp); hid(wrap._r.hwTxt, !gpuDisp); pa(wrap._r.hwTxt, "title", rawGpu || null);
   pt(wrap._r.hwMeta, metaStr ? (shortGpu ? `· ${metaStr}` : metaStr) : ""); hid(wrap._r.hwMeta, !metaStr);
   if (computeTelemetryBars) computeTelemetryBars(node).forEach((b, i) => { pc(wrap._r.bRefs[i], `hw-mini-fill hw-${b.level}`); wrap._r.bRefs[i].style.transform = `scaleX(${b.pct != null ? Math.max(0.05, b.pct / 100).toFixed(2) : "0"})`; });
   hid(wrap._r.recB, node?.reachable !== false);
   rec(wrap._r.grid, g.members, (m) => String(m.name), (m) => {
    const dot = sp("dot"), owner = sp("member-owner", ""), stP = sp("pill pill-muted", ""), subP = sp("pill pill-info hidden", "");
    const trP = sp("pill pill-muted", ""), wsP = sp("pill pill-muted hidden", ""), stpP = sp("pill pill-muted", ""), tokP = sp("pill pill-muted", "");
    const shim = mkShim(doc, ""), actBox = dv("member-activity hidden", shim);
    const inspB = mkBtn(doc, "btn btn-sm", "Inspect", () => openInspector({ kind: "lead", host: card._h, node: card._n, member: card._m }));
    const openB = mkBtn(doc, "btn btn-sm btn-primary hidden", "Open Thread", () => { if (card._m?.conversation_id) bridge.toggleConversation(String(card._m.conversation_id)); });
    const sshB = mkBtn(doc, "btn btn-sm hidden", "Copy SSH Attach", async () => {
     const c = card._m, h = card._h;
     await bridge.copyText(c?.workspace_path ? `ssh -t ${h} ${shSq(`cd ${shSq(c.workspace_path)} && exec "$SHELL" -l`)}` : `ssh -t ${h}`);
     showToast(`Copied SSH command for ${h}`);
    });
    const killB = mkBtn(doc, "btn btn-sm btn-danger hidden", "Kill", () => runAction({ action: "kill", fleet_id: state.fleetId, member_name: card._m.name }, killB));
    killB.setAttribute("data-action", "kill");
    const card = dv("member-card", dv("member-top", dot, owner, stP, subP), dv("member-meta", trP, wsP, stpP, tokP), actBox, dv("member-actions", inspB, openB, sshB, killB));
    card._r = { dot, owner, stP, subP, trP, wsP, stpP, tokP, actBox, shim, openB, sshB, killB }; card._m = m; return card;
   }, (card, m) => {
    card._m = m; card._h = g.host; card._n = node;
    const st = normState(m), r = card._r, sub = resolveSubSwarm ? resolveSubSwarm(m, state.snap?.sub_swarms) : (m.sub_swarm || null);
    pc(card, `member-card${st === "killed" ? " is-killed" : ""}`); pc(r.dot, `dot dot-${st}`);
  const rawOwn = String(m.owner?.label || ""), mHost = fmtHostLabel(m.host_label || m.node_alias || g.host, m.resolved_node, state.localAnchor), cleanAct = sanitizeActivityLabel(m.activity);
  pt(r.owner, (rawOwn && !/@(?:anchor|local)$/i.test(rawOwn)) ? rawOwn : `${m.name}@${mHost}`); pt(r.stP, st);
  hid(r.subP, !sub?.total_count); if (sub?.total_count) pt(r.subP, `sub ${sub.active_count}/${sub.total_count}`);
  pt(r.trP, m.transport || m.mode || "local"); hid(r.wsP, !m.workspace_mode); if (m.workspace_mode) pt(r.wsP, `ws:${m.workspace_mode}`);
  const tokInfo = fmtMemberTok(m, false);
  pt(r.stpP, `${Number(m.steps || 0)} steps`); pt(r.tokP, tokInfo.text); pa(r.tokP, "title", tokInfo.title || null); pa(r.tokP, "data-tok-live", tokInfo.live ? "1" : null);
  hid(r.actBox, !cleanAct); if (cleanAct) upShim(r.shim, cleanAct, st === "working");
  const isLoc = m.local === 1 || m.local === true;
  hid(r.openB, !(isLoc && m.conversation_id)); hid(r.sshB, isLoc); hid(r.killB, !(st !== "killed" && String(m.role || "") !== "coordinator"));
   });
  });
 }
 function openInspector(target) {
  if (!target || !el.inspDrawer) return;
  const m = target.member || null, w = target.worker || null;
  state.inspectTarget = { kind: target.kind || "lead", host: String(target.host || m?.resolved_node || m?.node_alias || m?.host_label || ""), memberName: String(m?.name || target.memberName || ""), subWorkerName: String(w?.name || target.subWorkerName || "") };
  hid(el.inspDrawer, false); hid(el.inspSteerStatus, true); el.inspDrawer.scrollTop = 0; renderInspector();
 }
 const closeInspector = () => { state.inspectTarget = null; hid(el.inspDrawer, true); };
 function resolveInspectorCtx() {
  const t = state.inspectTarget, snap = state.snap; if (!t || !snap) return null;
  const member = t.memberName ? arr(snap.members).find((m) => String(m?.name) === t.memberName) || null : null;
  const host = t.host || String(member?.resolved_node || member?.node_alias || member?.host_label || "");
  const node = state.nodeByAlias.get(host) || member?.hw || null;
  const sub = member && resolveSubSwarm ? resolveSubSwarm(member, snap.sub_swarms) : (member?.sub_swarm || null);
  const worker = (t.kind === "subworker" && sub && t.subWorkerName) ? (sub.workers.find((w) => w.name === t.subWorkerName) || null) : null;
  return { target: t, host, node, member, sub, worker };
 }
 function renderInspector() {
  if (!state.inspectTarget || !el.inspDrawer || el.inspDrawer.classList.contains("hidden")) return;
  const ctx = resolveInspectorCtx(); if (!ctx) return;
  const { host, node, member, sub, worker } = ctx, stCls = (s) => (s === "working" ? "pill-ok" : s === "stalled" ? "pill-warn" : "pill-muted");
  pt(el.inspTitle, worker ? `${worker.name} (${member?.name || "local swarm"})` : member ? `${member.name}@${host || "fleet"}` : `Device · ${host}`);
  const badges = worker ? [{ k: "k", c: "pill pill-info", t: `swarm worker · ${worker.role}` }, { k: "s", c: `pill ${stCls(worker.state)}`, t: worker.state }, ...(worker.model ? [{ k: "m", c: "pill pill-muted", t: worker.model }] : [])]
   : member ? [{ k: "r", c: "pill pill-primary", t: String(member.ring || "ring3") }, { k: "s", c: `pill ${stCls(normState(member))}`, t: normState(member) }, { k: "tr", c: "pill pill-muted", t: String(member.transport || member.mode || "local") }]
    : [{ k: "r", c: "pill pill-primary", t: String(node?.ring || "ring3") }, { k: "ok", c: `pill ${node?.reachable === false ? "pill-danger" : "pill-ok"}`, t: node?.reachable === false ? "unreachable" : "online" }];
  rec(el.inspBadges, badges, (b) => b.k, (b) => sp(b.c, b.t), (n, b) => { pc(n, b.c); pt(n, b.t); });
  const meta = worker ? [`Host: ${host || "local"}`, `${worker.steps} steps`, worker.waiting_on ? `Waiting on: @${worker.waiting_on}` : "", worker.conversation_id ? `CID: ${worker.conversation_id.slice(0, 12)}` : ""]
   : member ? [`Role: ${member.role || "worker"}`, `${Number(member.steps || 0)} steps`, fmtMemberTok(member, false).text, sub ? `Local Swarm: ${sub.active_count}/${sub.total_count}` : ""]
    : [node?.gpu ? fmtGpuShort(node.gpu) : "", node?.cpu_load ? `load ${node.cpu_load}` : "", node?.ram_total_mb ? `${(Number(node.ram_used_mb || 0) / 1024).toFixed(1)}/${(Number(node.ram_total_mb) / 1024).toFixed(0)}G RAM` : ""];
  pt(el.inspMeta, meta.filter(Boolean).join(" · ") || "No telemetry yet");
  if (el.inspShimmer) {
   if (!el.inspShimmer._shim) el.inspShimmer.appendChild(el.inspShimmer._shim = mkShim(doc, ""));
   upShim(el.inspShimmer._shim, worker ? (worker.activity || worker.state) : member ? (member.activity || normState(member)) : (node?.error || (node?.reachable === false ? "Node unreachable" : "Host online")), worker ? worker.state === "working" : member ? normState(member) === "working" : false);
  }
  const acts = [], effCid = String(worker?.conversation_id || member?.conversation_id || ""), isLoc = Boolean(member ? (member.local === 1 || member.local === true) : (node?.is_local === true || node?.role === "anchor"));
  if (isLoc && effCid) acts.push({ k: "focus", l: "Focus Thread", c: "btn btn-sm btn-primary", fn: () => bridge.toggleConversation(effCid) });
  if (!isLoc && host) acts.push({ k: "ssh", l: "Copy SSH Attach", c: "btn btn-sm", fn: async () => { await bridge.copyText(member?.workspace_path ? `ssh -t ${host} ${shSq(`cd ${shSq(member.workspace_path)} && exec "$SHELL" -l`)}` : `ssh -t ${host}`); showToast(`Copied SSH command for ${host}`); } });
  if (member?.name) acts.push({ k: "filter", l: "Filter Board", c: "btn btn-sm", fn: () => { state.search = member.name; if (el.fSearch) el.fSearch.value = member.name; switchTab("board"); renderBoard(); } });
  if (node?.reachable === false && host) acts.push({ k: "recover", l: "Recover Node", c: "btn btn-sm btn-danger", fn: () => runAction({ action: "recover", node_alias: host }) });
  rec(el.inspActions, acts, (a) => a.k, (a) => { const b = mkBtn(doc, a.c, a.l, () => b._fn?.()); b._fn = a.fn; return b; }, (b, a) => { pc(b, a.c); pt(b, a.l); b._fn = a.fn; });
  if (el.inspSubworkers) {
   const sw = sub?.workers || []; hid(el.inspSubworkers, !sw.length);
   rec(el.inspSubworkers, sw, (w) => w.name, (w) => { const b = mkBtn(doc, "btn btn-sm", w.name, () => openInspector({ kind: "subworker", host, node, member, worker: b._w })); b._w = w; return b; }, (b, w) => { b._w = w; pc(b, `btn btn-sm${worker?.name === w.name ? " is-on" : ""}`); pt(b, `${w.name} (${w.state})`); });
  }
  const recent = [], who = worker?.name || member?.name || "";
  for (const m of arr(state.snap?.messages)) if (m && (who ? (m.agent === who || String(m.text || "").includes(`@${who}`)) : m.node_alias === host)) recent.push({ key: `f:${m.seq}`, seq: m.seq, agent: m.agent, text: m.text, src: "fleet" });
  for (const sm of sub?.recent_messages || []) if (sm && (!worker || sm.agent === worker.name || String(sm.text || "").includes(`@${worker.name}`))) recent.push({ key: `s:${sm.seq}:${sm.agent}`, seq: 0, subSeq: sm.seq, agent: sm.agent, text: sm.text, src: "sub" });
  const slice = recent.slice(-8);
  rec(el.inspFeed, slice.length ? slice : [{ key: "__n__", e: true }], (it) => it.key, (it) => {
   if (it.e) return mk(doc, "div", "muted", "No recent posts for this target.");
   const seqB = mkBtn(doc, "seq-pill", "", () => { if (row._it?.seq) { closeInspector(); jumpToSeq(row._it.seq); } }), ag = mk(doc, "strong", ""), body = dv("");
   const row = dv("insp-msg", dv("insp-msg-head", seqB, ag), body); row._r = { seqB, ag, body }; row._it = it; return row;
  }, (row, it) => { if (it.e || !row._r) return; row._it = it; pt(row._r.seqB, it.src === "fleet" ? `#${it.seq}` : `sub#${it.subSeq || "?"}`); pt(row._r.ag, it.agent || "agent"); pt(row._r.body, trunc(stripMdInline(it.text || ""), 140)); });
  if (el.inspShots) {
   const nodeShots = state.lbShots.filter((s) => !who || s.agent === who).slice(-4);
   hid(el.inspShots, !nodeShots.length);
   rec(el.inspShots, nodeShots, (s, i) => `${s.safeUrl}:${i}`, () => {
    const b = mkBtn(doc, "shot-item", "", () => openLightbox(b._s)), img = doc.createElement("img");
    img.className = "shot-thumb"; b.appendChild(img); b._img = img; return b;
   }, (b, s) => { b._s = s; if (b._img.src !== s.safeUrl) b._img.src = s.safeUrl; b._img.alt = String(s.caption || s.agent || "shot"); });
  }
  pt(el.inspSteerTarget, worker ? `Steer @${worker.name} (${host || "local"})` : member ? `Steer @${member.name} (${host || "local"})` : `Steer ${host}`);
 }
 function renderRaw(doRender = true) {
  if (rawCtrl) rawCtrl.update(state.snap || {}, state.prevSnap, { etag: state.etag, render: doRender });
  else if (doRender && el.rawJson) { const t = JSON.stringify(state.snap || {}, null, 2); pt(el.rawJson, t); pt(el.rawMeta, `ETag: ${state.etag || "-"} · ${t.length} bytes`); }
 }
 const applyCompareSplit = (pct) => { const c = Math.max(0, Math.min(100, Number.isFinite(pct) ? pct : 50)); if (el.lbCompareAfter) el.lbCompareAfter.style.clipPath = `inset(0 ${100 - c}% 0 0)`; if (el.lbCompareLine) el.lbCompareLine.style.left = `${c}%`; };
 function renderLightbox() {
  if (!el.lb || el.lb.classList.contains("hidden")) return;
  const shots = state.lbShots; if (!shots.length) { closeLightbox(); return; }
  const idx = Math.max(0, Math.min(shots.length - 1, state.lbIdx)), s = shots[idx], canCmp = shots.length >= 2;
  state.lbIdx = idx; if (!canCmp) state.lbCompare = false;
  pt(el.lbCap, String(s.caption || s.agent || "worker")); hid(el.lbPrev, !canCmp); hid(el.lbNext, !canCmp);
  if (el.lbCompareBtn) { hid(el.lbCompareBtn, !canCmp); el.lbCompareBtn.classList.toggle("is-on", state.lbCompare); pa(el.lbCompareBtn, "aria-pressed", String(state.lbCompare)); }
  if (el.lbSeq) { const ok = Boolean(s.seq); hid(el.lbSeq, !ok); pt(el.lbSeq, ok ? `Jump #${s.seq}` : ""); el.lbSeq.onclick = ok ? () => { closeLightbox(); jumpToSeq(s.seq); } : null; }
  if (el.lbImg) { hid(el.lbImg, state.lbCompare); if (!state.lbCompare) { el.lbImg.src = s.safeUrl; el.lbImg.alt = String(s.caption || "Fleet screenshot"); } }
  if (el.lbCompareStage) {
   hid(el.lbCompareStage, !state.lbCompare);
   if (state.lbCompare && canCmp) { if (el.lbCompareBefore) el.lbCompareBefore.src = shots[idx > 0 ? idx - 1 : 0].safeUrl; if (el.lbCompareAfter) el.lbCompareAfter.src = shots[idx > 0 ? idx : 1].safeUrl; applyCompareSplit(Number(el.lbCompareRange?.value ?? 50)); }
  }
  if (el.lbStrip) {
   hid(el.lbStrip, !canCmp);
   if (canCmp) rec(el.lbStrip, shots, (sh, i) => `${sh.safeUrl}:${i}`, (sh, i) => {
    const b = mkBtn(doc, "lb-strip-btn", "", () => { state.lbIdx = b._i; renderLightbox(); }), img = doc.createElement("img");
    img.src = sh.safeUrl; img.alt = String(sh.caption || `Frame ${i + 1}`); b.appendChild(img); b._i = i; return b;
   }, (b, _sh, i) => { b._i = i; b.classList.toggle("is-on", i === idx); });
  }
 }
 const openLightbox = (v) => { if (!el.lb) return; state.lbIdx = typeof v === "number" ? v : Math.max(0, state.lbShots.findIndex((s) => s.safeUrl === v?.safeUrl)); hid(el.lb, false); renderLightbox(); };
 const closeLightbox = () => { state.lbCompare = false; hid(el.lb, true); };
 function renderAll() {
  const snap = state.snap, hasFleet = Boolean(snap && (snap.fleet || arr(snap.fleets).length));
  hid(el.loading, true); hid(el.empty, hasFleet); hid(el.board, !hasFleet); if (!hasFleet) return;
  rebuildIndexes(snap); renderHeader(); renderOverview(); renderBoard(); renderMembers();
  if (state.tab === "graph") activeTopo()?.update(snap); renderRaw(state.tab === "raw"); if (state.inspectTarget) renderInspector();
 }
 function maybeAutoFollowActive(fleetObj, fleetsArr) {
  if (state.userPinnedFleet || !fleetObj || lo(fleetObj.status) === "active") return false;
  const target = sortFleets(fleetsArr).find((f) => f && lo(f.status) === "active" && String(f.fleet_id || "") !== String(fleetObj.fleet_id || "")), targetId = String(target?.fleet_id || "");
  if (!targetId || state.autoSwitchedFleetId === targetId) return false;
  state.autoSwitchedFleetId = targetId; state.fleetId = targetId; state.etag = ""; state.lastSeq = 0; state.expandedSeqs.clear();
  showToast(`Switched to active fleet: ${target.title || targetId}`);
  if (!state.destroyed) { if (state.pollingInFlight) state.pendingPoll = true; else pollOnce(); }
  return true;
 }
 function applySnapshot(data) {
  if (!data || typeof data !== "object") return;
  if (data.unchanged === true) { if (Array.isArray(data.fleets) && state.snap) { state.snap.fleets = data.fleets; renderHeader(); } setLive("live", "Live"); maybeAutoFollowActive(data.fleet || state.snap?.fleet, data.fleets || state.snap?.fleets); return; }
  const prevSeq = state.lastSeq, oldSnap = state.snap, nextSnap = (data.delta === true && oldSnap) ? { ...oldSnap, ...data, delta: false, unchanged: false, messages: mergeMessages(oldSnap.messages, data.messages) } : { ...data, messages: mergeMessages([], data.messages) };
  state.prevSnap = (oldSnap && String(oldSnap?.fleet?.fleet_id || "") === String(nextSnap?.fleet?.fleet_id || "")) ? oldSnap : null; state.snap = nextSnap;
  if (state.snap.etag) state.etag = String(state.snap.etag); if (state.snap.fleet?.fleet_id) state.fleetId = String(state.snap.fleet.fleet_id);
  const msgs = state.snap.messages || []; state.lastSeq = msgs.length ? Number(msgs[msgs.length - 1].seq || 0) : 0;
  if (state.lastSeq > prevSeq && prevSeq > 0) flashLive();
  setLive("live", "Live"); renderAll(); maybeAutoFollowActive(state.snap.fleet, state.snap.fleets);
 }
 async function runAction(payload, btn) {
  if (btn) btn.disabled = true;
  try { const res = await bridge.postJson("/api/action", payload); showToast(`${payload.action} succeeded`); state.etag = ""; await pollOnce(); return res; }
  catch (err) { showToast(`Action failed: ${err?.message || "error"}`); throw err; } finally { if (btn) btn.disabled = false; }
 }
 const nextPollDelayMs = () => (doc?.hidden ? POLL_HIDDEN_MS : (arr(state.snap?.members).some((m) => normState(m) === "working") ? POLL_ACTIVE_MS : POLL_IDLE_MS));
 function schedulePoll() {
  if (!autoPoll || state.destroyed) return;
  if (state.pollTimer) clearTimeout(state.pollTimer);
  const base = nextPollDelayMs();
  state.pollTimer = setTimeout(async () => { await pollOnce(); schedulePoll(); }, state.transportMode === "sse" ? Math.max(base, doc?.hidden ? POLL_HIDDEN_MS : 15000) : base);
 }
 async function pollOnce() {
  if (state.pollingInFlight) { state.pendingPoll = true; return; }
  state.pollingInFlight = true;
  const qs = new URLSearchParams();
  if (state.fleetId) qs.set("fleet_id", state.fleetId); if (state.etag) qs.set("etag", state.etag); if (state.lastSeq > 0) qs.set("since", String(state.lastSeq));
  qs.set("tail", String(MAX_MESSAGES)); if (state.workspaceFilter) qs.set("workspace", state.workspaceFilter);
  try { applySnapshot(await bridge.getJson(`/api/fleet?${qs.toString()}`)); }
  catch { if (!state.snap) { applySnapshot({ fleet: null, fleets: [], members: [], messages: [] }); setLive("offline", "Offline"); } else setLive("stale", "Reconnecting"); }
  finally { state.pollingInFlight = false; if (state.pendingPoll && !state.destroyed) { state.pendingPoll = false; pollOnce(); } }
 }
 doc.querySelectorAll(".tab").forEach((b) => on(b, "click", () => switchTab(b.getAttribute("data-tab"))));
 on(el.viewHiveBtn, "click", () => setTopologyView("hive")); on(el.viewGraphBtn, "click", () => setTopologyView("graph"));
 on(el.gSlider, "input", () => activeTopo()?.setReplay?.(Number(el.gSlider.value || 0)));
 on(el.gStart, "click", () => activeTopo()?.stepStart?.()); on(el.gBack, "click", () => activeTopo()?.stepBack?.()); on(el.gPlay, "click", () => activeTopo()?.togglePlay?.()); on(el.gFwd, "click", () => activeTopo()?.stepFwd?.()); on(el.gLive, "click", () => activeTopo()?.goLive?.());
 on(el.gExpandAll, "change", () => { if (state.snap) activeTopo()?.update(state.snap); }); on(el.gHideKilled, "change", () => { if (state.snap) activeTopo()?.update(state.snap); });
 on(el.fleetSelect, "change", () => {
  const pickedId = String(el.fleetSelect.value || ""), picked = arr(state.snap?.fleets).find((f) => String(f?.fleet_id || "") === pickedId);
  state.userPinnedFleet = Boolean(picked && lo(picked.status) !== "active"); state.autoSwitchedFleetId = ""; state.fleetId = pickedId; state.etag = ""; state.lastSeq = 0; state.expandedSeqs.clear(); pollOnce();
 });
 on(el.fSearch, "input", () => { state.search = el.fSearch.value; renderBoard(); });
 on(el.fExpandMsgs, "click", () => { state.expandAllMsgs = !state.expandAllMsgs; state.expandedSeqs.clear(); if (state.expandAllMsgs) for (const m of arr(state.snap?.messages)) if (m?.seq != null) setExp(Number(m.seq), true); syncCards(); });
 on(el.fFollow, "change", () => { state.follow = Boolean(el.fFollow.checked); state.unreadAfterSeq = state.follow ? 0 : state.lastSeq; if (state.follow && el.feed) el.feed.scrollTop = el.feed.scrollHeight; hid(el.jumpLatest, state.follow); });
 on(el.feed, "scroll", () => {
  if (!el.feed || el.feed.scrollHeight == null || el.feed.clientHeight == null) return;
  const atB = el.feed.scrollHeight - el.feed.scrollTop - el.feed.clientHeight < 28;
  if (!atB && state.follow) state.unreadAfterSeq = state.lastSeq; if (atB) state.unreadAfterSeq = 0;
  state.follow = atB; if (el.fFollow) el.fFollow.checked = atB; hid(el.jumpLatest, atB);
 });
 on(el.jumpLatest, "click", () => { state.follow = true; state.unreadAfterSeq = 0; if (el.fFollow) el.fFollow.checked = true; if (el.feed) el.feed.scrollTop = el.feed.scrollHeight; hid(el.jumpLatest, true); });
 on(el.mHideKilled, "change", () => { state.hideKilled = Boolean(el.mHideKilled.checked); renderMembers(); });
 on(el.composer, "submit", async (ev) => {
  ev.preventDefault(); const text = String(el.compIn?.value || "").trim(); if (!text) return; if (el.compSend) el.compSend.disabled = true;
  try { await bridge.postJson("/api/board/post", { fleet_id: state.fleetId, channel: el.compCh?.value || "main", text }); if (el.compIn) el.compIn.value = ""; if (el.compSt) { pt(el.compSt, "Posted to board"); el.compSt.classList.remove("hidden", "is-error"); } state.etag = ""; await pollOnce(); }
  catch (err) { if (el.compSt) { pt(el.compSt, `Post failed: ${err?.message || "error"}`); el.compSt.classList.remove("hidden"); el.compSt.classList.add("is-error"); } } finally { if (el.compSend) el.compSend.disabled = false; }
 });
 on(el.inspClose, "click", closeInspector);
 on(el.inspSteerForm, "submit", async (ev) => {
  ev.preventDefault(); const ctx = resolveInspectorCtx(), message = String(el.inspSteerInput?.value || "").trim(); if (!ctx || !message) return;
  const payload = { action: "steer", fleet_id: state.fleetId, node_alias: ctx.host || "", target_cid: String(ctx.worker?.conversation_id || ctx.member?.conversation_id || ""), member_name: String(ctx.worker?.name || ctx.member?.name || ""), message, dry_run: Boolean(el.inspSteerDryRun?.checked) };
  if (el.inspSteerSend) el.inspSteerSend.disabled = true;
  try { await bridge.postJson("/api/action", payload); if (el.inspSteerInput) el.inspSteerInput.value = ""; if (el.inspSteerStatus) { pt(el.inspSteerStatus, payload.dry_run ? "Dry-run steer validated" : "Steer delivered"); el.inspSteerStatus.classList.remove("hidden", "is-error"); } showToast(payload.dry_run ? "Dry-run steer OK" : "Steer sent"); state.etag = ""; await pollOnce(); }
  catch (err) { if (el.inspSteerStatus) { pt(el.inspSteerStatus, `Steer failed: ${err?.message || "error"}`); el.inspSteerStatus.classList.remove("hidden"); el.inspSteerStatus.classList.add("is-error"); } } finally { if (el.inspSteerSend) el.inspSteerSend.disabled = false; }
 });
 if (!rawCtrl) on(el.rawCopy, "click", async () => { await bridge.copyText(JSON.stringify(state.snap || {}, null, 2)); pt(el.rawCopy, "Copied!"); showToast("Copied snapshot JSON"); });
 on(el.themeToggle, "click", () => {
  const cur = bridge?.getTheme ? bridge.getTheme() : (doc?.documentElement?.dataset?.theme === "light" ? "light" : "dark"), next = cur === "light" ? "dark" : "light";
  if (bridge?.setTheme) bridge.setTheme(next, true); else if (doc?.documentElement?.dataset) doc.documentElement.dataset.theme = next;
  syncThemeBtn();
 });
 syncThemeBtn();
 on(el.lbClose, "click", closeLightbox); on(el.lb, "click", (ev) => { if (ev.target === el.lb) closeLightbox(); });
 on(el.lbPrev, "click", () => { if (state.lbShots.length > 1) { state.lbIdx = (state.lbIdx - 1 + state.lbShots.length) % state.lbShots.length; renderLightbox(); } });
 on(el.lbNext, "click", () => { if (state.lbShots.length > 1) { state.lbIdx = (state.lbIdx + 1) % state.lbShots.length; renderLightbox(); } });
 on(el.lbCompareBtn, "click", () => { if (state.lbShots.length >= 2) { state.lbCompare = !state.lbCompare; renderLightbox(); } });
 on(el.lbCompareRange, "input", () => applyCompareSplit(Number(el.lbCompareRange.value || 50)));
 on($("qs-copy-slash"), "click", async () => { await bridge.copyText("/fleet"); showToast("Copied /fleet"); });
 on($("qs-copy-cli"), "click", async () => { await bridge.copyText('agyis fleet start --title "Wave Fleet"'); showToast("Copied CLI command"); });
 on($("empty-retry"), "click", () => pollOnce());
 on(el.wsClear, "click", () => { state.workspaceFilter = ""; hid(el.wsStrip, true); state.etag = ""; pollOnce(); });
 const unsubTheme = bridge?.onThemeChange ? bridge.onThemeChange(syncThemeBtn) : () => {};
 const unsubWs = bridge.onWorkspaceChange((uris) => { state.workspaceFilter = uris[0] || ""; if (el.wsStrip && el.wsLabel) { const ws = fmtWorkspaceLabel(state.workspaceFilter); pt(el.wsLabel, ws.label ? `Workspace: ${ws.label}` : ""); pa(el.wsLabel, "title", ws.title || null); hid(el.wsStrip, !state.workspaceFilter); } state.etag = ""; pollOnce(); });
 const unsubFocus = bridge.onFocusFleet((p) => { if (p.fleetId && p.fleetId !== state.fleetId) { state.fleetId = String(p.fleetId); state.etag = ""; state.lastSeq = 0; state.expandedSeqs.clear(); pollOnce(); } if (p.tab) switchTab(String(p.tab)); if (p.seq) jumpToSeq(Number(p.seq)); });
 const onVis = () => { if (!doc.hidden) pollOnce().then(schedulePoll); };
 const onEsc = (ev) => { if (ev?.key !== "Escape") return; if (el.lb && !el.lb.classList.contains("hidden")) closeLightbox(); else if (state.inspectTarget) closeInspector(); };
 on(doc, "visibilitychange", onVis); on(win, "keydown", onEsc);
 let eventStream = null;
 const sseDebounceMs = Math.max(SSE_TICK_DEBOUNCE_MS, Number(options.sseDebounceMs || 0) || SSE_TICK_DEBOUNCE_MS);
 function scheduleSseTickPoll(evt) {
  flashLive(); if (evt && evt.etag && evt.etag === state.etag) return;
  if (isImmediateSseKind(evt?.kind)) { if (state.sseTickTimer) { clearTimeout(state.sseTickTimer); state.sseTickTimer = null; } pollOnce(); return; }
  if (state.sseTickTimer) clearTimeout(state.sseTickTimer);
  state.sseTickTimer = setTimeout(() => { state.sseTickTimer = null; if (!state.destroyed) pollOnce(); }, sseDebounceMs);
 }
 if ((autoPoll || options.connectEvents === true) && typeof bridge?.connectEvents === "function") {
  eventStream = bridge.connectEvents("/api/events", { onState(mode) { state.transportMode = mode === "sse" ? "sse" : "polling"; if (state.snap) setLive("live", "Live"); if (autoPoll) schedulePoll(); }, onTick: scheduleSseTickPoll });
 }
 if (autoPoll) pollOnce().then(schedulePoll);
 return {
  state, rawCtrl, applySnapshot, pollOnce, switchTab, setTopologyView, jumpToSeq, openInspector, closeInspector, nextPollDelayMs,
  destroy() {
   state.destroyed = true;
   if (state.pollTimer) clearTimeout(state.pollTimer); if (state.sseTickTimer) clearTimeout(state.sseTickTimer); if (state.toastTimer) clearTimeout(state.toastTimer); if (state.flashTimer) clearTimeout(state.flashTimer); if (state.copyTimer) clearTimeout(state.copyTimer);
   eventStream?.close?.(); hiveCtrl?.destroy?.(); graphCtrl?.destroy?.(); rawCtrl?.destroy?.(); unsubTheme(); unsubWs(); unsubFocus();
   doc?.removeEventListener?.("visibilitychange", onVis); win?.removeEventListener?.("keydown", onEsc);
  },
 };
}
return { createFleetBoardApp, deriveOverviewThreads, formatTaskDesc, fmtGpuShort, isImmediateSseKind, sanitizeActivityLabel, stripMdInline, fmtMemberTok, parseTags, buildDoneTracker, isTaskDone, dedupeHarvests, SSE_TICK_DEBOUNCE_MS };
});
