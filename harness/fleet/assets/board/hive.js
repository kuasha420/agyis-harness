// SPDX-License-Identifier: Apache-2.0
// 4-Tier Hierarchical Animated Fleet-of-Swarms Constellation / Hive.

(function (root, factory) {
  const domMod = root.FleetBoardDom || (typeof require === "function" ? require("./dom.js") : null);
  const api = factory(domMod);
  root.FleetBoardHive = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function (domMod) {
"use strict";

const MAX_NODES = 64, MAX_SUB = 32, MAX_EDGES = 256, MAX_SEEN = 512, MAX_MEMO = 24;
const REPLAY_EVEN_MS = 750, ZOOM_MIN = 0.6, ZOOM_MAX = 2.2, ZOOM_LOD = 1.35;
const { RING_META, stateFill, indexNodes, resolveHost, nodeRingId, edgeCurve, peerEdgeLabel, svgEl, add, patchAttr, patchAttrs: pa, patchText: pt, patchClass: pc, normState, fmtTok, isDirectPeerEdge, parseMentions, reconcileList } = domMod;
const arr = (x) => (Array.isArray(x) ? x : []), lo = (v) => String(v || "").toLowerCase();
const levelForPct = (p) => (p == null || !Number.isFinite(p) ? "muted" : p > 88 ? "err" : p >= 70 ? "warn" : "ok");
function classifyRing(m, n) {
  const r = lo(m?.ring || n?.ring), t = lo(m?.transport || m?.mode), rl = lo(m?.role || n?.role), a = lo(m?.node_alias || m?.host_label);
  if (r.startsWith("ring4") || t.startsWith("cloud")) return "ring4";
  return (m?.local === 1 || m?.local === true || n?.is_local === true || rl === "anchor" || rl === "coordinator" || a === "local" || a === "anchor" || r === "ring1" || t === "local") ? "ring1" : "ring3";
}
function filterSubWorkers(allW, showRetired) {
  if (showRetired) return { shown: allW, retired: 0 };
  const live = [], stopped = []; let retired = 0;
  for (const w of allW) { if (w.state === "killed") retired += 1; else if (w.state === "stopped") stopped.push(w); else live.push(w); }
  const sc = Math.min(4, Math.max(0, 8 - live.length));
  return { shown: sc > 0 ? [...live, ...stopped.slice(-sc)] : live.slice(0, 8), retired };
}

function computeTelemetryBars(node) {
  const clamp = (v) => (v != null && Number.isFinite(v) ? Math.max(0, Math.min(100, v)) : null);
  const cpu = clamp(node?.cpu_pct != null ? Number(node.cpu_pct) : (node?.cpu_load != null ? (Number(node.cpu_load) / Math.max(1, Number(node.cpu_cores || 8))) * 100 : null));
  const ram = clamp(node?.ram_used_mb != null && Number(node?.ram_total_mb) > 0 ? (Number(node.ram_used_mb) / Number(node.ram_total_mb)) * 100 : null);
  const gpu = clamp(node?.vram_used_mb != null && Number(node?.vram_total_mb) > 0 ? (Number(node.vram_used_mb) / Number(node.vram_total_mb)) * 100 : (node?.gpu_util_pct != null ? Number(node.gpu_util_pct) : (node?.gpu ? 22 : null)));
  return [
    { key: "cpu", label: "CPU", pct: cpu, level: levelForPct(cpu), text: node?.cpu_load != null ? `${node.cpu_load}` : (cpu != null ? `${Math.round(cpu)}%` : "--") },
    { key: "ram", label: "RAM", pct: ram, level: levelForPct(ram), text: ram != null ? `${Math.round(ram)}%` : "--" },
    { key: "gpu", label: "GPU", pct: gpu, level: levelForPct(gpu), text: node?.gpu ? String(node.gpu).slice(0, 11) : "--" },
  ];
}

function resolveSubSwarm(member, snapSubs) {
  let raw = member?.sub_swarm || member?.metadata?.sub_swarm;
  if (!raw || typeof raw !== "object") {
    const cid = String(member?.conversation_id || ""), nm = String(member?.name || "");
    raw = arr(snapSubs).find((s) => s && ((cid && (s.swarm_id === cid || s.conversation_id === cid)) || (nm && s.member_name === nm))) || null;
  }
  if (!raw || typeof raw !== "object") return null;
  const workers = arr(raw.workers).slice(0, MAX_SUB).map((w) => ({
    name: String(w?.name || "worker"), role: String(w?.role || "worker"), state: normState(w), activity: String(w?.activity || ""),
    steps: Number(w?.steps || 0), waiting_on: w?.waiting_on ? String(w.waiting_on) : "", last_post_seq: Number(w?.last_post_seq || 0),
    conversation_id: String(w?.conversation_id || ""), model: String(w?.model || ""),
  }));
  const total = Math.max(Number(raw.total_count ?? workers.length), workers.length);
  const active = Number(raw.active_count ?? workers.filter((w) => w.state === "working").length), done = workers.filter((w) => w.state === "stopped").length;
  return {
    swarm_id: String(raw.swarm_id || member?.conversation_id || member?.name || "swarm"), title: String(raw.title || ""), head: Number(raw.head || 0),
    active_count: active, total_count: total, done_count: done, progress: total > 0 ? Math.min(1, Math.max(0.05, (done + active * 0.35) / total)) : 0,
    workers, recent_edges: arr(raw.recent_edges).slice(-32), recent_messages: arr(raw.recent_messages).slice(-24), screenshots: arr(raw.screenshots),
  };
}

function classifyPulse(msg, from, to, fromH, toH) {
  const txt = String(msg?.text || ""), k = lo(msg?.kind);
  if (isDirectPeerEdge(msg, from, to)) return "direct_peer";
  if (/\[CROSSTALK-V1\]/i.test(txt) || k === "steer" || k === "crosstalk") return "crosstalk";
  if (k === "stall" || /waiting\s+on\s+@/i.test(txt)) return "waiting_on";
  if (/\[FLEET-WAKE\]/i.test(txt) || arr(msg?.wake_targets).length > 0 || (fromH && toH && fromH !== toH)) return "fleet_wake";
  return "intra_swarm";
}

function hexDotPos(cx, cy, r, idx, total) {
  if (total <= 1) return { x: cx, y: cy };
  const a = (Math.PI / 3) * (idx % 6) - Math.PI / 6, rr = idx < 6 ? r : r * 1.48;
  return { x: cx + Math.cos(a) * rr, y: cy + Math.sin(a) * rr };
}

function computeHiveModel(snapshot, opts = {}) {
  const hideKilled = Boolean(opts.hideKilled), expandAll = Boolean(opts.expandAll), zoom = Number(opts.zoom || 1);
  const focusedPod = String(opts.focusedPod || ""), focusedLead = String(opts.focusedLead || "");
  const prevSubHeads = opts.prevSubHeads instanceof Map ? opts.prevSubHeads : null;
  const { nodesArr, nodeMap, localAnchor } = indexNodes(snapshot?.nodes, MAX_NODES);
  const members = arr(snapshot?.members).filter((m) => m?.name && (!hideKilled || normState(m) !== "killed")).slice(0, MAX_NODES);
  const snapSubs = arr(snapshot?.sub_swarms), rings = new Map(RING_META.map((r) => [r.id, new Map()]));
  for (const m of members) {
    const res = resolveHost(m, nodeMap, localAnchor), node = nodeMap.get(res) || m.hw || null, rId = classifyRing(m, node), hm = rings.get(rId);
    if (!hm.has(res)) hm.set(res, { host: res, ringId: rId, node, members: [] });
    hm.get(res).members.push(m);
  }
  for (const n of nodesArr) {
    if (!n?.alias) continue;
    const al = String(n.alias), rId = nodeRingId(n), hm = rings.get(rId);
    if (hm && !hm.has(al)) hm.set(al, { host: al, ringId: rId, node: n, members: [] });
  }

  const activeRings = RING_META.filter((r) => (rings.get(r.id)?.size || 0) > 0), hasFocus = Boolean(focusedPod || focusedLead), zoomedIn = zoom >= ZOOM_LOD;
  const fSt = lo(snapshot?.fleet?.status || "active"), fleetActive = !["done", "completed", "closed", "archived"].includes(fSt);
  const shouldAutoSub = (m, s) => Boolean(s && s.workers.length > 0 && s.active_count > 0 && (normState(m) === "working" || fleetActive));
  const colGap = 54, padX = 18, padY = 18, nodePos = new Map(), pods = [], ringCols = [];
  let curX = padX, maxH = 260;

  for (const ring of activeRings) {
    const podList = [...rings.get(ring.id).values()];
    const hasAutoSub = podList.some((p) => p.members.some((m) => shouldAutoSub(m, resolveSubSwarm(m, snapSubs))));
    const colW = (hasAutoSub || podList.some((p) => zoomedIn || p.host === focusedPod || p.members.some((m) => String(m.name) === focusedLead))) ? 356 : 296;
    let y = padY + 26;
    for (const cl of podList) {
      const podFocused = Boolean(cl.host === focusedPod || cl.members.some((m) => String(m.name) === focusedLead));
      const showSub = podFocused || zoomedIn, dimmed = hasFocus && !podFocused, bars = computeTelemetryBars(cl.node), reachable = cl.node?.reachable !== false;
      const lat = cl.node?.latency_ms != null ? ` · ${Number(cl.node.latency_ms).toFixed(1)}ms` : "";
      const transportPill = ring.id === "ring1" ? `local${lat}` : ring.id === "ring4" ? "cloud" : `SSH -R${lat}`;
      const leads = []; let leadY = y + 66;
      for (const m of cl.members) {
        const st = normState(m), sub = resolveSubSwarm(m, snapSubs), subExp = Boolean(sub && sub.workers.length > 0 && (showSub || shouldAutoSub(m, sub)));
        const sparked = Boolean(sub && prevSubHeads && prevSubHeads.get(sub.swarm_id) != null && sub.head > prevSubHeads.get(sub.swarm_id));
        const mx = curX + 10, mw = colW - 20;
        const progress = st === "stopped" ? 1 : (sub?.total_count ? sub.progress : (st === "working" ? 0.58 : st === "stalled" ? 0.42 : 0.16));
        const workers = [];
        let leadH = 60;
        if (sub && subExp) {
          const { shown, retired } = filterSubWorkers(sub.workers, podFocused && !hideKilled);
          const pills = retired > 0 ? [...shown, { name: "__retired__", retiredCount: retired, state: "killed", role: "worker", steps: 0, isRetiredBadge: true }] : shown;
          leadH = 74 + Math.max(1, Math.ceil(pills.length / 2)) * 34;
          const pw = Math.floor((mw - 22) / 2);
          pills.forEach((w, i) => { const wx = mx + 8 + (i % 2) * (pw + 6), wy = leadY + 56 + Math.floor(i / 2) * 34; workers.push({ ...w, x: wx, y: wy, w: pw, h: 28, cx: wx + pw / 2, cy: wy + 14 }); });
        } else if (sub && sub.workers.length) {
          const dots = [...sub.workers.filter((w) => w.state !== "killed"), ...sub.workers.filter((w) => w.state === "killed")].slice(0, 8);
          dots.forEach((w, i) => { const p = hexDotPos(mx + mw - 38, leadY + 30, 15, i, dots.length); workers.push({ ...w, x: p.x - 4, y: p.y - 4, w: 8, h: 8, cx: p.x, cy: p.y }); });
        }
        const item = {
          name: String(m.name), host: cl.host, role: String(m.role || "worker"), state: st, activity: String(m.activity || ""),
          steps: Number(m.steps || 0), tokens_used: Number(m.tokens_used || 0), conversation_id: String(m.conversation_id || ""),
          local: m.local === 1 || m.local === true, waiting_on: m.waiting_on ? String(m.waiting_on) : "",
          progress, sub_swarm: sub, subExpanded: subExp, sparked, workers, x: mx, y: leadY, w: mw, h: leadH, cx: mx + mw / 2, cy: leadY + 30, raw: m,
        };
        leads.push(item); nodePos.set(item.name, item); leadY += leadH + 10;
      }
      const podH = Math.max(106, leads.length ? leadY - y + 4 : 106);
      const working = leads.some((l) => l.state === "working" || (l.sub_swarm?.workers?.length ? l.sub_swarm.workers.some((w) => w.state === "working") : (l.sub_swarm?.active_count || 0) > 0));
      pods.push({ ringId: ring.id, host: cl.host, node: cl.node, reachable, working, transportPill, bars, focused: podFocused, dimmed, showDetailedSub: showSub, x: curX, y, w: colW, h: podH, leads });
      y += podH + 16;
    }
    ringCols.push({ ...ring, x: curX, w: colW }); if (y + 18 > maxH) maxH = y + 18; curX += colW + colGap;
  }

  let width = Math.max(360, curX - colGap + padX);
  const allMsgs = arr(snapshot?.messages);
  const limit = Number.isInteger(opts.replayIdx) ? Math.max(0, Math.min(allMsgs.length, opts.replayIdx)) : allMsgs.length;
  const slice = allMsgs.slice(0, limit), edgeMap = new Map(), broadcastCounts = new Map(), allNames = [...nodePos.keys()];
  let latestEdgeKey = "", latestSeq = 0;

  for (let i = 0; i < slice.length; i++) {
    const msg = slice[i], from = String(msg?.agent || ""), fromNode = nodePos.get(from); if (!fromNode) continue;
    const parsed = parseMentions(msg); if (parsed.all) broadcastCounts.set(from, (broadcastCounts.get(from) || 0) + 1);
    const mentionList = [...parsed.names, ...arr(msg?.peer_targets).map((x) => String(x || ""))];
    const explicit = new Set(mentionList.filter((t) => t && t !== from && nodePos.has(t)));
    const targets = new Set(explicit), viaAll = Boolean(parsed.all && expandAll);
    if (viaAll) for (const n of allNames) if (n !== from) targets.add(n);
    const isLatest = i === slice.length - 1, seqNum = Number(msg?.seq || i + 1);
    const latMs = msg?.relay_latency_ms != null && Number.isFinite(Number(msg.relay_latency_ms)) ? Number(msg.relay_latency_ms) : null;
    for (const to of targets) {
      const key = `${from}->${to}`; if (!edgeMap.has(key) && edgeMap.size >= MAX_EDGES) continue;
      const fromAll = Boolean(viaAll && !explicit.has(to));
      const pulseKind = fromAll ? "broadcast" : classifyPulse(msg, from, to, fromNode.host, nodePos.get(to)?.host);
      const cur = edgeMap.get(key) || { key, from, to, count: 0, viaAll: false, active: false, pulseKind, lastSeq: 0, relayLatencyMs: null };
      cur.count += 1; if (fromAll) cur.viaAll = true; cur.pulseKind = pulseKind; cur.lastSeq = seqNum;
      if (latMs != null && pulseKind === "direct_peer") cur.relayLatencyMs = latMs;
      if (isLatest) { cur.active = true; if (!latestEdgeKey || pulseKind === "direct_peer" || edgeMap.get(latestEdgeKey)?.pulseKind !== "direct_peer") latestEdgeKey = key; latestSeq = seqNum; }
      edgeMap.set(key, cur);
    }
  }
  for (const lead of nodePos.values()) {
    if (lead.waiting_on && lead.waiting_on !== lead.name && nodePos.has(lead.waiting_on)) {
      const key = `${lead.name}->${lead.waiting_on}:wait`;
      if (!edgeMap.has(key) && edgeMap.size < MAX_EDGES) edgeMap.set(key, { key, from: lead.name, to: lead.waiting_on, count: 1, viaAll: false, active: false, pulseKind: "waiting_on", lastSeq: 0, relayLatencyMs: null });
    }
  }
  const edges = [...edgeMap.values()];
  if (edges.some((e) => e.pulseKind === "direct_peer" && nodePos.get(e.from)?.cx === nodePos.get(e.to)?.cx)) width += 82;
  return { width, height: maxH, rings: ringCols, pods, nodePos, edges, broadcastCounts, latestEdgeKey, latestSeq, activeMsg: limit > 0 ? slice[limit - 1] : null, totalMessages: allMsgs.length, shownMessages: limit, zoomedIn };
}

const edgePathD = (a, b, isPeer) => edgeCurve(a, b, isPeer, isPeer ? 54 : 38, 72, 18);
const strokeFor = (k, a) => (k === "direct_peer" ? "var(--fb-peer)" : k === "crosstalk" ? "var(--fb-pri)" : k === "waiting_on" ? "var(--fb-warn)" : k === "fleet_wake" ? (a ? "var(--fb-pri)" : "var(--fb-info)") : (a ? "var(--fb-pri)" : "var(--fb-mfg)"));
const markerFor = (k, a) => (k === "direct_peer" ? "url(#hive-arr-peer)" : k === "crosstalk" ? "url(#hive-arr-pri)" : k === "waiting_on" ? "url(#hive-arr-warn)" : k === "fleet_wake" ? (a ? "url(#hive-arr-pri)" : "url(#hive-arr-info)") : (a ? "url(#hive-arr-pri)" : "url(#hive-arr-muted)"));

function createHiveController(elements, callbacks = {}) {
  let snapshot = null, live = true, replayIdx = 0, playing = false, playTimer = null;
  let paceMode = "even", speed = 1, zoom = 1, panX = 0, panY = 0, focusedPod = "", focusedLead = "", selectedKey = "", lastAnimatedSeq = 0;
  let dragging = false, dragStart = { x: 0, y: 0, panX: 0, panY: 0 };
  const seenSeqs = new Set(), prevSubHeads = new Map(), layoutMemo = new Map();
  const doc = elements.doc || elements.svg?.ownerDocument || globalThis.document;
  const se = (t, a, x) => svgEl(doc, t, a, x);

  const recSeen = (s) => { seenSeqs.add(s); while (seenSeqs.size > MAX_SEEN) seenSeqs.delete(seenSeqs.values().next().value); };
  const applyTransform = () => {
    if (elements.viewport) elements.viewport.style.transform = `translate3d(${Math.round(panX)}px,${Math.round(panY)}px,0) scale(${zoom.toFixed(2)})`;
    pt(elements.zoomPct, `${Math.round(zoom * 100)}%`);
    elements.unfocusBtn?.classList.toggle("hidden", !focusedPod && !focusedLead);
  };
  const stopPlay = () => { playing = false; if (playTimer !== null) { clearTimeout(playTimer); playTimer = null; } pt(elements.playBtn, "Play"); };
  function stepDelayMs(idx) {
    const msgs = arr(snapshot?.messages);
    if (paceMode === "real" && idx > 0 && idx < msgs.length) {
      const t0 = Number(msgs[idx - 1]?.ts || Date.parse(String(msgs[idx - 1]?.created_at || "")));
      const t1 = Number(msgs[idx]?.ts || Date.parse(String(msgs[idx]?.created_at || "")));
      if (Number.isFinite(t0) && Number.isFinite(t1) && t1 > t0) return Math.max(120, Math.round(Math.max(250, Math.min(4000, ((t1 - t0) / 60000) * 1000)) / speed));
    }
    return Math.max(120, Math.round(REPLAY_EVEN_MS / speed));
  }

  function ensureLayers() {
    const svg = elements.svg; if (!svg) return null; if (svg._hl) return svg._hl;
    const defs = se("defs");
    for (const [id, fill] of [["hive-arr-pri", "var(--fb-pri)"], ["hive-arr-info", "var(--fb-info)"], ["hive-arr-warn", "var(--fb-warn)"], ["hive-arr-peer", "var(--fb-peer)"], ["hive-arr-muted", "var(--fb-mfg)"]]) {
      add(defs, add(se("marker", { id, viewBox: "0 0 10 10", refX: "8", refY: "5", markerWidth: "6", markerHeight: "6", orient: "auto-start-reverse" }), se("path", { d: "M 0 1 L 10 5 L 0 9 z", fill })));
    }
    const layers = { ringsG: se("g", { "data-layer": "rings" }), podsG: se("g", { "data-layer": "pods" }), edgesG: se("g", { "data-layer": "edges" }), edgeLabelsG: se("g", { "data-layer": "edge-labels" }), packetsG: se("g", { "data-layer": "packets" }) };
    add(svg, defs, layers.ringsG, layers.podsG, layers.edgesG, layers.edgeLabelsG, layers.packetsG); svg._hl = layers; return layers;
  }

  function renderShimmerStrip(model) {
    const strip = elements.shimmerStrip; if (!strip) return;
    const items = [];
    for (const p of model.pods) for (const l of p.leads) {
      if (l.state === "working") items.push({ key: `lead:${l.name}`, label: l.name, text: l.activity || "Working...", host: p.host, kind: "lead", lead: l, pod: p });
      for (const w of l.sub_swarm?.workers || []) if (w.state === "working") items.push({ key: `sub:${l.name}:${w.name}`, label: `${l.name}/${w.name}`, text: w.activity || "Active step...", host: p.host, kind: "subworker", worker: w, lead: l, pod: p });
    }
    strip.classList.toggle("hidden", !items.length);
    reconcileList(strip, items.slice(0, 6), (it) => it.key, (it) => {
      const chip = domMod.mk(doc, "button", "hive-shimmer-chip"), who = domMod.mk(doc, "span", "hive-shimmer-who", it.label), shim = domMod.createShimmerText(doc, it.text);
      chip.type = "button"; add(chip, domMod.mk(doc, "span", "dot dot-working"), who, shim); chip._r = { who, shim, item: it };
      chip.addEventListener("click", () => { const c = chip._r.item; callbacks.onInspect?.(c.kind === "subworker" ? { kind: "subworker", host: c.host, node: c.pod.node, member: c.lead.raw, worker: c.worker, subSwarm: c.lead.sub_swarm } : { kind: "lead", host: c.host, node: c.pod.node, member: c.lead.raw, subSwarm: c.lead.sub_swarm }); });
      return chip;
    }, (chip, it) => { chip._r.item = it; pt(chip._r.who, it.label); domMod.updateShimmerText(chip._r.shim, it.text, true); });
  }

  function createPod(pod) {
    const g = se("g", { class: "hive-pod", "data-pod": pod.host }), bg = se("rect", { class: "hive-pod-bg", rx: "10" }), glow = se("rect", { class: "hive-pod-glow", rx: "10", fill: "none" });
    const ping = se("circle", { class: "hive-pod-ping", r: "4.5", fill: "none" });
    const dot = se("circle", { class: "hive-pod-dot", r: "4.5" }), title = se("text", { class: "hive-pod-title", "font-size": "12", "font-weight": "600" }), tr = se("text", { class: "hive-pod-tr", "font-size": "10", "text-anchor": "end" });
    const hdr = add(se("g", { class: "hive-pod-hdr", cursor: "pointer" }), ping, dot, title, tr);
    hdr.addEventListener?.("click", (ev) => { ev?.stopPropagation?.(); const c = g._p; focusedLead = ""; focusedPod = focusedPod === c.host ? "" : c.host; selectedKey = `pod:${c.host}`; render(); callbacks.onInspect?.({ kind: "pod", host: c.host, node: c.node, members: c.leads.map((l) => l.raw) }); });
    const barsG = se("g", { class: "hive-hw-bars" }), bars = [];
    for (let i = 0; i < 3; i++) {
      const lbl = se("text", { class: "hw-lbl", "font-size": "9.5" }), bgB = se("rect", { class: "hw-track", rx: "2", height: "4" }), fgB = se("rect", { class: "hw-fill", rx: "2", height: "4" });
      add(barsG, lbl, bgB, fgB); bars.push({ lbl, bgB, fgB });
    }
    const recRect = se("rect", { rx: "4", height: "18", width: "54" }), recTxt = se("text", { "font-size": "10", "font-weight": "600", "text-anchor": "middle" }, "Recover");
    const recG = add(se("g", { class: "hive-recover-btn hidden", "data-action": "recover", cursor: "pointer" }), recRect, recTxt);
    recG.addEventListener?.("click", (ev) => { ev?.stopPropagation?.(); callbacks.onRecoverNode?.(g._p.host); });
    const idle = se("text", { class: "hive-idle-txt", "font-size": "11" }, "Idle device pod"), leadsG = se("g", { "data-layer": "leads" });
    add(g, bg, glow, hdr, barsG, recG, idle, leadsG); g._r = { bg, glow, ping, dot, title, tr, bars, recG, recRect, recTxt, idle, leadsG }; g._p = pod; return g;
  }

  function updatePod(g, pod, bCounts) {
    g._p = pod; const r = g._r;
    pc(g, `hive-pod${pod.working ? " is-working is-live-work" : ""}${pod.focused ? " is-focused" : ""}${pod.dimmed ? " is-dimmed" : ""}${!pod.reachable ? " is-offline" : ""}`);
    patchAttr(g, "data-pod", pod.host); pa(r.bg, { x: pod.x, y: pod.y, width: pod.w, height: pod.h }); pa(r.glow, { x: pod.x, y: pod.y, width: pod.w, height: pod.h });
    pa(r.ping, { cx: pod.x + 15, cy: pod.y + 18 }); pc(r.ping, `hive-pod-ping${pod.working ? " is-working" : ""}`);
    pa(r.dot, { cx: pod.x + 15, cy: pod.y + 18, fill: pod.reachable ? "var(--fb-ok)" : "var(--fb-err)" });
    pa(r.title, { x: pod.x + 26, y: pod.y + 22 }); pt(r.title, pod.host);
    pa(r.tr, { x: pod.x + pod.w - (pod.reachable ? 12 : 70), y: pod.y + 21 }); pt(r.tr, pod.transportPill);
    const bw = Math.floor((pod.w - 32) / 3);
    pod.bars.forEach((b, i) => {
      const bx = pod.x + 10 + i * (bw + 6), by = pod.y + 44, ref = r.bars[i];
      pa(ref.lbl, { x: bx, y: by - 4 }); pt(ref.lbl, `${b.label} ${b.text}`);
      pa(ref.bgB, { x: bx, y: by, width: bw }); pa(ref.fgB, { x: bx, y: by, width: b.pct != null ? Math.max(3, Math.round((b.pct / 100) * bw)) : 0 });
      pc(ref.fgB, `hw-fill hw-${b.level}`);
    });
    r.recG.classList?.toggle("hidden", pod.reachable);
    if (!pod.reachable) { pa(r.recRect, { x: pod.x + pod.w - 64, y: pod.y + 9 }); pa(r.recTxt, { x: pod.x + pod.w - 37, y: pod.y + 21 }); }
    r.idle.classList?.toggle("hidden", pod.leads.length > 0); if (!pod.leads.length) pa(r.idle, { x: pod.x + 14, y: pod.y + 78 });
    reconcileList(r.leadsG, pod.leads, (l) => l.name, (l) => createLead(l, pod), (n, l) => updateLead(n, l, pod, bCounts));
  }

  function createLead(lead, pod) {
    const g = se("g", { class: "hive-lead", "data-member": lead.name, cursor: "pointer" });
    const rect = se("rect", { class: "hive-lead-bg", rx: "7" }), halo = se("circle", { class: "hive-halo", r: "15", fill: "none" });
    const sweep = se("circle", { class: "hive-sweep", r: "13", fill: "none", "stroke-dasharray": "9 6" });
    const rBg = se("circle", { class: "hive-ring-bg", r: "11", fill: "none" }), rFg = se("circle", { class: "hive-ring-fg", r: "11", fill: "none", pathLength: "1" });
    const core = se("circle", { class: "hive-lead-core", r: "5" }), nm = se("text", { class: "hive-lead-name", "font-size": "11.5", "font-weight": "600" });
    const mt = se("text", { class: "hive-lead-meta", "font-size": "10" }), act = se("text", { class: "hive-lead-act", "font-size": "10" });
    const allB = se("text", { class: "hive-all-badge hidden", "font-size": "9.5", "text-anchor": "end" }), subG = se("g", { "data-layer": "subswarm" });
    add(g, rect, halo, sweep, rBg, rFg, core, nm, mt, act, allB, subG);
    g.addEventListener?.("click", (ev) => { ev?.stopPropagation?.(); const c = g._l, p = g._p; focusedPod = p.host; focusedLead = focusedLead === c.name ? "" : c.name; selectedKey = `lead:${c.name}`; render(); callbacks.onInspect?.({ kind: "lead", host: p.host, node: p.node, member: c.raw, subSwarm: c.sub_swarm }); });
    g._r = { rect, halo, sweep, rBg, rFg, core, nm, mt, act, allB, subG }; g._l = lead; g._p = pod; return g;
  }

  function updateLead(g, lead, pod, bCounts) {
    g._l = lead; g._p = pod; const r = g._r, cx = lead.x + 22, cy = lead.y + 28, fill = stateFill(lead.state);
    pc(g, `hive-lead hive-state-${lead.state}${selectedKey === `lead:${lead.name}` ? " is-selected" : ""}`);
    patchAttr(g, "data-member", lead.name); pa(r.rect, { x: lead.x, y: lead.y, width: lead.w, height: lead.h });
    pa(r.halo, { cx, cy }); pc(r.halo, `hive-halo hive-halo-${lead.state}`); pa(r.sweep, { cx, cy }); pc(r.sweep, `hive-sweep${lead.state === "working" ? " is-working" : ""}`); pa(r.rBg, { cx, cy });
    pa(r.rFg, { cx, cy, stroke: fill, "stroke-dasharray": `${lead.progress.toFixed(2)} 1` }); pa(r.core, { cx, cy, fill });
    pa(r.nm, { x: lead.x + 42, y: lead.y + 20 }); pt(r.nm, lead.name.slice(0, 22));
    pa(r.mt, { x: lead.x + 42, y: lead.y + 34 }); pt(r.mt, `${lead.role} · ${lead.steps}s · ${fmtTok(lead.tokens_used)}`);
    pa(r.act, { x: lead.x + 42, y: lead.y + 48 }); pt(r.act, (lead.activity || lead.state).slice(0, lead.sub_swarm && !lead.subExpanded ? 20 : 34));
    const ac = (bCounts && bCounts.get(lead.name)) || 0; r.allB.classList?.toggle("hidden", ac <= 0);
    if (ac > 0) { pa(r.allB, { x: lead.x + lead.w - (lead.sub_swarm && !lead.subExpanded ? 74 : 10), y: lead.y + 18 }); pt(r.allB, `@all ${ac}`); }
    renderSubSwarm(r.subG, lead, pod);
  }

  function renderSubSwarm(subG, lead, pod) {
    const sub = lead.sub_swarm;
    if (!sub || (!sub.workers.length && !sub.total_count)) { reconcileList(subG, [], () => "", () => null, () => {}); return; }
    if (!lead.subExpanded) {
      const hx = lead.x + lead.w - 38, hy = lead.y + 30;
      reconcileList(subG, [{ k: `m:${sub.swarm_id}` }], (it) => it.k, () => {
        const aBg = se("circle", { class: "hive-sub-arc-bg", r: "20", fill: "none" }), aFg = se("circle", { class: "hive-sub-arc-fg", r: "20", fill: "none", pathLength: "1" });
        const dG = se("g", { "data-layer": "subdots" }), cnt = se("text", { class: "hive-sub-cnt", "font-size": "9.5", "font-weight": "600", "text-anchor": "middle" });
        const mg = add(se("g", { class: "hive-sub-macro", "data-subswarm": sub.swarm_id }), aBg, aFg, dG, cnt); mg._r = { aBg, aFg, dG, cnt }; return mg;
      }, (mg) => {
        const mr = mg._r; pc(mg, `hive-sub-macro${lead.sparked ? " is-spark" : ""}`); patchAttr(mg, "data-subswarm", sub.swarm_id);
        pa(mr.aBg, { cx: hx, cy: hy }); pa(mr.aFg, { cx: hx, cy: hy, "stroke-dasharray": `${sub.progress.toFixed(2)} 1` });
        pa(mr.cnt, { x: hx, y: hy + 3 }); pt(mr.cnt, `${sub.active_count}/${sub.total_count}`);
        reconcileList(mr.dG, lead.workers, (w) => w.name, (w) => {
          const d = se("circle", { class: "hive-sub-dot", r: "3.6", "data-subworker": w.name, "data-lead": lead.name, cursor: "pointer" });
          d.addEventListener?.("click", (ev) => { ev?.stopPropagation?.(); selectedKey = `sub:${lead.name}:${d._w.name}`; callbacks.onInspect?.({ kind: "subworker", host: pod.host, node: pod.node, member: lead.raw, worker: d._w, subSwarm: sub }); });
          d._w = w; return d;
        }, (d, w) => { d._w = w; pa(d, { cx: w.cx.toFixed(1), cy: w.cy.toFixed(1), fill: stateFill(w.state) }); });
      });
      return;
    }
    reconcileList(subG, [{ k: `e:${sub.swarm_id}` }], (it) => it.k, () => {
      const eG = se("g", { "data-layer": "subedges" }), pG = se("g", { "data-layer": "subpills" });
      const eg = add(se("g", { class: "hive-sub-expanded", "data-subswarm": sub.swarm_id }), eG, pG); eg._r = { eG, pG }; return eg;
    }, (eg) => {
      const er = eg._r, pos = new Map(lead.workers.filter((w) => !w.isRetiredBadge).map((w) => [w.name, w])); patchAttr(eg, "data-subswarm", sub.swarm_id);
      reconcileList(er.pG, lead.workers, (w) => w.name, (w) => {
        const bg = se("rect", { class: "hive-wp-bg", rx: "5" }), wp = se("circle", { class: "hive-wp-ping", r: "3.5", fill: "none" }), sd = se("circle", { class: "hive-wp-dot", r: "3.5" }), nm = se("text", { class: "hive-wp-name", "font-size": "10", "font-weight": "600" }), stp = se("text", { class: "hive-wp-steps", "font-size": "9", "text-anchor": "end" });
        const pg = add(se("g", w.isRetiredBadge ? { class: "hive-worker-pill hive-retired-pill", "data-retired-badge": "1", "data-lead": lead.name, "data-pod": pod.host, cursor: "pointer" } : { class: "hive-worker-pill", "data-subworker": w.name, "data-lead": lead.name, "data-pod": pod.host, cursor: "pointer" }), bg, wp, sd, nm, stp);
        pg.addEventListener?.("click", (ev) => {
          ev?.stopPropagation?.();
          if (pg._w.isRetiredBadge) { focusedPod = pg._p.host; focusedLead = ""; render(); return; }
          selectedKey = `sub:${pg._l.name}:${pg._w.name}`; render(); callbacks.onInspect?.({ kind: "subworker", host: pg._p.host, node: pg._p.node, member: pg._l.raw, worker: pg._w, subSwarm: pg._s });
        });
        pg._r = { bg, wp, sd, nm, stp }; pg._w = w; pg._p = pod; pg._l = lead; pg._s = sub; return pg;
      }, (pg, w) => {
        pg._w = w; pg._p = pod; pg._l = lead; pg._s = sub; const pr = pg._r;
        pa(pr.bg, { x: w.x, y: w.y, width: w.w, height: w.h }); pa(pr.wp, { cx: w.x + 10, cy: w.cy });
        pa(pr.sd, { cx: w.x + 10, cy: w.cy, fill: w.isRetiredBadge ? "var(--fb-mfg)" : stateFill(w.state) });
        pa(pr.nm, { x: w.x + 19, y: w.cy + 3 }); pa(pr.stp, { x: w.x + w.w - 6, y: w.cy + 3 });
        if (w.isRetiredBadge) {
          pc(pg, "hive-worker-pill hive-retired-pill"); patchAttr(pg, "data-retired-count", String(w.retiredCount));
          pc(pr.wp, "hive-wp-ping"); pt(pr.nm, `+${w.retiredCount} retired`); pt(pr.stp, ""); return;
        }
        pc(pg, `hive-worker-pill hive-state-${w.state}${selectedKey === `sub:${lead.name}:${w.name}` ? " is-selected" : ""}`);
        pc(pr.wp, `hive-wp-ping${w.state === "working" ? " is-working" : ""}`);
        const rTag = (w.role && w.role !== "worker" && !lo(w.name).startsWith(lo(w.role).slice(0, 4))) ? `·${w.role.slice(0, 4)}` : "";
        pt(pr.nm, `${w.name.slice(0, 12)}${rTag}`); pt(pr.stp, `${w.steps}s`);
      });
      const subE = arr(sub.recent_edges).filter((e) => e?.from && e?.to && e.from !== e.to && pos.has(e.from) && pos.has(e.to)).slice(-12);
      reconcileList(er.eG, subE, (e, i) => `${e.from}->${e.to}:${e.seq || i}`, (e) => se("path", { class: "hive-sub-edge", "data-sub-edge": `${e.from}->${e.to}`, fill: "none" }), (p, e) => {
        const a = pos.get(e.from), b = pos.get(e.to);
        patchAttr(p, "d", `M ${a.cx} ${a.cy} Q ${(a.cx + b.cx) / 2} ${Math.min(a.cy, b.cy) - 10}, ${b.cx} ${b.cy}`);
        pc(p, `hive-sub-edge${e.kind === "waiting_on" ? " hive-edge-wait" : ""}`);
      });
    });
  }

  function renderEdges(layers, model) {
    const geomMap = new Map(), valid = model.edges.filter((e) => model.nodePos.has(e.from) && model.nodePos.has(e.to));
    const peerLabels = [];
    reconcileList(layers.edgesG, valid, (e) => e.key, (e) => se("path", { class: "hive-edge", "data-edge": `${e.from}->${e.to}`, fill: "none" }), (p, e) => {
      const isPeer = e.pulseKind === "direct_peer", isW = e.pulseKind === "waiting_on", isWake = e.pulseKind === "fleet_wake", isXt = e.pulseKind === "crosstalk";
      const gm = edgePathD(model.nodePos.get(e.from), model.nodePos.get(e.to), isPeer); geomMap.set(e.key, gm);
      const dash = (isW || isPeer || e.active) ? "6 4" : isWake ? "7 3" : isXt ? "8 2" : (e.viaAll ? "4 3" : null);
      pa(p, { d: gm.d, "data-edge": `${e.from}->${e.to}`, "data-pulse-kind": e.pulseKind, stroke: strokeFor(e.pulseKind, e.active), "stroke-width": Math.min(4.2, (isPeer ? 2.1 : 1.4) + e.count * 0.45).toFixed(1), "stroke-opacity": (e.active || isPeer) ? "0.95" : "0.68", "stroke-dasharray": dash, "marker-end": markerFor(e.pulseKind, e.active) });
      pc(p, `hive-edge hive-edge-${e.pulseKind}${e.active ? " is-active" : ""}${isW ? " hive-edge-wait" : ""}`);
      if (isPeer) peerLabels.push({ key: e.key, edge: `${e.from}->${e.to}`, mx: gm.mx, my: gm.my, text: peerEdgeLabel(e) });
    });
    reconcileList(layers.edgeLabelsG, peerLabels, (l) => l.key, (l) => {
      const bg = se("rect", { class: "hive-peer-pill-bg", rx: "8.5", height: "17" }), txt = se("text", { class: "hive-peer-pill-txt", "font-size": "9.5", "text-anchor": "middle" });
      const lg = add(se("g", { class: "hive-peer-pill", "data-peer-edge": l.edge }), bg, txt); lg._r = { bg, txt }; return lg;
    }, (lg, l) => {
      const w = Math.max(58, Math.round(l.text.length * 6.2 + 12));
      patchAttr(lg, "data-peer-edge", l.edge); pa(lg._r.bg, { x: (l.mx - w / 2).toFixed(1), y: (l.my - 8.5).toFixed(1), width: w });
      pa(lg._r.txt, { x: l.mx.toFixed(1), y: (l.my + 3).toFixed(1) }); pt(lg._r.txt, l.text);
    });
    const actE = valid.find((e) => e.key === model.latestEdgeKey), pkts = [];
    if (actE && model.latestSeq > 0 && geomMap.has(actE.key)) {
      const gm = geomMap.get(actE.key), fresh = model.latestSeq > lastAnimatedSeq && !seenSeqs.has(model.latestSeq);
      if (fresh) { lastAnimatedSeq = model.latestSeq; recSeen(model.latestSeq); }
      pkts.push({ key: `p:${model.latestSeq}:${actE.key}`, seq: model.latestSeq, gm, kind: actE.pulseKind, fresh, echo: false });
      if (actE.pulseKind === "crosstalk" || actE.pulseKind === "direct_peer") pkts.push({ key: `pe:${model.latestSeq}:${actE.key}`, seq: model.latestSeq, gm, kind: actE.pulseKind, fresh, echo: true });
    }
    reconcileList(layers.packetsG, pkts, (p) => p.key, (p) => {
      const c = se("circle", { class: p.echo ? "hive-packet hive-packet-echo" : "hive-packet", r: p.echo ? "3.4" : "4.5", fill: strokeFor(p.kind, true), "data-packet-seq": String(p.seq), "data-pulse-kind": p.kind });
      if (p.fresh) { const a = se("animateMotion", { dur: p.echo ? "1.02s" : "0.74s", begin: "indefinite", fill: "freeze", path: p.gm.d }); c.appendChild(a); c._anim = a; c._go = false; }
      else pa(c, { cx: p.gm.x2, cy: p.gm.y2 });
      return c;
    }, (c, p, _i, isNew) => {
      patchAttr(c, "fill", strokeFor(p.kind, true));
      if (isNew && c._anim && !c._go) { c._go = true; try { c._anim.beginElement?.(); } catch {} } else if (!c._anim) pa(c, { cx: p.gm.x2, cy: p.gm.y2 });
    });
  }

  function render() {
    if (!snapshot || !elements.svg) return null;
    const total = arr(snapshot.messages).length; replayIdx = live ? total : Math.max(0, Math.min(total, replayIdx));
    if (elements.slider) { elements.slider.max = String(total); elements.slider.value = String(replayIdx); }
    if (elements.liveBtn) { elements.liveBtn.classList.toggle("is-on", live); elements.liveBtn.setAttribute("aria-pressed", String(live)); }
    const model = computeHiveModel(snapshot, { replayIdx, expandAll: Boolean(elements.expandAll?.checked), hideKilled: Boolean(elements.hideKilled?.checked), zoom, focusedPod, focusedLead, prevSubHeads });
    const lk = `${model.rings.map((r) => r.id).join(",")}|${model.pods.map((p) => `${p.ringId}:${p.host}:${p.leads.length}:${p.showDetailedSub ? 1 : 0}`).join(";")}`;
    if (!layoutMemo.has(lk)) { layoutMemo.set(lk, { w: model.width, h: model.height }); while (layoutMemo.size > MAX_MEMO) layoutMemo.delete(layoutMemo.keys().next().value); }
    const layers = ensureLayers(); patchAttr(elements.svg, "viewBox", `0 0 ${model.width} ${model.height}`);
    reconcileList(layers.ringsG, model.rings, (r) => r.id, (r) => se("text", { class: "hive-ring-lbl", "font-size": "11", "font-weight": "600" }, r.label), (n, r) => { pa(n, { x: r.x + 2, y: 22, fill: r.accent }); pt(n, r.label); });
    reconcileList(layers.podsG, model.pods, (p) => `${p.ringId}:${p.host}`, (p) => createPod(p), (n, p) => updatePod(n, p, model.broadcastCounts));
    renderEdges(layers, model); renderShimmerStrip(model); applyTransform();
    for (const pod of model.pods) for (const l of pod.leads) if (l.sub_swarm) { prevSubHeads.set(l.sub_swarm.swarm_id, l.sub_swarm.head); while (prevSubHeads.size > MAX_NODES) prevSubHeads.delete(prevSubHeads.keys().next().value); }
    if (elements.replayLabel) {
      const subT = model.pods.reduce((a, p) => a + p.leads.reduce((s, l) => s + (l.sub_swarm?.total_count || 0), 0), 0);
      const sfx = subT > 0 ? ` · ${subT} sub-workers` : "";
      pt(elements.replayLabel, !total ? `Live · ${model.pods.length} pods${sfx}` : live ? `Live · ${total} posts · ${model.edges.length} links${sfx}` : `Replay ${replayIdx}/${total} (${paceMode} ${speed}x)`);
    }
    if (elements.caption) {
      const act = model.activeMsg;
      if (!act || (live && !total)) elements.caption.classList.add("hidden");
      else {
        elements.caption.classList.remove("hidden");
        if (!elements.caption._r) {
          const btn = doc.createElement("button"); btn.type = "button"; btn.className = "seq-pill";
          const txt = doc.createElement("span"); btn.addEventListener("click", () => { const s = Number(btn.getAttribute("data-seq") || 0); if (s) callbacks.onJumpSeq?.(s); });
          add(elements.caption, btn, txt); elements.caption._r = { btn, txt };
        }
        patchAttr(elements.caption._r.btn, "data-seq", String(act.seq ?? replayIdx));
        pt(elements.caption._r.btn, `#${act.seq ?? replayIdx}`);
        pt(elements.caption._r.txt, ` ${act.agent || "agent"}: ${String(act.text || "").replace(/\s+/g, " ").slice(0, 140)}`);
      }
    }
    return model;
  }

  const setZoom = (n) => { zoom = Math.max(ZOOM_MIN, Math.min(ZOOM_MAX, Math.round(n * 100) / 100)); render(); };
  const resetFit = () => { zoom = 1; panX = 0; panY = 0; focusedPod = ""; focusedLead = ""; render(); };
  const setReplay = (i) => { const n = arr(snapshot?.messages).length; live = i >= n; replayIdx = Math.max(0, Math.min(n, i)); render(); };
  function nextStep() { if (!playing) return; playTimer = setTimeout(() => { if (!playing) return; const len = arr(snapshot?.messages).length; if (replayIdx >= len) { stopPlay(); live = true; render(); return; } replayIdx += 1; render(); nextStep(); }, stepDelayMs(replayIdx)); }

  const onWheel = (ev) => { if (!ev || (!ev.ctrlKey && !ev.metaKey)) return; ev.preventDefault?.(); setZoom(zoom + (ev.deltaY < 0 ? 0.15 : -0.15)); };
  const onDown = (ev) => { if (!ev || ev.button !== 0 || ev.target?.closest?.(".hive-pod-hdr,.hive-lead,.hive-worker-pill,.hive-sub-dot,.hive-recover-btn")) return; dragging = true; dragStart = { x: Number(ev.clientX || 0), y: Number(ev.clientY || 0), panX, panY }; };
  const onMove = (ev) => { if (!dragging || !ev) return; panX = dragStart.panX + (Number(ev.clientX || 0) - dragStart.x); panY = dragStart.panY + (Number(ev.clientY || 0) - dragStart.y); applyTransform(); };
  const onUp = () => { dragging = false; };

  elements.zoomInBtn?.addEventListener("click", () => setZoom(zoom + 0.2)); elements.zoomOutBtn?.addEventListener("click", () => setZoom(zoom - 0.2));
  elements.zoomFitBtn?.addEventListener("click", resetFit); elements.unfocusBtn?.addEventListener("click", () => { focusedPod = ""; focusedLead = ""; render(); });
  elements.stage?.addEventListener("wheel", onWheel, { passive: false }); elements.stage?.addEventListener("mousedown", onDown);
  elements.win?.addEventListener?.("mousemove", onMove); elements.win?.addEventListener?.("mouseup", onUp);
  elements.paceBtn?.addEventListener("click", () => { paceMode = paceMode === "even" ? "real" : "even"; pt(elements.paceBtn, paceMode === "even" ? "Even" : "Real"); patchAttr(elements.paceBtn, "data-pace", paceMode); render(); });
  elements.speedSelect?.addEventListener("change", () => { speed = Math.max(1, Number(elements.speedSelect.value || 1)); render(); });

  return {
    update(s) { snapshot = s; return render(); }, setZoom, resetFit, setReplay, stopPlay,
    togglePlay() { if (playing) { stopPlay(); return; } const tot = arr(snapshot?.messages).length; if (!tot) return; if (replayIdx >= tot) replayIdx = 0; live = false; playing = true; pt(elements.playBtn, "Pause"); render(); nextStep(); },
    stepStart() { stopPlay(); setReplay(0); }, stepBack() { stopPlay(); setReplay(replayIdx - 1); }, stepFwd() { stopPlay(); setReplay(replayIdx + 1); }, goLive() { stopPlay(); live = true; render(); },
    getState() { return { zoom, panX, panY, focusedPod, focusedLead, live, replayIdx, paceMode, speed, lastAnimatedSeq }; },
    destroy() { stopPlay(); elements.stage?.removeEventListener?.("wheel", onWheel); elements.stage?.removeEventListener?.("mousedown", onDown); elements.win?.removeEventListener?.("mousemove", onMove); elements.win?.removeEventListener?.("mouseup", onUp); seenSeqs.clear(); prevSubHeads.clear(); layoutMemo.clear(); },
  };
}

return { computeHiveModel, createHiveController, computeTelemetryBars, resolveSubSwarm };
});
