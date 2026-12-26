// SPDX-License-Identifier: Apache-2.0
// Interactive SVG Ring 1-4 Fleet Topology & @mention Replay Graph (memoized layout + once-only packet).

(function (root, factory) {
  const domMod = root.FleetBoardDom || (typeof require === "function" ? require("./dom.js") : null);
  const api = factory(domMod);
  root.FleetBoardGraph = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function (domMod) {
  "use strict";

  const MAX_GRAPH_NODES = 64, MAX_GRAPH_EDGES = 256, MAX_LAYOUT_CACHE = 16, MAX_SEEN_SEQS = 512, REPLAY_MS = 750;
  const { RING_META, stateFill, classifyRing, indexNodes, resolveHost, nodeRingId, edgeCurve, peerEdgeLabel, svgEl, normState, isDirectPeerEdge, parseMentions } = domMod;
  const layoutCache = new Map();
  const clearNode = (n) => { while (n?.firstChild) n.removeChild(n.firstChild); };

  function subSwarmCounts(m) {
    const sub = m?.sub_swarm || m?.metadata?.sub_swarm;
    if (!sub || typeof sub !== "object") return null;
    const w = Array.isArray(sub.workers) ? sub.workers : [], total = Number(sub.total_count ?? w.length);
    return total > 0 ? { active: Number(sub.active_count ?? w.filter((x) => normState(x) === "working").length), total } : null;
  }

  function computeTopologyModel(snapshot, opts = {}) {
    const hideKilled = Boolean(opts.hideKilled), expandAll = Boolean(opts.expandAll);
    const { nodesArr, nodeMap, localAnchor } = indexNodes(snapshot?.nodes, MAX_GRAPH_NODES);
    const members = (Array.isArray(snapshot?.members) ? snapshot.members : []).filter((m) => m?.name && (!hideKilled || normState(m) !== "killed")).slice(0, MAX_GRAPH_NODES);
    const rings = new Map(RING_META.map((r) => [r.id, new Map()]));

    for (const m of members) {
      const host = resolveHost(m, nodeMap, localAnchor), node = nodeMap.get(host) || m.hw || null, hm = rings.get(classifyRing(m, node));
      if (!hm.has(host)) hm.set(host, { host, node, members: [] });
      hm.get(host).members.push(m);
    }
    for (const n of nodesArr) {
      if (!n?.alias) continue;
      const al = String(n.alias), hm = rings.get(nodeRingId(n)); if (hm && !hm.has(al)) hm.set(al, { host: al, node: n, members: [] });
    }

    const activeRings = RING_META.filter((r) => (rings.get(r.id)?.size || 0) > 0);
    const layoutKey = activeRings.map((r) => `${r.id}:${[...rings.get(r.id).values()].map((c) => `${c.host}[${c.members.map((m) => m.name).join(",")}]`).join(";")}`).join("|");
    const cached = layoutCache.get(layoutKey), colW = 228, colGap = 32, padX = 16, padY = 14, nodePos = new Map(), clusters = [];
    let maxH = cached ? cached.height : 200;

    if (cached) {
      const mLookup = new Map(members.map((m) => [String(m.name), m]));
      for (const c of cached.clusters) {
        const box = { ...c, node: nodeMap.get(c.host) || c.node, members: [] };
        for (const cm of c.members) {
          const lm = mLookup.get(cm.name) || {}, item = { ...cm, role: String(lm.role || cm.role || "worker"), state: normState(lm), steps: Number(lm.steps || 0), subCounts: subSwarmCounts(lm) };
          box.members.push(item); nodePos.set(item.name, item);
        }
        clusters.push(box);
      }
    } else {
      activeRings.forEach((ring, col) => {
        const x = padX + col * (colW + colGap); let y = padY + 24;
        for (const cl of rings.get(ring.id).values()) {
          const h = 34 + Math.max(1, cl.members.length) * 34 + 10, box = { ringId: ring.id, host: cl.host, node: cl.node, x, y, w: colW, h, members: [] };
          cl.members.forEach((m, idx) => {
            const mx = x + 10, my = y + 34 + idx * 34, mw = colW - 20, mh = 26;
            const item = { name: String(m.name), role: String(m.role || "worker"), state: normState(m), x: mx, y: my, w: mw, h: mh, cx: mx + mw / 2, cy: my + mh / 2, steps: Number(m.steps || 0), subCounts: subSwarmCounts(m) };
            box.members.push(item); nodePos.set(item.name, item);
          });
          clusters.push(box); y += h + 12;
        }
        if (y + 12 > maxH) maxH = y + 12;
      });
      layoutCache.set(layoutKey, { height: maxH, clusters: clusters.map((c) => ({ ...c, members: c.members.map((m) => ({ name: m.name, role: m.role, x: m.x, y: m.y, w: m.w, h: m.h, cx: m.cx, cy: m.cy })) })) });
      while (layoutCache.size > MAX_LAYOUT_CACHE) layoutCache.delete(layoutCache.keys().next().value);
    }

    let width = Math.max(320, padX * 2 + Math.max(1, activeRings.length) * colW + Math.max(0, activeRings.length - 1) * colGap);
    const allMsgs = Array.isArray(snapshot?.messages) ? snapshot.messages : [];
    const limit = Number.isInteger(opts.replayIdx) ? Math.max(0, Math.min(allMsgs.length, opts.replayIdx)) : allMsgs.length;
    const slice = allMsgs.slice(0, limit), edgeMap = new Map(), allNames = [...nodePos.keys()];
    let latestEdgeKey = "", latestSeq = 0;

    for (let i = 0; i < slice.length; i++) {
      const msg = slice[i], from = String(msg?.agent || "");
      if (!nodePos.has(from)) continue;
      const parsed = parseMentions(msg), peerTgts = Array.isArray(msg?.peer_targets) ? msg.peer_targets.map((x) => String(x || "")) : [];
      const explicit = new Set([...parsed.names, ...peerTgts].filter((t) => t && t !== from && nodePos.has(t)));
      const targets = new Set(explicit), viaAll = Boolean(parsed.all && expandAll);
      if (viaAll) for (const n of allNames) if (n !== from) targets.add(n);
      const isLatest = i === slice.length - 1, seqNum = Number(msg?.seq || i + 1);
      const latMs = msg?.relay_latency_ms != null && Number.isFinite(Number(msg.relay_latency_ms)) ? Number(msg.relay_latency_ms) : null;
      for (const to of targets) {
        const key = `${from}->${to}`;
        if (!edgeMap.has(key) && edgeMap.size >= MAX_GRAPH_EDGES) continue;
        const fromAll = Boolean(viaAll && !explicit.has(to));
        const pulseKind = fromAll ? "broadcast" : (isDirectPeerEdge(msg, from, to) ? "direct_peer" : "mention");
        const cur = edgeMap.get(key) || { key, from, to, count: 0, viaAll: false, active: false, pulseKind, lastSeq: 0, relayLatencyMs: null };
        cur.count += 1; if (fromAll) cur.viaAll = true; cur.pulseKind = pulseKind; cur.lastSeq = seqNum;
        if (latMs != null && pulseKind === "direct_peer") cur.relayLatencyMs = latMs;
        if (isLatest) { cur.active = true; if (!latestEdgeKey || pulseKind === "direct_peer" || edgeMap.get(latestEdgeKey)?.pulseKind !== "direct_peer") latestEdgeKey = key; latestSeq = seqNum; }
        edgeMap.set(key, cur);
      }
    }
    const edges = [...edgeMap.values()];
    if (edges.some((e) => e.pulseKind === "direct_peer" && nodePos.get(e.from)?.cx === nodePos.get(e.to)?.cx)) width += 78;
    return {
      width, height: maxH, rings: activeRings.map((r, i) => ({ ...r, x: padX + i * (colW + colGap), w: colW })),
      clusters, nodePos, edges, latestEdgeKey, latestSeq, layoutKey,
      activeMsg: limit > 0 ? slice[limit - 1] : null, totalMessages: allMsgs.length, shownMessages: limit,
    };
  }

  function renderFleetGraph(svgNode, snapshot, opts = {}, callbacks = {}) {
    if (!svgNode) return null;
    const doc = opts.doc || svgNode.ownerDocument || globalThis.document, model = computeTopologyModel(snapshot, opts);
    clearNode(svgNode);
    svgNode.setAttribute("viewBox", `0 0 ${model.width} ${model.height}`);
    const defs = svgEl(doc, "defs");
    for (const [id, fill] of [["fb-arrow", "var(--fb-mfg)"], ["fb-arrow-active", "var(--fb-pri)"], ["arr-peer", "var(--fb-peer)"]]) {
      const mk = svgEl(doc, "marker", { id, viewBox: "0 0 10 10", refX: "8", refY: "5", markerWidth: "6", markerHeight: "6", orient: "auto-start-reverse" });
      mk.appendChild(svgEl(doc, "path", { d: "M 0 1 L 10 5 L 0 9 z", fill }));
      defs.appendChild(mk);
    }
    svgNode.appendChild(defs);

    for (const r of model.rings) svgNode.appendChild(svgEl(doc, "text", { x: r.x + 2, y: 20, fill: r.accent, "font-size": "11", "font-weight": "600" }, r.label));
    for (const cl of model.clusters) {
      const g = svgEl(doc, "g", { "data-host": cl.host });
      g.appendChild(svgEl(doc, "rect", { x: cl.x, y: cl.y, width: cl.w, height: cl.h, rx: 8, fill: "var(--fb-bg)", stroke: "var(--fb-bd)", "stroke-width": "1" }));
      g.appendChild(svgEl(doc, "circle", { cx: cl.x + 13, cy: cl.y + 15, r: 4, fill: cl.node?.reachable === false ? "var(--fb-err)" : "var(--fb-ok)" }));
      const hw = cl.node?.gpu ? ` · ${String(cl.node.gpu).slice(0, 18)}` : "";
      g.appendChild(svgEl(doc, "text", { x: cl.x + 23, y: cl.y + 19, fill: "var(--fb-fg)", "font-size": "11.5", "font-weight": "600" }, `${cl.host}${hw}`));
      if (!cl.members.length) g.appendChild(svgEl(doc, "text", { x: cl.x + 12, y: cl.y + 46, fill: "var(--fb-mfg)", "font-size": "11" }, "Idle node"));
      for (const m of cl.members) {
        const sel = opts.selectedMember === m.name, mg = svgEl(doc, "g", { "data-member": m.name, cursor: "pointer" });
        mg.appendChild(svgEl(doc, "rect", { x: m.x, y: m.y, width: m.w, height: m.h, rx: 6, fill: "var(--fb-card)", stroke: sel ? "var(--fb-pri)" : "var(--fb-bd)", "stroke-width": sel ? "1.6" : "1" }));
        mg.appendChild(svgEl(doc, "circle", { cx: m.x + 11, cy: m.cy, r: 4, fill: stateFill(m.state) }));
        mg.appendChild(svgEl(doc, "text", { x: m.x + 21, y: m.cy + 4, fill: "var(--fb-fg)", "font-size": "11.5" }, m.name.slice(0, m.subCounts ? 15 : 22)));
        if (m.subCounts) mg.appendChild(svgEl(doc, "text", { x: m.x + m.w - (m.steps > 0 ? 30 : 8), y: m.cy + 4, fill: "var(--fb-info)", "font-size": "9.5", "font-weight": "600", "text-anchor": "end", "data-sub-badge": m.name }, `sub ${m.subCounts.active}/${m.subCounts.total}`));
        if (m.steps > 0) mg.appendChild(svgEl(doc, "text", { x: m.x + m.w - 8, y: m.cy + 4, fill: "var(--fb-mfg)", "font-size": "10", "text-anchor": "end" }, `${m.steps}s`));
        mg.addEventListener?.("click", () => callbacks.onSelectMember?.(m.name));
        g.appendChild(mg);
      }
      svgNode.appendChild(g);
    }

    const edgesG = svgEl(doc, "g", { "data-layer": "edges" }), peerPills = [];
    let latestGeom = null;
    for (const e of model.edges) {
      const a = model.nodePos.get(e.from), b = model.nodePos.get(e.to);
      if (!a || !b) continue;
      const isPeer = e.pulseKind === "direct_peer", gm = edgeCurve(a, b, isPeer, isPeer ? 48 : 30, 54, 16);
      edgesG.appendChild(svgEl(doc, "path", {
        class: isPeer ? "graph-edge-peer" : (e.active ? "hive-edge is-active" : null),
        d: gm.d, fill: "none", stroke: isPeer ? "var(--fb-peer)" : (e.active ? "var(--fb-pri)" : "var(--fb-mfg)"),
        "stroke-width": Math.min(4.2, (isPeer ? 2.0 : 1.3) + e.count * 0.5).toFixed(1),
        "stroke-opacity": (e.active || isPeer) ? "0.95" : "0.62", "stroke-dasharray": (isPeer || e.active) ? "6 4" : (e.viaAll ? "4 3" : null),
        "marker-end": isPeer ? "url(#arr-peer)" : (e.active ? "url(#fb-arrow-active)" : "url(#fb-arrow)"),
        "data-edge": `${e.from}->${e.to}`, "data-pulse-kind": e.pulseKind || "mention",
      }));
      if (isPeer) peerPills.push({ edge: `${e.from}->${e.to}`, mx: gm.mx, my: gm.my, text: peerEdgeLabel(e) });
      if (e.key === model.latestEdgeKey) latestGeom = { d: gm.d, x2: gm.x2, y2: gm.y2, isPeer };
    }
    for (const pl of peerPills) {
      const w = Math.max(58, Math.round(pl.text.length * 6.2 + 12)), pg = svgEl(doc, "g", { class: "graph-peer-pill", "data-peer-edge": pl.edge });
      pg.appendChild(svgEl(doc, "rect", { class: "graph-peer-pill-bg", x: (pl.mx - w / 2).toFixed(1), y: (pl.my - 8.5).toFixed(1), width: w, height: "17", rx: "8.5" }));
      pg.appendChild(svgEl(doc, "text", { class: "graph-peer-pill-txt", x: pl.mx.toFixed(1), y: (pl.my + 3).toFixed(1), "font-size": "9.5", "text-anchor": "middle" }, pl.text));
      edgesG.appendChild(pg);
    }
    if (latestGeom && model.latestSeq > 0) {
      const fill = latestGeom.isPeer ? "var(--fb-peer)" : "var(--fb-pri)", pulses = latestGeom.isPeer ? [{ r: "4.2", dur: "0.7s", cls: "graph-packet" }, { r: "3.1", dur: "0.98s", cls: "graph-packet graph-packet-echo" }] : [{ r: "3.6", dur: "0.7s", cls: "graph-packet" }];
      for (const pu of pulses) {
        const pkt = svgEl(doc, "circle", { class: pu.cls, r: pu.r, fill, "data-packet-seq": String(model.latestSeq) });
        if (opts.animateLatest === true) {
          const anim = svgEl(doc, "animateMotion", { dur: pu.dur, begin: "indefinite", fill: "freeze", path: latestGeom.d });
          pkt.appendChild(anim); edgesG.appendChild(pkt);
          try { anim.beginElement?.(); } catch {}
        } else {
          pkt.setAttribute("cx", String(latestGeom.x2)); pkt.setAttribute("cy", String(latestGeom.y2)); edgesG.appendChild(pkt);
        }
      }
    }
    svgNode.appendChild(edgesG);
    return model;
  }

  function createGraphController(elements, callbacks = {}, opts = {}) {
    let snapshot = null, live = true, replayIdx = 0, playing = false, playTimer = null, selectedMember = "", lastAnimatedSeq = 0;
    const seenSeqs = new Set();
    const stopPlay = () => { playing = false; if (playTimer !== null) { clearInterval(playTimer); playTimer = null; } if (elements.playBtn) elements.playBtn.textContent = "Play"; };

    function render() {
      if (!snapshot || !elements.svg) return;
      const total = Array.isArray(snapshot.messages) ? snapshot.messages.length : 0;
      replayIdx = live ? total : Math.max(0, Math.min(total, replayIdx));
      if (elements.slider) { elements.slider.max = String(total); elements.slider.value = String(replayIdx); }
      if (elements.liveBtn) { elements.liveBtn.classList.toggle("is-on", live); elements.liveBtn.setAttribute("aria-pressed", live ? "true" : "false"); }

      const activeMsg = replayIdx > 0 ? snapshot.messages[replayIdx - 1] : null, curSeq = Number(activeMsg?.seq || 0);
      const shouldAnimate = curSeq > lastAnimatedSeq && !seenSeqs.has(curSeq);
      if (shouldAnimate) { lastAnimatedSeq = curSeq; seenSeqs.add(curSeq); while (seenSeqs.size > MAX_SEEN_SEQS) seenSeqs.delete(seenSeqs.values().next().value); }

      const model = renderFleetGraph(elements.svg, snapshot, {
        doc: elements.doc, replayIdx, selectedMember, expandAll: Boolean(elements.expandAll?.checked), hideKilled: Boolean(elements.hideKilled?.checked), animateLatest: shouldAnimate,
      }, { onSelectMember(name) { selectedMember = selectedMember === name ? "" : name; render(); callbacks.onSelectMember?.(name); } });
      if (elements.replayLabel) elements.replayLabel.textContent = !total ? "No messages yet" : live ? `Live · ${total} posts · ${model.edges.length} links` : `Replay ${replayIdx}/${total}`;
      if (elements.caption) {
        clearNode(elements.caption);
        const active = model?.activeMsg;
        if (!active || (live && !total)) { elements.caption.classList.add("hidden"); return; }
        elements.caption.classList.remove("hidden");
        const doc = elements.doc || elements.caption.ownerDocument || globalThis.document;
        const btn = doc.createElement("button"); btn.type = "button"; btn.className = "seq-pill"; btn.textContent = `#${active.seq ?? replayIdx}`;
        btn.addEventListener("click", () => { if (active.seq) callbacks.onJumpSeq?.(Number(active.seq)); });
        const txt = doc.createElement("span"); txt.textContent = ` ${active.agent || "agent"}: ${String(active.text || "").replace(/\s+/g, " ").slice(0, 140)}`;
        elements.caption.appendChild(btn); elements.caption.appendChild(txt);
      }
    }

    const setReplay = (idx) => { const n = Array.isArray(snapshot?.messages) ? snapshot.messages.length : 0; live = idx >= n; replayIdx = Math.max(0, Math.min(n, idx)); render(); };
    const togglePlay = () => {
      if (playing) { stopPlay(); return; }
      const total = Array.isArray(snapshot?.messages) ? snapshot.messages.length : 0;
      if (!total) return;
      if (replayIdx >= total) replayIdx = 0;
      live = false; playing = true; if (elements.playBtn) elements.playBtn.textContent = "Pause";
      playTimer = setInterval(() => { const len = Array.isArray(snapshot?.messages) ? snapshot.messages.length : 0; if (replayIdx >= len) { stopPlay(); live = true; render(); return; } replayIdx += 1; render(); }, REPLAY_MS);
      render();
    };

    if (opts.bindControls !== false) {
      elements.slider?.addEventListener("input", () => { stopPlay(); setReplay(Number(elements.slider.value || 0)); });
      elements.startBtn?.addEventListener("click", () => { stopPlay(); setReplay(0); });
      elements.backBtn?.addEventListener("click", () => { stopPlay(); setReplay(replayIdx - 1); });
      elements.fwdBtn?.addEventListener("click", () => { stopPlay(); setReplay(replayIdx + 1); });
      elements.liveBtn?.addEventListener("click", () => { stopPlay(); live = true; render(); });
      elements.expandAll?.addEventListener("change", render);
      elements.hideKilled?.addEventListener("change", render);
      elements.playBtn?.addEventListener("click", togglePlay);
    }

    return {
      update(nextSnap) { snapshot = nextSnap; render(); }, setReplay, togglePlay, stopPlay,
      stepStart() { stopPlay(); setReplay(0); }, stepBack() { stopPlay(); setReplay(replayIdx - 1); },
      stepFwd() { stopPlay(); setReplay(replayIdx + 1); }, goLive() { stopPlay(); live = true; render(); },
      destroy() { stopPlay(); seenSeqs.clear(); },
    };
  }

  return { computeTopologyModel, renderFleetGraph, createGraphController };
});
