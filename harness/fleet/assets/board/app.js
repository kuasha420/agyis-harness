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
const str = String, num = Number, bool = Boolean;
const POLL_ACTIVE_MS = 1500, POLL_IDLE_MS = 5000, POLL_HIDDEN_MS = 60000, SSE_TICK_DEBOUNCE_MS = 250;
const MAX_MESSAGES = 200, MAX_SCREENSHOTS = 24, MAX_ALERTS = 32, MAX_HARVESTS = 64, MAX_NODES = 64;
const MD_INLINE_RE = /(?:^|(?<=\n))[ \t]*#{1,6}[ \t]+([^\n]+)|`([^`\n]+)`|\*\*((?:[^*\n]|\*(?!\*))+)\*\*|(@#[a-z][a-z0-9-]{0,23}|@[\w-]+|#[1-9]\d{0,7})/gi;
const MD_INNER_RE = /`([^`\n]+)`|(@#[a-z][a-z0-9-]{0,23}|@[\w-]+|#[1-9]\d{0,7})/gi;
const { arr, lo, trunc, resolveHost, fmtHostLabel, fmtWorkspaceLabel, fmtQuotaSummary, mk, add, svgEl, patchText: pt, patchAttr: pa, patchClass: pc, normState, fmtMemberTok, fmtGpuShort, stripMdInline, fmtMs, isDirectPeerMsg, parseMentions, reconcileList: rec, createShimmerText: mkShim, updateShimmerText: upShim, appendFeedDelta } = domMod;
const tog = (n, c, f) => n?.classList?.toggle(c, bool(f)), hid = (n, f) => tog(n, "hidden", f), isHid = (n) => bool(n?.classList?.contains("hidden"));
const on = (n, ev, fn) => n?.addEventListener?.(ev, fn);
const mkBtn = (doc, cls, text, fn) => { const b = mk(doc, "button", cls, text); b.type = "button"; if (fn) b.addEventListener("click", fn); return b; };
const shSq = (s) => `'${str(s).replace(/'/g, "'\\''")}'`;
const memHost = (m) => str(m?.resolved_node || m?.node_alias || m?.host_label || "");
function fmtTime(raw) {
 if (!raw) return "";
 const ms = typeof raw === "number" ? raw : Date.parse(str(raw).replace(" ", "T"));
 if (!Number.isFinite(ms)) return str(raw);
 try { return new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); } catch { return str(raw); }
}
const safeFrameUrl = (s) => { const raw = (typeof s?.url === "string" && s.url) || (typeof s?.path === "string" && s.path.startsWith("/") ? `/api/frame?path=${encodeURIComponent(s.path)}` : ""); return (raw.startsWith("/api/") || raw.startsWith("./api/")) ? raw : ""; };
const stripCodeSpans = (raw) => { const s = str(raw || ""); return s.includes("`") ? s.replace(/```[\s\S]*?```/g, "\n").replace(/``[^\n]*?``/g, " ").replace(/`[^`\n]*`/g, " ") : s; };
function parseTags(m) {
 const out = [], k = lo(m?.kind), isB = k === "brief", clean = isB ? "" : stripCodeSpans(m?.text);
 if (!isB && (k === "done" || (typeof m?.is_done === "boolean" ? m.is_done : /\[done\]/i.test(clean)))) out.push("done");
 if (!isB && (k === "stall" || (typeof m?.is_stall === "boolean" ? m.is_stall : /\[stall\]/i.test(clean)))) out.push("stall");
 if (!isB && (k === "blocker" || (typeof m?.is_blocker === "boolean" ? m.is_blocker : /\[(?:blocker|need-human)\]/i.test(clean)))) out.push("blocker");
 if (k === "error") out.push("error");
 return out;
}
const memberMatchesMention = (mL, tL) => bool(mL && tL && (mL === tL || (mL.startsWith(`${tL}-`) && /^\d+$/.test(mL.slice(tL.length + 1)))));
function extractExplicitMentions(m) {
 const parsed = parseMentions(m), out = new Set(parsed.names.map(lo).filter((n) => n && n !== "all")), clean = stripCodeSpans(m?.text);
 if (!out.size) { const re = /(?:^|[^\w.-])@([a-z0-9][a-z0-9_-]{0,63})(?![a-z0-9_-])/gi; let mt; while ((mt = re.exec(clean)) !== null) { const tok = lo(mt[1]); if (tok && tok !== "all") out.add(tok); } }
 return { names: [...out], all: typeof m?.broadcast === "boolean" ? m.broadcast : (typeof m?.all === "boolean" ? m.all : /(?:^|[^\w.-])@all(?![a-z0-9_-])/i.test(clean)) };
}
function buildDoneTracker(messages, members) {
 const latestDoneSeq = new Map(), latestAssignSeq = new Map(), roster = arr(members).map((m) => lo(m?.name)).filter(Boolean);
 for (let i = 0; i < arr(messages).length; i++) {
  const m = messages[i]; if (!m || typeof m !== "object") continue;
  const seq = num(m.seq || i + 1), sender = lo(m.agent), k = lo(m.kind), tags = parseTags(m);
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
 const doneSeq = tracker?.latestDoneSeq?.get(key) || 0, hasFreshDone = doneSeq > 0 && doneSeq > (tracker?.latestAssignSeq?.get(key) || 0);
 return st === "stopped" ? (rawSt === "done" || rawSt === "completed" || doneSeq === 0 || hasFreshDone) : (st === "killed" ? (hasFreshDone || bool(fleetDone)) : hasFreshDone);
}
function dedupeHarvests(list) {
 const byW = new Map(), order = [];
 for (let i = 0; i < list.length; i++) {
  const h = list[i]; if (!h || typeof h !== "object") continue;
  const k = lo(h.worker_name) || lo(h.branch_name) || `#${i}`, id = num(h.id || 0), ts = str(h.updated_at || h.created_at || ""), prev = byW.get(k);
  if (!prev) { byW.set(k, { h, id, ts }); order.push(k); } else if (id > prev.id || (id === prev.id && ts > prev.ts)) byW.set(k, { h, id, ts });
 }
 return order.map((k) => byW.get(k).h);
}
function mergeMessages(prev, next) {
 const bySeq = new Map();
 for (const m of prev || []) if (m?.seq != null) bySeq.set(num(m.seq), m);
 for (const m of next || []) if (m?.seq != null) bySeq.set(num(m.seq), m);
 const res = [...bySeq.values()].sort((a, b) => num(a.seq || 0) - num(b.seq || 0));
 return res.length > MAX_MESSAGES ? res.slice(res.length - MAX_MESSAGES) : res;
}
const fleetTs = (f) => { const raw = f?.updated_at || f?.created_at || f?.ts || 0; if (typeof raw === "number") return Number.isFinite(raw) ? raw : 0; const ms = Date.parse(str(raw).replace(" ", "T")); return Number.isFinite(ms) ? ms : 0; };
const sortFleets = (list) => arr(list).map((f, i) => ({ f, i })).sort((a, b) => ((lo(a.f?.status) === "active" ? 0 : 1) - (lo(b.f?.status) === "active" ? 0 : 1)) || (fleetTs(b.f) - fleetTs(a.f)) || (a.i - b.i)).map((x) => x.f);
function sanitizeActivityLabel(raw) {
 const s = str(raw ?? "").replace(/\s+/g, " ").trim(); if (!s) return "";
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
   g.members.sort((a, b) => rRank(lo(a.role)) - rRank(lo(b.role)) || str(a.name).localeCompare(str(b.name)));
   const roles = [...new Set(g.members.map((m) => str(m.role || "worker")))].join(", ");
   return {
    id: gs.length === 1 ? "auto:roster" : `auto:roster:${g.host}`, title: gs.length === 1 ? "Active Fleet Roster" : `Active Fleet Roster · ${g.lbl}`,
    goal: `${g.members.length} member${g.members.length === 1 ? "" : "s"} · ${roles}`,
    tasks: g.members.map((m) => ({ id: str(m.name), name: str(m.name), member: str(m.name), title: [str(m.role || "worker"), sanitizeActivityLabel(m.activity) || normState(m)].filter(Boolean).join(" · "), node: g.lbl, status: normState(m) })),
   };
  }),
 };
}
function formatTaskDesc(val, mem, st) {
 if (typeof val === "string" && val.trim()) return sanitizeActivityLabel(val.trim());
 if (val && typeof val === "object") {
  let stDisp = val.status ? str(val.status) : ""; if (stDisp && mem && normState({ state: stDisp }) !== st) stDisp = st;
  const rawT = val.title || val.summary || val.description || val.task || "", p = [rawT ? sanitizeActivityLabel(rawT) : "", val.node ? `@${val.node}` : "", stDisp ? `[${stDisp}]` : ""].filter(Boolean).join(" · ");
  if (p) return p;
 }
 return sanitizeActivityLabel(mem?.activity) || st;
}
function deriveAlerts(snap) {
 const out = [], seen = new Set();
 const push = (a) => {
  if (!a || out.length >= MAX_ALERTS) return;
  const k = str(a.id || (a.kind === "stall" && a.member ? `stall:${a.member}` : (a.kind === "harvest_fail" && a.member ? `harvest_fail:${lo(a.member)}` : ((a.kind === "blocker_post" || a.kind === "stall_post") && a.seq ? `${a.kind}:${a.seq}` : `${a.kind || "a"}:${a.member || ""}:${a.title || a.message || ""}`))));
  if (!seen.has(k)) { seen.add(k); out.push({ ...a, _key: k }); }
 };
 for (const a of arr(snap?.alerts)) push(a);
 const q = snap?.quota;
 if (q && (q.decision === "block" || q.decision === "soft_warn")) {
  const hasDual = q.gemini_remaining_pct != null && q.third_party_remaining_pct != null;
  const pct = hasDual
   ? `Gemini ${num(q.gemini_remaining_pct).toFixed(0)}% · 3P ${num(q.third_party_remaining_pct).toFixed(0)}%`
   : (q.remaining_pct != null ? `${num(q.remaining_pct).toFixed(1)}%` : "low");
  push({ id: `quota:${q.decision}`, severity: q.decision === "block" ? "danger" : "warn", kind: "quota", title: q.decision === "block" ? "Quota Floor Reached" : "Quota Soft Warning", message: `Ultra 20x headroom ${pct}${q.recommended_effort ? ` · effort -> ${q.recommended_effort}` : ""}` });
 }
 for (const n of arr(snap?.nodes)) if (n?.reachable === false) push({ id: `node:${n.alias}`, severity: "danger", kind: "unreachable", title: `Node Unreachable: ${n.alias}`, message: n.error || "SSH probe failed", node_alias: n.alias });
 for (const m of arr(snap?.members)) if (normState(m) === "stalled") push({ id: `stall:${m.name}`, severity: "warn", kind: "stall", title: `Member Stalled: ${m.name}`, message: m.activity || "No recent heartbeat", member: m.name });
 return out;
}
function createFleetBoardApp(options = {}) {
 const doc = options.doc || globalThis.document, win = options.win || globalThis.window;
 const bridge = options.bridge || bridgeMod?.getFleetBridge?.() || null, autoPoll = options.autoPoll !== false;
 const $ = (id) => doc.getElementById(id), sp = (c, t) => mk(doc, "span", c, t), dv = (c, ...cs) => add(mk(doc, "div", c), ...cs), B = "btn btn-sm", P = "pill pill-muted";
 const computeTelemetryBars = hiveMod?.computeTelemetryBars, resolveSubSwarm = hiveMod?.resolveSubSwarm;
 const E = {};
 for (const tok of "loading empty:empty-state board fleet-select live-pill live-label scope-pill quota-pill nodes-pill theme-toggle open-external wsStrip:workspace-strip wsLabel:workspace-label wsClear:workspace-clear tabBadgeOv:tab-badge-overview tab-count-board tab-count-members ov-alerts ov-goal ov-threads ov-harvests ov-shots f-search f-expand-msgs f-follow channel-pills feed jumpLatest:btn-jump-latest composer compCh:composer-channel compIn:composer-input compSend:composer-send compSt:composer-status m-summary m-hide-killed members-list viewHiveBtn:view-hive viewGraphBtn:view-graph hive-zoom-controls hive-stage hive-viewport hive-svg hive-shimmer-strip graph-stage fleet-graph g-slider gStart:g-step-start gBack:g-step-back g-play gFwd:g-step-fwd g-live g-expand-all g-hide-killed g-replay-label g-caption raw-meta raw-copy raw-json inspDrawer:inspector-drawer insp-title insp-badges insp-close insp-meta insp-shimmer insp-actions insp-model-form insp-model-input insp-model-effort insp-model-apply insp-model-status insp-logs-section insp-logs-meta insp-logs-refresh insp-logs-output insp-subworkers insp-feed insp-shots insp-steer-form insp-steer-target insp-steer-input inspSteerDryRun:insp-steer-dryrun insp-steer-send insp-steer-status lb:lightbox lbImg:lightbox-img lbCap:lightbox-caption lbSeq:lightbox-seq lbClose:lightbox-close lb-prev lb-next lb-compare-btn lb-compare-stage lb-compare-before lb-compare-after lb-compare-line lb-compare-range lb-strip toast".split(" ")) {
  const [a, b] = tok.split(":");
  E[b ? a : a.replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = $(b || a);
 }
 const rawBoot = (typeof win?.__ANTIGRAVITY_SIDECAR_SEARCH__ === "string" && win.__ANTIGRAVITY_SIDECAR_SEARCH__) || win?.location?.search || "";
 const bootQs = new URLSearchParams(rawBoot && !rawBoot.startsWith("?") ? `?${rawBoot}` : rawBoot);
 const bt = str(bootQs.get("tab") || "").trim().toLowerCase(), bootTab = bt === "hive" ? "graph" : (/^(overview|board|members|graph|raw)$/.test(bt) ? bt : "overview"), bootFleet = str(bootQs.get("fleet_id") || "").trim();
 const S = {
  conversationId: str(bridge?.getConversationId?.() || "").trim(), fleetId: bootFleet, etag: "", lastSeq: 0, userPinnedFleet: Boolean(bootFleet), autoSwitchedFleetId: "", tab: bootTab, topologyView: E.hiveSvg ? "hive" : "graph", transportMode: "polling",
  channel: "all", search: "", follow: true, unreadAfterSeq: 0, hideKilled: false, workspaceFilter: str(bootQs.get("workspace") || bridge?.getWorkspaceUris?.()?.[0] || "").trim(), highlightSeq: 0, expandedSeqs: new Set(), expandAllMsgs: false,
  snap: null, prevSnap: null, pollTimer: null, sseTickTimer: null, toastTimer: null, flashTimer: null, copyTimer: null, pollingInFlight: false, pendingPoll: false, destroyed: false,
  inspectTarget: null, logsOpenFor: "", logsReqSeq: 0, modelSeedFor: "", lbShots: [], lbIdx: 0, lbCompare: false, localAnchor: "", msgBySeq: new Map(), nodeByAlias: new Map(), memberByName: new Map(),
 };
 const resetFleet = (id) => { S.fleetId = id; S.etag = ""; S.lastSeq = 0; S.expandedSeqs.clear(); };
 const matchesCid = (f) => !S.conversationId || S.snap?.scope_fallback === "workspace" || !f?.coordinator_cid || str(f.coordinator_cid).trim() === S.conversationId;
 const switchConv = (cid) => { S.conversationId = cid; S.userPinnedFleet = false; S.autoSwitchedFleetId = ""; resetFleet(""); closeInspector(); syncWsStrip(); };
 const syncWsStrip = () => {
  if (!E.wsStrip) return;
  if (E.wsLabel) { const ws = fmtWorkspaceLabel(S.workspaceFilter); pt(E.wsLabel, ws.label ? `Workspace: ${ws.label}` : ""); pa(E.wsLabel, "title", ws.title || null); }
  hid(E.wsStrip, Boolean(S.conversationId) || !S.workspaceFilter);
 };
 const openMem = (m, host, node, opts) => openInspector({ kind: "lead", host: host || memHost(m), node, member: m }, opts);
 const hiveCtrl = hiveMod?.createHiveController && E.hiveSvg ? hiveMod.createHiveController({
  doc, win, svg: E.hiveSvg, stage: E.hiveStage, viewport: E.hiveViewport, shimmerStrip: E.hiveShimmerStrip,
  zoomInBtn: $("h-zoom-in"), zoomOutBtn: $("h-zoom-out"), zoomFitBtn: $("h-zoom-fit"), zoomPct: $("h-zoom-pct"), unfocusBtn: $("h-unfocus"),
  slider: E.gSlider, playBtn: E.gPlay, liveBtn: E.gLive, paceBtn: $("g-pace"), speedSelect: $("g-speed"),
  expandAll: E.gExpandAll, hideKilled: E.gHideKilled, replayLabel: E.gReplayLabel, caption: E.gCaption,
 }, { onJumpSeq: (s) => jumpToSeq(s), onInspect: (t) => openInspector(t), onRecoverNode: (a) => runAction({ action: "recover", node_alias: a }) }) : null;
 const graphCtrl = graphMod?.createGraphController ? graphMod.createGraphController({
  doc, svg: E.fleetGraph, slider: E.gSlider, startBtn: E.gStart, backBtn: E.gBack, playBtn: E.gPlay, fwdBtn: E.gFwd,
  liveBtn: E.gLive, expandAll: E.gExpandAll, hideKilled: E.gHideKilled, replayLabel: E.gReplayLabel, caption: E.gCaption,
 }, {
  onJumpSeq: (s) => jumpToSeq(s),
  onSelectMember: (name) => { if (E.fSearch) E.fSearch.value = name; S.search = name; const m = arr(S.snap?.members).find((x) => str(x?.name) === name); if (m) openMem(m); },
 }, { bindControls: false }) : null;
 const activeTopo = () => (S.topologyView === "hive" && hiveCtrl ? hiveCtrl : graphCtrl);
 const showToast = (msg) => { if (!E.toast) return; pt(E.toast, msg); hid(E.toast, false); if (S.toastTimer) clearTimeout(S.toastTimer); S.toastTimer = setTimeout(() => hid(E.toast, true), 2400); };
 const setSt = (n, txt, err) => { if (!n) return; pt(n, txt); n.classList.remove("hidden"); n.classList.toggle("is-error", bool(err)); };
 const copySsh = async (h, ws) => { await bridge.copyText(ws ? `ssh -t ${h} ${shSq(`cd ${shSq(ws)} && exec "$SHELL" -l`)}` : `ssh -t ${h}`); showToast(`Copied SSH command for ${h}`); };
 const rawCtrl = rawMod?.createRawInspector && E.rawJson ? rawMod.createRawInspector({
  container: E.rawJson, meta: E.rawMeta, search: $("raw-search"), matches: $("raw-matches"),
  diffOnly: $("raw-diff-only"), diffBadge: $("raw-diff-badge"), pinBtn: $("raw-pin"), sections: $("raw-sections"),
  expandBtn: $("raw-expand"), collapseBtn: $("raw-collapse"), copyBtn: E.rawCopy, copyFullBtn: $("raw-copy-full"),
 }, { doc, copyText: (txt) => bridge?.copyText?.(txt), onToast: showToast }) : null;
 const flashLive = () => { if (!E.livePill) return; E.livePill.classList.add("flash"); if (S.flashTimer) clearTimeout(S.flashTimer); S.flashTimer = setTimeout(() => E.livePill?.classList.remove("flash"), 500); };
 const setLive = (mode, label) => { if (!E.livePill || !E.liveLabel) return; tog(E.livePill, "is-stale", mode === "stale"); tog(E.livePill, "is-offline", mode === "offline"); pt(E.liveLabel, mode === "live" ? (S.transportMode === "sse" ? "Live · SSE" : "Live · Poll") : label); };
 const syncThemeBtn = () => {
  if (!E.themeToggle) return;
  const cur = bridge?.getTheme ? bridge.getTheme() : (doc?.documentElement?.dataset?.theme === "light" ? "light" : "dark");
  pt(E.themeToggle, cur === "light" ? "Dark" : "Light"); pa(E.themeToggle, "aria-pressed", str(cur === "light")); pa(E.themeToggle, "data-theme-mode", cur);
 };
 function setTopologyView(view) {
  const next = (view === "hive" && hiveCtrl) ? "hive" : "graph";
  if (S.topologyView !== next) { activeTopo()?.stopPlay?.(); S.topologyView = next; }
  tog(E.viewHiveBtn, "is-on", next === "hive"); pa(E.viewHiveBtn, "aria-pressed", str(next === "hive"));
  tog(E.viewGraphBtn, "is-on", next === "graph"); pa(E.viewGraphBtn, "aria-pressed", str(next === "graph"));
  hid(E.hiveZoomControls, next !== "hive"); hid(E.hiveStage, next !== "hive");
  hid(E.hiveShimmerStrip, next !== "hive" || !(E.hiveShimmerStrip?.children?.length)); hid(E.graphStage, next !== "graph");
  if (S.snap && S.tab === "graph") activeTopo()?.update(S.snap);
 }
 function switchTab(next) {
  const valid = new Set(["overview", "board", "members", "graph", "raw"]); if (!valid.has(next)) return;
  S.tab = next;
  doc.querySelectorAll(".tab").forEach((b) => { const isOn = b.getAttribute("data-tab") === next; tog(b, "active", isOn); pa(b, "aria-selected", str(isOn)); pa(b, "tabindex", isOn ? "0" : "-1"); });
  for (const id of valid) tog($(`tab-${id}`), "active", id === next);
  if (next === "board" && S.follow && E.feed) E.feed.scrollTop = E.feed.scrollHeight;
  if (next === "graph" && S.snap) { setTopologyView(S.topologyView); activeTopo()?.update(S.snap); }
  if (next === "raw" && S.snap) renderRaw();
 }
 const isExp = (s) => S.expandAllMsgs || S.expandedSeqs.has(s);
 function setExp(s, open) {
  const n = num(s); if (!n) return;
  if (open) { S.expandedSeqs.add(n); while (S.expandedSeqs.size > MAX_MESSAGES) S.expandedSeqs.delete(S.expandedSeqs.values().next().value); }
  else S.expandedSeqs.delete(n);
 }
 function appendMdTokens(parent, text, mode) {
  const re = mode === "inner" ? MD_INNER_RE : MD_INLINE_RE;
  let last = 0, mt; re.lastIndex = 0;
  while ((mt = re.exec(text)) !== null) {
   if (mt.index > last) add(parent, doc.createTextNode(text.slice(last, mt.index)));
   if (mode !== "inner" && mt[1] !== undefined) {
    const hd = mk(doc, "strong", "md-heading"); appendMdTokens(hd, mt[1].replace(/\*\*((?:[^*\n]|\*(?!\*))+)\*\*/g, "$1"), "inner"); add(parent, hd);
   } else if ((mode === "inner" ? mt[1] : mt[2]) !== undefined) {
    add(parent, mk(doc, "code", "md-code", mode === "inner" ? mt[1] : mt[2]));
   } else if (mode !== "inner" && mt[3] !== undefined) {
    if (mt[3].trim()) { const st = mk(doc, "strong", ""); appendMdTokens(st, mt[3], "inner"); add(parent, st); }
    else add(parent, doc.createTextNode(mt[0]));
   } else {
    const tok = mode === "inner" ? mt[2] : mt[4];
    if (tok.startsWith("#")) { const n = num(tok.slice(1)), b = mkBtn(doc, "seq-pill", tok, (ev) => { ev?.stopPropagation?.(); jumpToSeq(n); }); pa(b, "data-seq-ref", str(n)); add(parent, b); }
    else add(parent, sp("mention-chip", tok));
   }
   last = mt.index + mt[0].length;
  }
  if (last < text.length) add(parent, doc.createTextNode(text.slice(last)));
 }
 function fillMsgBody(body, src) {
  while (body.firstChild) body.removeChild(body.firstChild);
  appendMdTokens(body, str(src ?? ""), "full");
 }
 function syncCard(card, seq) {
  if (!card) return;
  const o = isExp(seq); tog(card, "is-collapsed", !o); pa(card, "aria-expanded", str(o));
  if (card._chev) { pa(card._chev, "aria-expanded", str(o)); pa(card._chev, "aria-label", o ? "Collapse message" : "Expand message"); pt(card._chev, o ? "▾" : "▸"); }
  if (card._body && card._rawText != null && card._openState !== o) {
   card._openState = o;
   fillMsgBody(card._body, o ? card._rawText : card._rawText.replace(/\r?\n(?:[ \t]*\r?\n)+/g, "\n"));
  }
 }
 function syncCards() {
  if (E.fExpandMsgs) { pt(E.fExpandMsgs, S.expandAllMsgs ? "Collapse all" : "Expand all"); tog(E.fExpandMsgs, "is-on", S.expandAllMsgs); pa(E.fExpandMsgs, "aria-pressed", str(S.expandAllMsgs)); }
  for (const ch of Array.from(E.feed?.children || [])) { const s = num(ch?.getAttribute?.("data-seq") || 0); if (s) syncCard(ch, s); }
 }
 function togCard(seq) {
  const n = num(seq); if (!n) return;
  if (isExp(n)) {
   if (S.expandAllMsgs) { S.expandAllMsgs = false; for (const m of arr(S.snap?.messages)) if (m?.seq != null && num(m.seq) !== n) setExp(num(m.seq), true); }
   setExp(n, false);
  } else setExp(n, true);
  syncCards();
 }
 function jumpToSeq(seq) {
  const n = num(seq) || 0; if (n) setExp(n, true);
  S.channel = "all"; S.search = ""; if (E.fSearch) E.fSearch.value = "";
  S.highlightSeq = n; switchTab("board"); renderBoard();
  E.feed?.querySelector?.(`[data-seq="${S.highlightSeq}"]`)?.scrollIntoView?.({ block: "center" });
 }
 function rebuildIndexes(snap) {
  S.msgBySeq.clear(); for (const m of arr(snap?.messages).slice(-MAX_MESSAGES)) if (m?.seq != null) S.msgBySeq.set(num(m.seq), m);
  S.nodeByAlias.clear(); S.localAnchor = "";
  for (const n of arr(snap?.nodes).slice(0, MAX_NODES)) {
   if (!n?.alias) continue; const al = str(n.alias); S.nodeByAlias.set(al, n);
   if (n.is_local === true || lo(n.role) === "anchor") S.localAnchor = S.localAnchor || al;
  }
  S.memberByName.clear();
  for (const m of arr(snap?.members)) {
   if (m?.name) S.memberByName.set(str(m.name), m);
   if (!S.localAnchor && m?.resolved_node) S.localAnchor = str(m.resolved_node);
  }
 }
 function renderHeader() {
  const snap = S.snap, fleets = sortFleets(arr(snap?.fleets).filter(matchesCid)), active = (snap?.fleet && matchesCid(snap.fleet)) ? snap.fleet : null;
  rec(E.fleetSelect, fleets.length ? fleets : (active ? [active] : []), (f) => str(f.fleet_id || ""), (f) => {
   const o = mk(doc, "option", "", `${f.title || f.fleet_id} (${f.status || "active"})`); o.value = str(f.fleet_id || ""); return o;
  }, (o, f) => { pt(o, `${f.title || f.fleet_id} (${f.status || "active"})`); o.value = str(f.fleet_id || ""); o.selected = bool(active && o.value === str(active.fleet_id || "")); });
  if (active && E.fleetSelect) E.fleetSelect.value = str(active.fleet_id || "");
  if (active) { const t = `Fleet · ${active.title || active.fleet_id}`; if (doc && doc.title !== t) doc.title = t; bridge?.setTabTitle?.(t); }
  if (E.scopePill) hid(E.scopePill, S.snap?.scope_fallback !== "workspace");
  if (E.quotaPill) { const qi = fmtQuotaSummary(snap?.quota || null); pc(E.quotaPill, `pill ${qi.cls}`); pt(E.quotaPill, qi.text); pa(E.quotaPill, "title", qi.title || null); }
  const nodes = arr(snap?.nodes), hosts = new Set(arr(snap?.members).map((m) => str(m?.node_alias || m?.host_label || "")).filter(Boolean));
  const tot = nodes.length || hosts.size, online = nodes.length ? nodes.filter((n) => n && n.reachable !== false).length : hosts.size;
  if (E.nodesPill) { pc(E.nodesPill, `pill ${tot && online === tot ? "pill-ok" : tot ? "pill-warn" : "pill-muted"}`); pt(E.nodesPill, `${online}/${tot} nodes`); }
  pt(E.tabCountBoard, str(arr(snap?.messages).length)); pt(E.tabCountMembers, str(arr(snap?.members).length));
 }
 function renderOverview() {
  const snap = S.snap, alerts = deriveAlerts(snap);
  if (E.tabBadgeOv) { pt(E.tabBadgeOv, str(alerts.length)); hid(E.tabBadgeOv, !alerts.length); }
  if (E.ovAlerts) {
   hid(E.ovAlerts, !alerts.length);
   rec(E.ovAlerts, alerts, (a) => a._key, (a) => {
    const badge = sp("pill pill-danger alert-pill hidden", ""), strong = mk(doc, "strong", ""), span = sp("", "");
    const seqB = mkBtn(doc, "seq-pill hidden", "", () => { if (row._a?.seq) jumpToSeq(row._a.seq); });
    const recB = mkBtn(doc, `${B} btn-danger hidden`, "Recover", () => { if (row._a?.node_alias) runAction({ action: "recover", node_alias: row._a.node_alias }, recB); });
    const row = dv("alert-row", dv("alert-copy", badge, strong, span), dv("btn-grp", seqB, recB)); row.setAttribute("role", "listitem");
    row._r = { badge, strong, span, seqB, recB }; row._a = a; return row;
   }, (row, a) => {
    row._a = a; const sev = (a.severity === "danger" || a.severity === "error") ? "danger" : (a.severity === "warn" || a.severity === "warning") ? "warn" : "info";
    const isBlk = a.kind === "blocker_post" || a.kind === "blocker";
    pc(row, `alert-row alert-${sev}`); hid(row._r.badge, !isBlk); pt(row._r.badge, isBlk ? "[blocker]" : "");
    pt(row._r.strong, `${a.title || (a.member ? `${a.kind || "Alert"} (${a.member})` : (a.kind || "Alert"))}: `);
    pt(row._r.span, str(a.message || "")); hid(row._r.seqB, !a.seq); if (a.seq) pt(row._r.seqB, `#${a.seq}`);
    hid(row._r.recB, a.kind !== "unreachable" || !a.node_alias);
   });
  }
  const plan = snap?.plan || {}, goal = plan.goal && typeof plan.goal === "object" ? plan.goal : {};
  const membersArr = arr(snap?.members), byName = new Map(membersArr.map((m) => [str(m.name), m]));
  const tracker = buildDoneTracker(snap?.messages, membersArr);
  const fleetDone = lo(snap?.fleet?.status) === "done", fleetActive = lo(snap?.fleet?.status || "active") === "active";
  const taskDone = (name, mem) => isTaskDone(name, mem, tracker, fleetDone);
 const { threads, autoDerived: autoDerivedThreads } = deriveOverviewThreads(plan, membersArr, S.nodeByAlias, S.localAnchor);
  const tKeyOf = (n) => (n && typeof n === "object" ? str(n.id || n.name || n.member || "") : str(n));
  let totT = 0, doneT = 0;
  for (const th of threads) { const ts = arr(th.tasks); totT += ts.length; doneT += ts.filter((n) => { const k = tKeyOf(n); return taskDone(k, byName.get(k)); }).length; }
  const doneM = membersArr.filter((m) => taskDone(m.name, m)).length;
  const pct = totT > 0 ? doneT / totT : (membersArr.length ? doneM / membersArr.length : 0);
  let activeMembers = 0, activeSubs = 0;
  for (const m of membersArr) {
   if (normState(m) === "working") activeMembers += 1;
   const sub = resolveSubSwarm ? resolveSubSwarm(m, snap?.sub_swarms) : (m.sub_swarm || null);
   if (sub) activeSubs += num(sub.active_count || 0);
  }
  const totalWorking = activeMembers + activeSubs, showWork = fleetActive && totalWorking > 0;
  if (E.ovGoal) {
   if (!E.ovGoal._r) {
    const h2 = mk(doc, "h2", "goal-title", ""), p = mk(doc, "p", "goal-line", ""), pill = sp(P, "");
    const workDot = sp("dot dot-working goal-working-dot"), workLbl = sp("", ""), workPill = add(sp("pill pill-ok goal-working-pill hidden"), workDot, workLbl);
    const rFg = svgEl(doc, "circle", { class: "goal-ring-fg", cx: "18", cy: "18", r: "14", pathLength: "1", "stroke-dasharray": "0 1" });
    const rSvg = add(svgEl(doc, "svg", { class: "goal-ring", viewBox: "0 0 36 36", "aria-hidden": "true" }), svgEl(doc, "circle", { class: "goal-ring-bg", cx: "18", cy: "18", r: "14" }), rFg);
    add(E.ovGoal, dv("goal-row", rSvg, dv("goal-copy", h2, p), dv("goal-pills", workPill, pill))); E.ovGoal._r = { h2, p, pill, workPill, workLbl, rFg };
   }
   const authoredGoal = goal.line || goal.summary || goal.description || (typeof plan.goal === "string" ? plan.goal.trim() : "");
   const nodeCount = new Set(membersArr.map((m) => resolveHost(m, S.nodeByAlias, S.localAnchor)).filter(Boolean)).size || 1;
   const autoGoal = membersArr.length ? `${membersArr.length} member${membersArr.length === 1 ? "" : "s"} across ${nodeCount} node${nodeCount === 1 ? "" : "s"} · ${activeMembers} working · ${doneM} done` : "";
   const gLine = authoredGoal || autoGoal || "No plan.json goal recorded yet. Run fleet_plan to publish threads.";
   pt(E.ovGoal._r.h2, goal.title || snap?.fleet?.title || "Fleet Goal"); pt(E.ovGoal._r.p, gLine);
   hid(E.ovGoal._r.workPill, !showWork); pa(E.ovGoal._r.workPill, "data-working-count", str(showWork ? totalWorking : 0));
   pt(E.ovGoal._r.workLbl, activeMembers > 0 ? (activeSubs > 0 ? `${activeMembers} working · ${activeSubs} sub` : `${activeMembers} working`) : `${activeSubs} sub working`);
   const hasProg = totT > 0 ? doneT > 0 : doneM > 0;
   pc(E.ovGoal._r.pill, `pill ${(fleetDone || hasProg) ? "pill-ok" : "pill-muted"}`);
   pt(E.ovGoal._r.pill, totT ? `${doneT}/${totT}` : (doneM > 0 ? `${doneM}/${membersArr.length}` : `${activeMembers} active`));
   pc(E.ovGoal._r.rFg, `goal-ring-fg${(fleetDone || pct > 0) ? " is-done" : ""}`);
   pa(E.ovGoal._r.rFg, "stroke-dasharray", `${Math.max(0.04, pct).toFixed(2)} 1`);
  }
  if (E.ovThreads) {
   if (!E.ovThreads._list) add(E.ovThreads, E.ovThreads._title = mk(doc, "h3", "section-title", "Plan Threads"), E.ovThreads._list = dv(""));
   pt(E.ovThreads._title, autoDerivedThreads ? "Active Fleet Roster" : "Plan Threads");
   rec(E.ovThreads._list, threads.length ? threads : [{ _e: true, id: "__e__" }], (th, i) => str(th.id || th.title || i), (th) => {
    if (th._e) return mk(doc, "div", "card muted", "No threads defined in plan.json.");
    const title = sp("thread-title", ""), cnt = sp(P, ""), fill = dv("thread-bar-fill"), gEl = dv("muted hidden"), tEl = dv("thread-tasks");
    const card = dv("thread-card", dv("thread-head", title, cnt), dv("thread-bar", fill), gEl, tEl); card._r = { title, cnt, fill, gEl, tEl }; return card;
   }, (card, th) => {
    if (th._e || !card._r) return;
    const ts = arr(th.tasks), done = ts.filter((n) => { const k = tKeyOf(n); return taskDone(k, byName.get(k)); }).length;
    pt(card._r.title, th.title || th.id || "Thread"); pc(card._r.cnt, `pill ${done > 0 ? "pill-ok" : "pill-muted"}`); pt(card._r.cnt, `${done}/${ts.length}`);
    card._r.fill.style.transform = `scaleX(${(ts.length ? done / ts.length : 0).toFixed(3)})`;
    const g = typeof th.goal === "string" ? th.goal : (th.goal?.line || th.goal?.summary || th.goal?.description || th.goal?.title || "");
    hid(card._r.gEl, !g); pt(card._r.gEl, g);
    rec(card._r.tEl, ts, (tn, i) => `${tKeyOf(tn)}:${i}`, () => {
     const dot = sp("dot"), nm = sp("task-member"), shim = mkShim(doc, "", "task-desc"), row = dv("task-row", dot, nm, shim);
     row._r = { dot, nm, shim }; return row;
    }, (row, tn) => {
     const k = tKeyOf(tn), mem = byName.get(k), st = normState(mem), isD = taskDone(k, mem);
     pc(row._r.dot, `dot dot-${isD ? "done" : st}`); pt(row._r.nm, k); upShim(row._r.shim, formatTaskDesc(tn && typeof tn === "object" ? tn : plan.tasks?.[k], mem, isD ? "done" : st), st === "working");
    });
   });
  }
  if (E.ovHarvests) {
   if (!E.ovHarvests._list) add(E.ovHarvests, mk(doc, "h3", "section-title", "Gate 2 Harvests"), E.ovHarvests._list = dv(""));
   const hs = dedupeHarvests(arr(snap?.harvests)).slice(0, MAX_HARVESTS);
   rec(E.ovHarvests._list, hs.length ? hs : [{ _e: true, worker_name: "__e__" }], (h, i) => str(h.worker_name || h.branch_name || i), (h) => {
    if (h._e) return mk(doc, "div", "card muted", "No worker branches queued for Gate 2 landing.");
    const nm = sp("thread-title", ""), pill = sp("pill", ""), br = dv("harvest-branch");
    const landB = mkBtn(doc, `${B} btn-primary`, "Land / Gate 2", () => runAction({ action: "land", fleet_id: S.fleetId, worker_name: card._h.w, branch_name: card._h.br }, landB));
    landB.setAttribute("data-action", "land");
    const copyB = mkBtn(doc, B, "Copy GPG Merge", async () => { await bridge.copyText(card._h.cmd); showToast("Copied GPG merge command"); });
    const card = dv("harvest-card", dv("harvest-head", nm, pill), br, dv("harvest-actions", landB, copyB)); card._r = { nm, pill, br }; return card;
   }, (card, h) => {
    if (h._e || !card._r) return;
    const v = str(h.gate2_verdict || h.status || "pending").toUpperCase(), br = str(h.branch_name || `fleet/${snap?.fleet?.fleet_id || "id"}/${h.worker_name || "worker"}`);
    card._h = { w: h.worker_name, br, cmd: str(h.merge_command || `git merge --no-ff -S ${br}`) };
    pt(card._r.nm, h.worker_name || "worker"); pc(card._r.pill, `pill ${v === "PASS" ? "pill-ok" : v === "FAIL" ? "pill-danger" : "pill-warn"}`); pt(card._r.pill, `Gate 2: ${v}`); pt(card._r.br, br);
   });
  }
  if (E.ovShots) {
   const shots = arr(snap?.screenshots).map((s) => ({ ...s, safeUrl: safeFrameUrl(s) })).filter((s) => bool(s.safeUrl)).slice(-MAX_SCREENSHOTS);
   S.lbShots = shots; hid(E.ovShots, !shots.length);
   if (shots.length) {
    if (!E.ovShots._grid) add(E.ovShots, E.ovShots._title = mk(doc, "h3", "section-title", ""), E.ovShots._grid = dv("shot-grid"));
    pt(E.ovShots._title, `Progress Reel (${shots.length}/${MAX_SCREENSHOTS})`);
    rec(E.ovShots._grid, shots, (s, i) => `${s.safeUrl}:${s.seq || i}`, () => {
     const btn = mkBtn(doc, "shot-item", "", () => openLightbox(btn._i)), img = doc.createElement("img"), cap = dv("shot-cap");
     img.className = "shot-thumb"; add(btn, img, cap); btn._r = { img, cap }; btn._i = 0; return btn;
    }, (btn, s, i) => { btn._i = i; if (btn._r.img.src !== s.safeUrl) btn._r.img.src = s.safeUrl; btn._r.img.alt = str(s.caption || s.agent || "Fleet screenshot"); pt(btn._r.cap, s.caption || `${s.agent || "worker"} #${s.seq || "?"}`); });
   }
  }
 }
 function renderMsgCard(m) {
  const seq = num(m.seq || 0), open = isExp(seq), tags = parseTags(m);
  const card = mk(doc, "article", `msg-card${open ? "" : " is-collapsed"}${seq === S.highlightSeq ? " is-highlight" : ""}${tags.includes("blocker") ? " is-blocker" : ""}`);
  pa(card, "data-seq", str(seq)); pa(card, "aria-expanded", str(open));
  const chev = mkBtn(doc, "msg-chev", open ? "▾" : "▸", (ev) => { ev?.stopPropagation?.(); togCard(seq); });
  pa(chev, "aria-expanded", str(open)); pa(chev, "aria-label", open ? "Collapse message" : "Expand message"); card._chev = chev;
  const head = dv("msg-head", chev, sp("msg-seq", `#${seq}`), mkBtn(doc, "msg-agent", m.agent || "unknown", (ev) => { ev?.stopPropagation?.(); const mem = arr(S.snap?.members).find((x) => str(x?.name) === str(m.agent || "")); if (mem) openMem(mem); }));
  if (m.node_alias) add(head, sp(P, fmtHostLabel(m.node_alias, S.memberByName.get(str(m.agent || ""))?.resolved_node, S.localAnchor)));
  if (m.channel && m.channel !== "main") add(head, sp(P, `#${m.channel}`));
  if (isDirectPeerMsg(m)) add(head, sp("pill pill-peer", (m.relay_latency_ms != null && Number.isFinite(num(m.relay_latency_ms))) ? `direct · ${fmtMs(m.relay_latency_ms)}ms` : "direct"));
  for (const tag of tags) add(head, sp(`pill ${tag === "done" ? "pill-ok" : tag === "stall" ? "pill-warn" : "pill-danger"}`, `[${tag}]`));
  add(head, sp("msg-time", fmtTime(m.ts || m.created_at)));
  const body = dv("msg-body"), rawText = str(m.text || "").replace(/^(?:[ \t]*\r?\n)+/, "");
  card._body = body; card._rawText = rawText; card._openState = open;
  fillMsgBody(body, open ? rawText : rawText.replace(/\r?\n(?:[ \t]*\r?\n)+/g, "\n"));
  on(card, "click", (ev) => {
   const tgt = ev?.target;
   if (tgt && tgt !== card && (tgt.closest?.("button,a,.seq-pill,.msg-agent") || /^(BUTTON|A)$/i.test(str(tgt.tagName || "")))) return;
   if (win?.getSelection?.()?.toString?.()) return;
   togCard(seq);
  });
  return add(card, head, body);
 }
 function renderBoard() {
  const snap = S.snap, msgs = arr(snap?.messages), chans = new Set(["main"]);
  for (const c of arr(snap?.channels)) if (c?.name) chans.add(str(c.name));
  for (const m of msgs) if (m?.channel) chans.add(str(m.channel));
  const chList = [...chans];
  rec(E.channelPills, ["all", ...chList], (ch) => ch, (ch) => {
   const b = mkBtn(doc, "ch-pill", ch === "all" ? "All" : `#${ch}`, () => { S.channel = ch; renderBoard(); });
   pa(b, "role", "tab"); pa(b, "data-channel", ch); return b;
  }, (b, ch) => pc(b, `ch-pill${S.channel === ch ? " active" : ""}`));
  if (E.compCh) {
   const prev = E.compCh.value || "main";
   rec(E.compCh, chList, (ch) => ch, (ch) => { const o = mk(doc, "option", "", `#${ch}`); o.value = ch; return o; }, (o, ch) => { o.value = ch; o.selected = ch === prev; });
  }
  const q = lo(S.search.trim());
  const filtered = msgs.filter((m) => m && (S.channel === "all" || str(m.channel || "main") === S.channel)
   && (!q || lo(m.text).includes(q) || lo(m.agent).includes(q) || `#${m.seq}`.includes(q) || lo(m.channel).includes(q)));
  appendFeedDelta(E.feed, filtered, renderMsgCard, { doc, filterKey: `${S.fleetId}|${S.channel}|${q}`, follow: S.follow, highlightSeq: S.highlightSeq, unreadAfterSeq: S.follow ? 0 : S.unreadAfterSeq, maxItems: MAX_MESSAGES });
  syncCards();
 }
 function renderMembers() {
  const raw = arr(S.snap?.members), list = raw.filter((m) => m && (!S.hideKilled || normState(m) !== "killed"));
  pt(E.mSummary, `${raw.filter((m) => normState(m) === "working").length} working · ${raw.length} total members`);
  if (!E.membersList) return;
  const groups = new Map();
  for (const m of list) { const h = resolveHost(m, S.nodeByAlias, S.localAnchor); if (!groups.has(h)) groups.set(h, []); groups.get(h).push(m); }
  const gArr = groups.size ? [...groups.entries()].map(([host, members]) => ({ host, members })) : [{ _e: true, host: "__e__" }];
  rec(E.membersList, gArr, (g) => g.host, (g) => {
   if (g._e) return mk(doc, "div", "card muted", "No fleet members registered yet.");
   const dot = sp("dot"), nameS = sp("", g.host), hwTxt = sp("host-hw", ""), hwMeta = sp("host-hw-meta", ""), bars = sp("hw-bars-inline"), bRefs = [];
   for (const lbl of ["CPU", "RAM", "GPU"]) { const f = sp("hw-mini-fill hw-muted"); add(bars, add(sp("hw-mini"), sp("", lbl), add(sp("hw-mini-track"), f))); bRefs.push(f); }
   const recB = mkBtn(doc, `${B} btn-danger hidden`, "Recover", () => runAction({ action: "recover", node_alias: wrap._host }, recB));
   recB.setAttribute("data-action", "recover");
   const grid = dv("member-grid"), wrap = dv("host-group", dv("host-header", add(sp("host-title"), dot, nameS), add(sp("host-hw-wrap"), hwTxt, hwMeta, bars, recB)), grid);
   wrap.setAttribute("role", "listitem"); wrap._r = { dot, nameS, hwTxt, hwMeta, bRefs, recB, grid }; wrap._host = g.host; return wrap;
  }, (wrap, g) => {
   if (g._e || !wrap._r) return;
   wrap._host = g.host;
   const resNode = g.members.find((m) => m.resolved_node)?.resolved_node || "", dispHost = fmtHostLabel(g.host, resNode, S.localAnchor);
   const node = S.nodeByAlias.get(g.host) || S.nodeByAlias.get(resNode) || g.members.find((m) => m.hw)?.hw || null;
   pc(wrap._r.dot, `dot ${node?.reachable === false ? "dot-killed" : "dot-working"}`); pt(wrap._r.nameS, dispHost);
   const rawGpu = str(node?.gpu || "").trim(), shortGpu = fmtGpuShort(rawGpu);
   const ram = node?.ram_used_mb != null && node?.ram_total_mb ? `${(node.ram_used_mb / 1024).toFixed(1)}/${(node.ram_total_mb / 1024).toFixed(0)}G` : "";
   const metaStr = [ram, node?.cpu_load ? `load ${node.cpu_load}` : ""].filter(Boolean).join(" · "), gpuDisp = shortGpu || (!metaStr ? "telemetry pending" : "");
   pt(wrap._r.hwTxt, gpuDisp); hid(wrap._r.hwTxt, !gpuDisp); pa(wrap._r.hwTxt, "title", rawGpu || null);
   pt(wrap._r.hwMeta, metaStr ? (shortGpu ? `· ${metaStr}` : metaStr) : ""); hid(wrap._r.hwMeta, !metaStr);
   if (computeTelemetryBars) computeTelemetryBars(node).forEach((b, i) => { pc(wrap._r.bRefs[i], `hw-mini-fill hw-${b.level}`); wrap._r.bRefs[i].style.transform = `scaleX(${b.pct != null ? Math.max(0.05, b.pct / 100).toFixed(2) : "0"})`; });
   hid(wrap._r.recB, node?.reachable !== false);
   rec(wrap._r.grid, g.members, (m) => str(m.name), (m) => {
    const dot = sp("dot"), owner = sp("member-owner", ""), stP = sp(P, ""), subP = sp("pill pill-info hidden", "");
    const trP = sp(P, ""), wsP = sp(`${P} hidden`, ""), modP = sp(`${P} hidden`, ""), stpP = sp(P, ""), tokP = sp(P, "");
    const shim = mkShim(doc, ""), actBox = dv("member-activity hidden", shim);
    const inspB = mkBtn(doc, B, "Inspect", () => openMem(card._m, card._h, card._n));
    const openB = mkBtn(doc, `${B} btn-primary hidden`, "Open Thread", () => { if (card._m?.conversation_id) bridge.toggleConversation(str(card._m.conversation_id)); });
    const sshB = mkBtn(doc, `${B} hidden`, "Copy SSH Attach", () => copySsh(card._h, card._m?.workspace_path));
    const actBtn = (cls, lbl, a) => { const b = mkBtn(doc, cls, lbl, () => runAction({ action: a, fleet_id: S.fleetId, member_name: card._m.name }, b)); pa(b, "data-action", a); return b; };
    const suspB = actBtn(`${B} btn-warn hidden`, "Suspend", "suspend"), revB = actBtn(`${B} btn-ok hidden`, "Revive", "revive"), killB = actBtn(`${B} btn-danger hidden`, "Kill", "kill");
    const modB = mkBtn(doc, `${B} hidden`, "Model", () => openMem(card._m, card._h, card._n, { focusModel: 1 })); pa(modB, "data-action", "model-open");
    const logB = mkBtn(doc, B, "Logs", () => openMem(card._m, card._h, card._n, { openLogs: 1 })); pa(logB, "data-action", "logs");
    const card = dv("member-card", dv("member-top", dot, owner, stP, subP), dv("member-meta", trP, wsP, modP, stpP, tokP), actBox, dv("member-actions", inspB, openB, sshB, suspB, revB, modB, logB, killB));
    card._r = { dot, owner, stP, subP, trP, wsP, modP, stpP, tokP, actBox, shim, openB, sshB, suspB, revB, modB, logB, killB }; card._m = m; return card;
   }, (card, m) => {
    card._m = m; card._h = g.host; card._n = node;
    const st = normState(m), r = card._r, sub = resolveSubSwarm ? resolveSubSwarm(m, S.snap?.sub_swarms) : (m.sub_swarm || null);
    pc(card, `member-card${st === "killed" ? " is-killed" : ""}`); pc(r.dot, `dot dot-${st}`);
    const rawOwn = str(m.owner?.label || ""), mHost = fmtHostLabel(m.host_label || m.node_alias || g.host, m.resolved_node, S.localAnchor), cleanAct = sanitizeActivityLabel(m.activity);
    pt(r.owner, (rawOwn && !/@(?:anchor|local)$/i.test(rawOwn)) ? rawOwn : `${m.name}@${mHost}`); pt(r.stP, st);
    hid(r.subP, !sub?.total_count); if (sub?.total_count) pt(r.subP, `sub ${sub.active_count}/${sub.total_count}`);
    pt(r.trP, m.transport || m.mode || "local"); hid(r.wsP, !m.workspace_mode); if (m.workspace_mode) pt(r.wsP, `ws:${m.workspace_mode}`);
    hid(r.modP, !m.model); if (m.model) pt(r.modP, str(m.model));
    const tokInfo = fmtMemberTok(m, false);
    pt(r.stpP, `${num(m.steps || 0)} steps`); pt(r.tokP, tokInfo.text); pa(r.tokP, "title", tokInfo.title || null); pa(r.tokP, "data-tok-live", tokInfo.live ? "1" : null);
    hid(r.actBox, !cleanAct); if (cleanAct) upShim(r.shim, cleanAct, st === "working");
    const isLoc = m.local === 1 || m.local === true, alive = st !== "killed" && str(m.role || "") !== "coordinator";
    hid(r.openB, !(isLoc && m.conversation_id)); hid(r.sshB, isLoc); hid(r.suspB, !(alive && st !== "stopped")); hid(r.revB, !(alive && st === "stopped")); hid(r.modB, !alive); hid(r.killB, !alive);
   });
  });
 }
 async function loadMemberLogs(memberName) {
  if (!memberName || !E.inspLogsOutput) return;
  const reqId = ++S.logsReqSeq;
  S.logsOpenFor = memberName; hid(E.inspLogsSection, false); pt(E.inspLogsMeta, "loading…"); pt(E.inspLogsOutput, "Loading member logs…");
  if (E.inspLogsRefresh) E.inspLogsRefresh.disabled = true;
  try {
   const qs = new URLSearchParams({ member: memberName, lines: "80" }); if (S.fleetId) qs.set("fleet_id", S.fleetId);
   const data = await bridge.getJson(`/api/member/logs?${qs.toString()}`);
   if (reqId !== S.logsReqSeq || S.destroyed) return;
   const lines = arr(data?.lines);
   pt(E.inspLogsMeta, `${lines.length} line${lines.length === 1 ? "" : "s"}${data?.truncated ? " · truncated" : ""}`);
   pt(E.inspLogsOutput, lines.length ? lines.join("\n") : "No diagnostic logs recorded yet.");
  } catch (err) {
   if (reqId !== S.logsReqSeq || S.destroyed) return;
   pt(E.inspLogsMeta, "error"); pt(E.inspLogsOutput, `Failed to load logs: ${err?.message || "error"}`);
  } finally { if (E.inspLogsRefresh && reqId === S.logsReqSeq) E.inspLogsRefresh.disabled = false; }
 }
 function openInspector(target, opts = {}) {
  if (!target || !E.inspDrawer) return;
  const m = target.member || null, w = target.worker || null, mName = str(m?.name || target.memberName || "");
  S.inspectTarget = { kind: target.kind || "lead", host: str(target.host || memHost(m)), memberName: mName, subWorkerName: str(w?.name || target.subWorkerName || "") };
  if (S.logsOpenFor !== mName) S.logsOpenFor = "";
  hid(E.inspDrawer, false); hid(E.inspSteerStatus, true); hid(E.inspModelStatus, true); E.inspDrawer.scrollTop = 0; renderInspector();
  if (opts.openLogs && mName && !w) loadMemberLogs(mName);
  if (opts.focusModel && E.inspModelInput && !isHid(E.inspModelForm)) E.inspModelInput.focus?.();
 }
 const closeInspector = () => { S.inspectTarget = null; S.logsOpenFor = ""; hid(E.inspDrawer, true); };
 function resolveInspectorCtx() {
  const t = S.inspectTarget, snap = S.snap; if (!t || !snap) return null;
  const member = t.memberName ? arr(snap.members).find((m) => str(m?.name) === t.memberName) || null : null;
  const host = t.host || memHost(member), node = S.nodeByAlias.get(host) || member?.hw || null;
  const sub = member && resolveSubSwarm ? resolveSubSwarm(member, snap.sub_swarms) : (member?.sub_swarm || null);
  return { target: t, host, node, member, sub, worker: (t.kind === "subworker" && sub && t.subWorkerName) ? (sub.workers.find((w) => w.name === t.subWorkerName) || null) : null };
 }
 function renderInspector() {
  if (!S.inspectTarget || !E.inspDrawer || isHid(E.inspDrawer)) return;
  const ctx = resolveInspectorCtx(); if (!ctx) return;
  const { host, node, member, sub, worker } = ctx, stCls = (s) => (s === "working" ? "pill-ok" : s === "stalled" ? "pill-warn" : "pill-muted"), mSt = member ? normState(member) : "";
  pt(E.inspTitle, worker ? `${worker.name} (${member?.name || "local swarm"})` : member ? `${member.name}@${host || "fleet"}` : `Device · ${host}`);
  const badges = worker ? [{ k: "k", c: "pill pill-info", t: `swarm worker · ${worker.role}` }, { k: "s", c: `pill ${stCls(worker.state)}`, t: worker.state }, ...(worker.model ? [{ k: "m", c: P, t: worker.model }] : [])]
   : member ? [{ k: "r", c: "pill pill-primary", t: str(member.ring || "ring3") }, { k: "s", c: `pill ${stCls(mSt)}`, t: mSt }, { k: "tr", c: P, t: str(member.transport || member.mode || "local") }, ...(member.model ? [{ k: "m", c: P, t: str(member.model) }] : [])]
    : [{ k: "r", c: "pill pill-primary", t: str(node?.ring || "ring3") }, { k: "ok", c: `pill ${node?.reachable === false ? "pill-danger" : "pill-ok"}`, t: node?.reachable === false ? "unreachable" : "online" }];
  rec(E.inspBadges, badges, (b) => b.k, (b) => sp(b.c, b.t), (n, b) => { pc(n, b.c); pt(n, b.t); });
  const meta = worker ? [`Host: ${host || "local"}`, `${worker.steps} steps`, worker.waiting_on ? `Waiting on: @${worker.waiting_on}` : "", worker.conversation_id ? `CID: ${worker.conversation_id.slice(0, 12)}` : ""]
   : member ? [`Role: ${member.role || "worker"}`, `${num(member.steps || 0)} steps`, fmtMemberTok(member, false).text, sub ? `Local Swarm: ${sub.active_count}/${sub.total_count}` : ""]
    : [node?.gpu ? fmtGpuShort(node.gpu) : "", node?.cpu_load ? `load ${node.cpu_load}` : "", node?.ram_total_mb ? `${(num(node.ram_used_mb || 0) / 1024).toFixed(1)}/${(num(node.ram_total_mb) / 1024).toFixed(0)}G RAM` : ""];
  pt(E.inspMeta, meta.filter(Boolean).join(" · ") || "No telemetry yet");
  if (E.inspShimmer) {
   if (!E.inspShimmer._shim) E.inspShimmer.appendChild(E.inspShimmer._shim = mkShim(doc, ""));
   upShim(E.inspShimmer._shim, worker ? (worker.activity || worker.state) : member ? (member.activity || mSt) : (node?.error || (node?.reachable === false ? "Node unreachable" : "Host online")), worker ? worker.state === "working" : member ? mSt === "working" : false);
  }
  const acts = [], effCid = str(worker?.conversation_id || member?.conversation_id || ""), isLoc = bool(member ? (member.local === 1 || member.local === true) : (node?.is_local === true || node?.role === "anchor"));
  const canManage = bool(member && !worker && mSt !== "killed" && str(member.role || "") !== "coordinator");
  if (isLoc && effCid) acts.push({ k: "focus", l: "Focus Thread", c: `${B} btn-primary`, fn: () => bridge.toggleConversation(effCid) });
  if (!isLoc && host) acts.push({ k: "ssh", l: "Copy SSH Attach", c: B, fn: () => copySsh(host, member?.workspace_path) });
  if (canManage && mSt !== "stopped") acts.push({ k: "suspend", act: "suspend", l: "Suspend", c: `${B} btn-warn`, fn: (b) => runAction({ action: "suspend", fleet_id: S.fleetId, member_name: member.name }, b) });
  if (canManage && mSt === "stopped") acts.push({ k: "revive", act: "revive", l: "Revive", c: `${B} btn-ok`, fn: (b) => runAction({ action: "revive", fleet_id: S.fleetId, member_name: member.name }, b) });
  if (member?.name && !worker) {
   const logsOn = S.logsOpenFor === member.name;
   acts.push({ k: "logs", act: "logs", exp: str(logsOn), l: logsOn ? "Hide Logs" : "Logs", c: `${B}${logsOn ? " is-on" : ""}`, fn: () => { if (S.logsOpenFor === member.name) { S.logsOpenFor = ""; hid(E.inspLogsSection, true); } else loadMemberLogs(member.name); renderInspector(); } });
  }
  if (member?.name) acts.push({ k: "filter", l: "Filter Board", c: B, fn: () => { S.search = member.name; if (E.fSearch) E.fSearch.value = member.name; switchTab("board"); renderBoard(); } });
  if (node?.reachable === false && host) acts.push({ k: "recover", act: "recover", l: "Recover Node", c: `${B} btn-danger`, fn: (b) => runAction({ action: "recover", node_alias: host }, b) });
  rec(E.inspActions, acts, (a) => a.k, (a) => { const b = mkBtn(doc, a.c, a.l, () => b._fn?.(b)); b._fn = a.fn; return b; }, (b, a) => { pc(b, a.c); pt(b, a.l); b._fn = a.fn; pa(b, "data-action", a.act || null); pa(b, "aria-expanded", a.exp ?? null); });
  if (E.inspModelForm) { hid(E.inspModelForm, !canManage); if (canManage && E.inspModelInput) { if (S.modelSeedFor !== member.name) { E.inspModelInput.value = str(member.model || ""); S.modelSeedFor = member.name; } pa(E.inspModelInput, "title", member.model_mismatch ? `Requested: ${member.requested_model} | Effective: ${member.effective_model}` : null); } }
  if (E.inspLogsSection) hid(E.inspLogsSection, !(member && !worker && S.logsOpenFor === member.name));
  if (E.inspSubworkers) { const sw = sub?.workers || []; hid(E.inspSubworkers, !sw.length); rec(E.inspSubworkers, sw, (w) => w.name, (w) => { const b = mkBtn(doc, B, w.name, () => openInspector({ kind: "subworker", host, node, member, worker: b._w })); b._w = w; return b; }, (b, w) => { b._w = w; pc(b, `${B}${worker?.name === w.name ? " is-on" : ""}`); pt(b, `${w.name} (${w.state})`); }); }
  const recent = [], who = worker?.name || member?.name || "";
  for (const m of arr(S.snap?.messages)) if (m && (who ? (m.agent === who || str(m.text || "").includes(`@${who}`)) : m.node_alias === host)) recent.push({ key: `f:${m.seq}`, seq: m.seq, agent: m.agent, text: m.text, src: "fleet" });
  for (const sm of sub?.recent_messages || []) if (sm && (!worker || sm.agent === worker.name || str(sm.text || "").includes(`@${worker.name}`))) recent.push({ key: `s:${sm.seq}:${sm.agent}`, seq: 0, subSeq: sm.seq, agent: sm.agent, text: sm.text, src: "sub" });
  const slice = recent.slice(-8);
  rec(E.inspFeed, slice.length ? slice : [{ key: "__n__", e: true }], (it) => it.key, (it) => {
   if (it.e) return mk(doc, "div", "muted", "No recent posts for this target.");
   const seqB = mkBtn(doc, "seq-pill", "", () => { if (row._it?.seq) { closeInspector(); jumpToSeq(row._it.seq); } }), ag = mk(doc, "strong", ""), body = dv("");
   const row = dv("insp-msg", dv("insp-msg-head", seqB, ag), body); row._r = { seqB, ag, body }; row._it = it; return row;
  }, (row, it) => { if (it.e || !row._r) return; row._it = it; pt(row._r.seqB, it.src === "fleet" ? `#${it.seq}` : `sub#${it.subSeq || "?"}`); pt(row._r.ag, it.agent || "agent"); pt(row._r.body, trunc(stripMdInline(it.text || ""), 140)); });
  if (E.inspShots) {
   const nodeShots = S.lbShots.filter((s) => !who || s.agent === who).slice(-4);
   hid(E.inspShots, !nodeShots.length);
   rec(E.inspShots, nodeShots, (s, i) => `${s.safeUrl}:${i}`, () => {
    const b = mkBtn(doc, "shot-item", "", () => openLightbox(b._s)), img = doc.createElement("img");
    img.className = "shot-thumb"; b.appendChild(img); b._img = img; return b;
   }, (b, s) => { b._s = s; if (b._img.src !== s.safeUrl) b._img.src = s.safeUrl; b._img.alt = str(s.caption || s.agent || "shot"); });
  }
  pt(E.inspSteerTarget, worker ? `Steer @${worker.name} (${host || "local"})` : member ? `Steer @${member.name} (${host || "local"})` : `Steer ${host}`);
 }
 function renderRaw(doRender = true) {
  if (rawCtrl) rawCtrl.update(S.snap || {}, S.prevSnap, { etag: S.etag, render: doRender });
  else if (doRender && E.rawJson) { const t = JSON.stringify(S.snap || {}, null, 2); pt(E.rawJson, t); pt(E.rawMeta, `ETag: ${S.etag || "-"} · ${t.length} bytes`); }
 }
 const applyCompareSplit = (pct) => { const c = Math.max(0, Math.min(100, Number.isFinite(pct) ? pct : 50)); if (E.lbCompareAfter) E.lbCompareAfter.style.clipPath = `inset(0 ${100 - c}% 0 0)`; if (E.lbCompareLine) E.lbCompareLine.style.left = `${c}%`; };
 function renderLightbox() {
  if (!E.lb || E.lb.classList.contains("hidden")) return;
  const shots = S.lbShots; if (!shots.length) { closeLightbox(); return; }
  const idx = Math.max(0, Math.min(shots.length - 1, S.lbIdx)), s = shots[idx], canCmp = shots.length >= 2;
  S.lbIdx = idx; if (!canCmp) S.lbCompare = false;
  pt(E.lbCap, str(s.caption || s.agent || "worker")); hid(E.lbPrev, !canCmp); hid(E.lbNext, !canCmp);
  if (E.lbCompareBtn) { hid(E.lbCompareBtn, !canCmp); tog(E.lbCompareBtn, "is-on", S.lbCompare); pa(E.lbCompareBtn, "aria-pressed", str(S.lbCompare)); }
  if (E.lbSeq) { const ok = bool(s.seq); hid(E.lbSeq, !ok); pt(E.lbSeq, ok ? `Jump #${s.seq}` : ""); E.lbSeq.onclick = ok ? () => { closeLightbox(); jumpToSeq(s.seq); } : null; }
  if (E.lbImg) { hid(E.lbImg, S.lbCompare); if (!S.lbCompare) { E.lbImg.src = s.safeUrl; E.lbImg.alt = str(s.caption || "Fleet screenshot"); } }
  if (E.lbCompareStage) {
   hid(E.lbCompareStage, !S.lbCompare);
   if (S.lbCompare && canCmp) { if (E.lbCompareBefore) E.lbCompareBefore.src = shots[idx > 0 ? idx - 1 : 0].safeUrl; if (E.lbCompareAfter) E.lbCompareAfter.src = shots[idx > 0 ? idx : 1].safeUrl; applyCompareSplit(num(E.lbCompareRange?.value ?? 50)); }
  }
  if (E.lbStrip) {
   hid(E.lbStrip, !canCmp);
   if (canCmp) rec(E.lbStrip, shots, (sh, i) => `${sh.safeUrl}:${i}`, (sh, i) => {
    const b = mkBtn(doc, "lb-strip-btn", "", () => { S.lbIdx = b._i; renderLightbox(); }), img = doc.createElement("img");
    img.src = sh.safeUrl; img.alt = str(sh.caption || `Frame ${i + 1}`); b.appendChild(img); b._i = i; return b;
   }, (b, _sh, i) => { b._i = i; tog(b, "is-on", i === idx); });
  }
 }
 const openLightbox = (v) => { if (!E.lb) return; S.lbIdx = typeof v === "number" ? v : Math.max(0, S.lbShots.findIndex((s) => s.safeUrl === v?.safeUrl)); hid(E.lb, false); renderLightbox(); };
 const closeLightbox = () => { S.lbCompare = false; hid(E.lb, true); };
 function renderAll() {
  const snap = S.snap, hasFleet = bool(snap && ((snap.fleet && matchesCid(snap.fleet)) || arr(snap.fleets).some(matchesCid)));
  hid(E.loading, true); hid(E.empty, hasFleet); hid(E.board, !hasFleet); if (!hasFleet) return;
  rebuildIndexes(snap); renderHeader(); renderOverview(); renderBoard(); renderMembers();
  if (S.tab === "graph") activeTopo()?.update(snap); renderRaw(S.tab === "raw"); if (S.inspectTarget) renderInspector();
 }
 function maybeAutoFollowActive(fleetObj, fleetsArr) {
  if (S.userPinnedFleet || !fleetObj || lo(fleetObj.status) === "active") return false;
  const target = sortFleets(arr(fleetsArr).filter(matchesCid)).find((f) => f && lo(f.status) === "active" && str(f.fleet_id || "") !== str(fleetObj.fleet_id || "")), targetId = str(target?.fleet_id || "");
  if (!targetId || S.autoSwitchedFleetId === targetId) return false;
  S.autoSwitchedFleetId = targetId; resetFleet(targetId);
  showToast(`Switched to active fleet: ${target.title || targetId}`);
  if (!S.destroyed) { if (S.pollingInFlight) S.pendingPoll = true; else pollOnce(); }
  return true;
 }
 function applySnapshot(data) {
  if (!data || typeof data !== "object") return;
  if (data.unchanged === true) { if (S.snap) { S.snap.scope_fallback = data.scope_fallback || ""; if (Array.isArray(data.fleets)) S.snap.fleets = data.fleets; renderHeader(); } setLive("live", "Live"); maybeAutoFollowActive(data.fleet || S.snap?.fleet, data.fleets || S.snap?.fleets); return; }
  const prevSeq = S.lastSeq, oldSnap = S.snap, oldFid = str(oldSnap?.fleet?.fleet_id || ""), newFid = str(data?.fleet?.fleet_id || "");
  const sameDelta = data.delta === true && oldSnap && (!newFid || !oldFid || oldFid === newFid);
  const nextSnap = sameDelta ? { ...oldSnap, ...data, delta: false, unchanged: false, messages: mergeMessages(oldSnap.messages, data.messages) } : { ...data, messages: mergeMessages([], data.messages) };
  S.prevSnap = (oldSnap && oldFid === str(nextSnap?.fleet?.fleet_id || "")) ? oldSnap : null; S.snap = nextSnap;
  if (S.snap.etag) S.etag = str(S.snap.etag); if (S.snap.fleet?.fleet_id) S.fleetId = str(S.snap.fleet.fleet_id);
  const msgs = S.snap.messages || []; S.lastSeq = msgs.length ? num(msgs[msgs.length - 1].seq || 0) : 0;
  if (S.lastSeq > prevSeq && prevSeq > 0) flashLive();
  setLive("live", "Live"); renderAll(); maybeAutoFollowActive(S.snap.fleet, S.snap.fleets);
 }
 async function runAction(payload, btn) {
  if (btn) btn.disabled = true;
  try { const res = await bridge.postJson("/api/action", payload); showToast(`${payload.action} succeeded`); S.etag = ""; await pollOnce(); return res; }
  catch (err) { showToast(`Action failed: ${err?.message || "error"}`); throw err; } finally { if (btn) btn.disabled = false; }
 }
 const nextPollDelayMs = () => (doc?.hidden ? POLL_HIDDEN_MS : (arr(S.snap?.members).some((m) => normState(m) === "working") ? POLL_ACTIVE_MS : POLL_IDLE_MS));
 function schedulePoll() {
  if (!autoPoll || S.destroyed) return;
  if (S.pollTimer) clearTimeout(S.pollTimer);
  const base = nextPollDelayMs();
  S.pollTimer = setTimeout(async () => { await pollOnce(); schedulePoll(); }, S.transportMode === "sse" ? Math.max(base, doc?.hidden ? POLL_HIDDEN_MS : 15000) : base);
 }
 async function pollOnce() {
  if (S.pollingInFlight) { S.pendingPoll = true; return; }
  S.pollingInFlight = true;
  const liveCid = str(bridge?.getConversationId?.() || "").trim();
  if (liveCid !== S.conversationId) switchConv(liveCid);
  const reqCid = S.conversationId, reqFleet = S.fleetId, qs = new URLSearchParams();
  if (reqFleet) qs.set("fleet_id", reqFleet); if (S.etag) qs.set("etag", S.etag); if (S.lastSeq > 0) qs.set("since", str(S.lastSeq));
  qs.set("tail", str(MAX_MESSAGES)); if (reqCid) qs.set("conversation_id", reqCid); if (S.workspaceFilter) qs.set("workspace", S.workspaceFilter);
  const isStale = () => S.destroyed || S.conversationId !== reqCid || S.fleetId !== reqFleet;
  try { const data = await bridge.getJson(`/api/fleet?${qs.toString()}`); if (!isStale()) applySnapshot(data); }
  catch { if (!isStale()) { if (!S.snap) { applySnapshot({ fleet: null, fleets: [], members: [], messages: [] }); setLive("offline", "Offline"); } else setLive("stale", "Reconnecting"); } }
  finally { S.pollingInFlight = false; if (S.pendingPoll && !S.destroyed) { S.pendingPoll = false; pollOnce(); } }
 }
 doc.querySelectorAll(".tab").forEach((b) => on(b, "click", () => switchTab(b.getAttribute("data-tab"))));
 on(E.viewHiveBtn, "click", () => setTopologyView("hive")); on(E.viewGraphBtn, "click", () => setTopologyView("graph"));
 on(E.gSlider, "input", () => activeTopo()?.setReplay?.(num(E.gSlider.value || 0)));
 on(E.gStart, "click", () => activeTopo()?.stepStart?.()); on(E.gBack, "click", () => activeTopo()?.stepBack?.()); on(E.gPlay, "click", () => activeTopo()?.togglePlay?.()); on(E.gFwd, "click", () => activeTopo()?.stepFwd?.()); on(E.gLive, "click", () => activeTopo()?.goLive?.());
 on(E.gExpandAll, "change", () => { if (S.snap) activeTopo()?.update(S.snap); }); on(E.gHideKilled, "change", () => { if (S.snap) activeTopo()?.update(S.snap); });
 on(E.fleetSelect, "change", () => {
  const pickedId = str(E.fleetSelect.value || ""), picked = arr(S.snap?.fleets).find((f) => str(f?.fleet_id || "") === pickedId);
  S.userPinnedFleet = bool(picked && lo(picked.status) !== "active"); S.autoSwitchedFleetId = ""; resetFleet(pickedId); pollOnce();
 });
 on(E.fSearch, "input", () => { S.search = E.fSearch.value; renderBoard(); });
 on(E.fExpandMsgs, "click", () => { S.expandAllMsgs = !S.expandAllMsgs; S.expandedSeqs.clear(); if (S.expandAllMsgs) for (const m of arr(S.snap?.messages)) if (m?.seq != null) setExp(num(m.seq), true); syncCards(); });
 on(E.fFollow, "change", () => { S.follow = bool(E.fFollow.checked); S.unreadAfterSeq = S.follow ? 0 : S.lastSeq; if (S.follow && E.feed) E.feed.scrollTop = E.feed.scrollHeight; hid(E.jumpLatest, S.follow); });
 on(E.feed, "scroll", () => {
  if (!E.feed || E.feed.scrollHeight == null || E.feed.clientHeight == null) return;
  const atB = E.feed.scrollHeight - E.feed.scrollTop - E.feed.clientHeight < 28;
  if (!atB && S.follow) S.unreadAfterSeq = S.lastSeq; if (atB) S.unreadAfterSeq = 0;
  S.follow = atB; if (E.fFollow) E.fFollow.checked = atB; hid(E.jumpLatest, atB);
 });
 on(E.jumpLatest, "click", () => { S.follow = true; S.unreadAfterSeq = 0; if (E.fFollow) E.fFollow.checked = true; if (E.feed) E.feed.scrollTop = E.feed.scrollHeight; hid(E.jumpLatest, true); });
 on(E.mHideKilled, "change", () => { S.hideKilled = bool(E.mHideKilled.checked); renderMembers(); });
 on(E.composer, "submit", async (ev) => {
  ev.preventDefault(); const text = str(E.compIn?.value || "").trim(); if (!text) return; if (E.compSend) E.compSend.disabled = true;
  try { await bridge.postJson("/api/board/post", { fleet_id: S.fleetId, channel: E.compCh?.value || "main", text }); if (E.compIn) E.compIn.value = ""; setSt(E.compSt, "Posted to board"); S.etag = ""; await pollOnce(); }
  catch (err) { setSt(E.compSt, `Post failed: ${err?.message || "error"}`, 1); } finally { if (E.compSend) E.compSend.disabled = false; }
 });
 on(E.inspClose, "click", closeInspector);
 on(E.inspLogsRefresh, "click", () => { if (S.logsOpenFor) loadMemberLogs(S.logsOpenFor); });
 on(E.inspModelForm, "submit", async (ev) => {
  ev.preventDefault(); const ctx = resolveInspectorCtx(), model = str(E.inspModelInput?.value || "").trim(), effort = str(E.inspModelEffort?.value || "").trim();
  if (!ctx?.member || !model) { setSt(E.inspModelStatus, "Enter a model name", 1); return; }
  try { await runAction({ action: "model", fleet_id: S.fleetId, member_name: ctx.member.name, model, effort }, E.inspModelApply); setSt(E.inspModelStatus, `Model switched to ${model}`); }
  catch (err) { setSt(E.inspModelStatus, `Model switch failed: ${err?.message || "error"}`, 1); }
 });
 on(E.inspSteerForm, "submit", async (ev) => {
  ev.preventDefault(); const ctx = resolveInspectorCtx(), message = str(E.inspSteerInput?.value || "").trim(); if (!ctx || !message) return;
  const payload = { action: "steer", fleet_id: S.fleetId, node_alias: ctx.host || "", target_cid: str(ctx.worker?.conversation_id || ctx.member?.conversation_id || ""), member_name: str(ctx.worker?.name || ctx.member?.name || ""), message, dry_run: bool(E.inspSteerDryRun?.checked) };
  if (E.inspSteerSend) E.inspSteerSend.disabled = true;
  try { await bridge.postJson("/api/action", payload); if (E.inspSteerInput) E.inspSteerInput.value = ""; setSt(E.inspSteerStatus, payload.dry_run ? "Dry-run steer validated" : "Steer delivered"); showToast(payload.dry_run ? "Dry-run steer OK" : "Steer sent"); S.etag = ""; await pollOnce(); }
  catch (err) { setSt(E.inspSteerStatus, `Steer failed: ${err?.message || "error"}`, 1); } finally { if (E.inspSteerSend) E.inspSteerSend.disabled = false; }
 });
 if (!rawCtrl) on(E.rawCopy, "click", async () => { await bridge.copyText(JSON.stringify(S.snap || {}, null, 2)); pt(E.rawCopy, "Copied!"); showToast("Copied snapshot JSON"); });
 on(E.themeToggle, "click", () => {
  const cur = bridge?.getTheme ? bridge.getTheme() : (doc?.documentElement?.dataset?.theme === "light" ? "light" : "dark"), next = cur === "light" ? "dark" : "light";
  if (bridge?.setTheme) bridge.setTheme(next, true); else if (doc?.documentElement?.dataset) doc.documentElement.dataset.theme = next;
  syncThemeBtn();
 });
 syncThemeBtn();
 if (E.openExternal) {
  const emb = typeof bridge?.isEmbedded === "function" ? bridge.isEmbedded() : Boolean(win?.parent && win.parent !== win);
  E.openExternal.hidden = !emb; hid(E.openExternal, !emb);
  on(E.openExternal, "click", async () => {
   let u = ""; try { u = str((await bridge?.postJson?.("/api/auth/bootstrap", { fleet_id: S.fleetId, tab: S.tab, workspace: S.workspaceFilter }))?.url || ""); } catch {}
   if (!u) { const b = str(S.snap?.board_url || win?.location?.origin || "").replace(/\/+$/, ""), q = new URLSearchParams(); if (S.fleetId) q.set("fleet_id", S.fleetId); if (S.tab) q.set("tab", S.tab); if (S.workspaceFilter) q.set("workspace", S.workspaceFilter); if (b) u = `${b}/${q.toString() ? `?${q}` : ""}`; }
   if (u) bridge?.openExternal?.(u);
  });
 }
 if (bootTab !== "overview") switchTab(bootTab);
 on(E.lbClose, "click", closeLightbox); on(E.lb, "click", (ev) => { if (ev.target === E.lb) closeLightbox(); });
 on(E.lbPrev, "click", () => { if (S.lbShots.length > 1) { S.lbIdx = (S.lbIdx - 1 + S.lbShots.length) % S.lbShots.length; renderLightbox(); } });
 on(E.lbNext, "click", () => { if (S.lbShots.length > 1) { S.lbIdx = (S.lbIdx + 1) % S.lbShots.length; renderLightbox(); } });
 on(E.lbCompareBtn, "click", () => { if (S.lbShots.length >= 2) { S.lbCompare = !S.lbCompare; renderLightbox(); } });
 on(E.lbCompareRange, "input", () => applyCompareSplit(num(E.lbCompareRange.value || 50)));
 on($("qs-copy-slash"), "click", async () => { await bridge.copyText("/fleet"); showToast("Copied /fleet"); });
 on($("qs-copy-cli"), "click", async () => { await bridge.copyText('agyis fleet start --title "Wave Fleet"'); showToast("Copied CLI command"); });
 on($("empty-retry"), "click", () => pollOnce());
 on(E.wsClear, "click", () => { S.workspaceFilter = ""; hid(E.wsStrip, true); S.etag = ""; pollOnce(); });
 const unsubTheme = bridge?.onThemeChange ? bridge.onThemeChange(syncThemeBtn) : () => {};
 const unsubWs = bridge.onWorkspaceChange((uris) => { S.workspaceFilter = uris[0] || ""; syncWsStrip(); S.etag = ""; pollOnce(); });
 const unsubConv = bridge?.onConversationChange ? bridge.onConversationChange((cid) => { const nextCid = str(cid || "").trim(); if (nextCid === S.conversationId) return; switchConv(nextCid); pollOnce(); }) : () => {};
 const unsubFocus = bridge.onFocusFleet((p) => { if (p.fleetId && p.fleetId !== S.fleetId) { resetFleet(str(p.fleetId)); pollOnce(); } if (p.tab) switchTab(str(p.tab)); if (p.seq) jumpToSeq(num(p.seq)); });
 let eventStream = null;
 const canUseEvents = (autoPoll || options.connectEvents === true) && typeof bridge?.connectEvents === "function";
 const sseDebounceMs = Math.max(SSE_TICK_DEBOUNCE_MS, num(options.sseDebounceMs || 0) || SSE_TICK_DEBOUNCE_MS);
 function scheduleSseTickPoll(evt) {
  flashLive(); if (evt && evt.etag && evt.etag === S.etag) return;
  if (isImmediateSseKind(evt?.kind)) { if (S.sseTickTimer) { clearTimeout(S.sseTickTimer); S.sseTickTimer = null; } pollOnce(); return; }
  if (S.sseTickTimer) clearTimeout(S.sseTickTimer);
  S.sseTickTimer = setTimeout(() => { S.sseTickTimer = null; if (!S.destroyed) pollOnce(); }, sseDebounceMs);
 }
 const stopEvents = () => { if (S.sseTickTimer) { clearTimeout(S.sseTickTimer); S.sseTickTimer = null; } eventStream?.close?.(); eventStream = null; };
 const startEvents = () => { if (canUseEvents && !eventStream && !S.destroyed && !doc?.hidden) eventStream = bridge.connectEvents("/api/events", { onState(mode) { S.transportMode = mode === "sse" ? "sse" : "polling"; if (S.snap) setLive("live", "Live"); if (autoPoll) schedulePoll(); }, onTick: scheduleSseTickPoll }); };
 const onVis = () => { if (doc.hidden) stopEvents(); else { startEvents(); pollOnce().then(schedulePoll); } };
 const onEsc = (ev) => { if (ev?.key !== "Escape") return; if (E.lb && !isHid(E.lb)) closeLightbox(); else if (S.inspectTarget) closeInspector(); };
 const onUnload = () => destroy();
 on(doc, "visibilitychange", onVis); on(win, "keydown", onEsc); on(win, "pagehide", onUnload); on(win, "beforeunload", onUnload);
 startEvents();
 if (autoPoll) pollOnce().then(schedulePoll);
 function destroy() {
  if (S.destroyed) return; S.destroyed = true;
  for (const k of ["pollTimer", "sseTickTimer", "toastTimer", "flashTimer", "copyTimer"]) if (S[k]) clearTimeout(S[k]);
  stopEvents(); hiveCtrl?.destroy?.(); graphCtrl?.destroy?.(); rawCtrl?.destroy?.(); unsubTheme(); unsubWs(); unsubConv(); unsubFocus();
  doc?.removeEventListener?.("visibilitychange", onVis); win?.removeEventListener?.("keydown", onEsc); win?.removeEventListener?.("pagehide", onUnload); win?.removeEventListener?.("beforeunload", onUnload);
 }
 return { state: S, rawCtrl, applySnapshot, pollOnce, switchTab, setTopologyView, jumpToSeq, openInspector, closeInspector, loadMemberLogs, nextPollDelayMs, destroy };
}
return { createFleetBoardApp, deriveOverviewThreads, formatTaskDesc, fmtGpuShort, isImmediateSseKind, sanitizeActivityLabel, stripMdInline, fmtMemberTok, parseTags, buildDoneTracker, isTaskDone, dedupeHarvests, SSE_TICK_DEBOUNCE_MS };
});
