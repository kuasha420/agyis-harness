// SPDX-License-Identifier: Apache-2.0
// Native Fleet Board Frontend (zero-dep vanilla JS, textContent-only XSS-safe DOM).

(function (root, factory) {
  const bridgeMod = root.FleetBoardBridge || (typeof require === "function" ? require("./bridge.js") : null);
  const graphMod = root.FleetBoardGraph || (typeof require === "function" ? require("./graph.js") : null);
  const api = factory(bridgeMod, graphMod);
  root.FleetBoardApp = api;
  if (typeof module === "object" && module.exports) module.exports = api;
  if (typeof root.document !== "undefined" && root.document.getElementById?.("board")) api.createFleetBoardApp();
})(typeof globalThis !== "undefined" ? globalThis : this, function (bridgeMod, graphMod) {
  "use strict";

  const getFleetBridge = bridgeMod?.getFleetBridge;
  const createGraphController = graphMod?.createGraphController;

const POLL_ACTIVE_MS = 1500, POLL_IDLE_MS = 5000, POLL_HIDDEN_MS = 60000;
const MAX_MESSAGES = 200, MAX_SCREENSHOTS = 24, MAX_ALERTS = 32, MAX_HARVESTS = 64, MAX_NODES = 64;
const TOKEN_RE = /(@#[a-z][a-z0-9-]{0,23}|@[\w-]+|#[1-9]\d{0,7})/gi;

const clearEl = (n) => { while (n?.firstChild) n.removeChild(n.firstChild); };
function mk(doc, tag, cls, text) {
  const n = doc.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = String(text);
  return n;
}
function normState(m) {
  const r = String(m?.state || m?.status || m?.phase || "waiting").toLowerCase();
  if (r === "running" || r === "working" || r === "active" || r === "starting") return "working";
  if (r === "killed" || r === "failed" || r === "error") return "killed";
  if (r === "stalled") return "stalled";
  return (r === "stopped" || r === "done" || r === "completed") ? "stopped" : "waiting";
}
const fmtTok = (n) => { const v = Number(n || 0); return (!Number.isFinite(v) || v <= 0) ? "0" : v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `${(v / 1e3).toFixed(1)}k` : String(Math.round(v)); };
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
function parseTags(m) {
  const out = [], txt = String(m?.text || ""), k = String(m?.kind || "").toLowerCase();
  const isBrief = k === "brief";
  const isDone = k === "done" || (typeof m?.is_done === "boolean" ? m.is_done : (!isBrief && /\[done\]/i.test(txt)));
  const isStall = k === "stall" || (typeof m?.is_stall === "boolean" ? m.is_stall : (!isBrief && /\[stall\]/i.test(txt)));
  if (isDone) out.push("done");
  if (isStall) out.push("stall");
  if (k === "error") out.push("error");
  return out;
}
function mergeMessages(prev, next) {
  const bySeq = new Map();
  for (const m of prev || []) if (m?.seq != null) bySeq.set(Number(m.seq), m);
  for (const m of next || []) if (m?.seq != null) bySeq.set(Number(m.seq), m);
  const arr = [...bySeq.values()].sort((a, b) => Number(a.seq || 0) - Number(b.seq || 0));
  return arr.length > MAX_MESSAGES ? arr.slice(arr.length - MAX_MESSAGES) : arr;
}
const shSq = (s) => `'${String(s).replace(/'/g, "'\\''")}'`;
function formatTaskDesc(val, mem, st) {
  if (typeof val === "string" && val.trim()) return val.trim();
  if (val && typeof val === "object") {
    const parts = [
      val.title || val.summary || val.description || val.task || "",
      val.node ? `@${val.node}` : "",
      val.status ? `[${val.status}]` : "",
    ].filter(Boolean).join(" · ");
    if (parts) return parts;
  }
  return mem?.activity || st;
}
function deriveAlerts(snap) {
  const out = [], seen = new Set();
  const push = (a) => {
    if (!a || out.length >= MAX_ALERTS) return;
    const k = String(a.id || (a.kind === "stall" && a.member ? `stall:${a.member}` : `${a.kind || "a"}:${a.member || ""}:${a.title || a.message || ""}`));
    if (!seen.has(k)) { seen.add(k); out.push(a); }
  };
  for (const a of Array.isArray(snap?.alerts) ? snap.alerts : []) push(a);
  const q = snap?.quota;
  if (q && (q.decision === "block" || q.decision === "soft_warn")) {
    const pct = q.remaining_pct != null ? `${Number(q.remaining_pct).toFixed(1)}%` : "low";
    push({ id: `quota:${q.decision}`, severity: q.decision === "block" ? "danger" : "warn", kind: "quota", title: q.decision === "block" ? "Quota Floor Reached" : "Quota Soft Warning", message: `Ultra 20x headroom ${pct}${q.recommended_effort ? ` · effort -> ${q.recommended_effort}` : ""}` });
  }
  for (const n of Array.isArray(snap?.nodes) ? snap.nodes : []) if (n?.reachable === false) push({ id: `node:${n.alias}`, severity: "danger", kind: "unreachable", title: `Node Unreachable: ${n.alias}`, message: n.error || "SSH probe failed" });
  for (const m of Array.isArray(snap?.members) ? snap.members : []) if (normState(m) === "stalled") push({ id: `stall:${m.name}`, severity: "warn", kind: "stall", title: `Member Stalled: ${m.name}`, message: m.activity || "No recent heartbeat" });
  return out;
}

function createFleetBoardApp(options = {}) {
  const doc = options.doc || globalThis.document, win = options.win || globalThis.window;
  const bridge = options.bridge || (typeof getFleetBridge === "function" ? getFleetBridge() : null), autoPoll = options.autoPoll !== false;
  const $ = (id) => doc.getElementById(id);

  const el = {
    loading: $("loading"), empty: $("empty-state"), board: $("board"), fleetSelect: $("fleet-select"),
    livePill: $("live-pill"), liveLabel: $("live-label"), quotaPill: $("quota-pill"), nodesPill: $("nodes-pill"),
    wsStrip: $("workspace-strip"), wsLabel: $("workspace-label"), wsClear: $("workspace-clear"),
    tabBadgeOv: $("tab-badge-overview"), tabCountBoard: $("tab-count-board"), tabCountMembers: $("tab-count-members"),
    ovAlerts: $("ov-alerts"), ovGoal: $("ov-goal"), ovThreads: $("ov-threads"), ovHarvests: $("ov-harvests"), ovShots: $("ov-shots"),
    fSearch: $("f-search"), fFollow: $("f-follow"), channelPills: $("channel-pills"), feed: $("feed"), jumpLatest: $("btn-jump-latest"),
    composer: $("composer"), compCh: $("composer-channel"), compIn: $("composer-input"), compSend: $("composer-send"), compSt: $("composer-status"),
    mSummary: $("m-summary"), mHideKilled: $("m-hide-killed"), membersList: $("members-list"),
    rawMeta: $("raw-meta"), rawCopy: $("raw-copy"), rawJson: $("raw-json"),
    lb: $("lightbox"), lbImg: $("lightbox-img"), lbCap: $("lightbox-caption"), lbSeq: $("lightbox-seq"), lbClose: $("lightbox-close"), toast: $("toast"),
  };

  const state = {
    fleetId: "", etag: "", lastSeq: 0, tab: "overview", channel: "all", search: "", follow: true,
    hideKilled: false, workspaceFilter: "", highlightSeq: 0, snap: null, pollTimer: null, toastTimer: null,
    destroyed: false, msgBySeq: new Map(), nodeByAlias: new Map(),
  };

  const graphCtrl = createGraphController({
    doc, svg: $("fleet-graph"), slider: $("g-slider"), startBtn: $("g-step-start"), backBtn: $("g-step-back"),
    playBtn: $("g-play"), fwdBtn: $("g-step-fwd"), liveBtn: $("g-live"), expandAll: $("g-expand-all"),
    hideKilled: $("g-hide-killed"), replayLabel: $("g-replay-label"), caption: $("g-caption"),
  }, {
    onJumpSeq: (seq) => jumpToSeq(seq),
    onSelectMember: (name) => { if (el.fSearch) el.fSearch.value = name; state.search = name; },
  });

  function showToast(msg) {
    if (!el.toast) return;
    el.toast.textContent = String(msg || ""); el.toast.classList.remove("hidden");
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => el.toast?.classList.add("hidden"), 2400);
  }
  function setLive(mode, label) {
    if (!el.livePill || !el.liveLabel) return;
    el.livePill.classList.toggle("is-stale", mode === "stale");
    el.livePill.classList.toggle("is-offline", mode === "offline");
    el.liveLabel.textContent = label;
  }
  function switchTab(next) {
    const valid = new Set(["overview", "board", "members", "graph", "raw"]);
    if (!valid.has(next)) return;
    state.tab = next;
    doc.querySelectorAll(".tab").forEach((b) => {
      const on = b.getAttribute("data-tab") === next;
      b.classList.toggle("active", on); b.setAttribute("aria-selected", on ? "true" : "false"); b.setAttribute("tabindex", on ? "0" : "-1");
    });
    for (const id of valid) $(`tab-${id}`)?.classList.toggle("active", id === next);
    if (next === "graph" && state.snap) graphCtrl.update(state.snap);
    if (next === "raw" && state.snap) renderRaw();
  }
  function jumpToSeq(seq) {
    state.channel = "all"; state.search = ""; if (el.fSearch) el.fSearch.value = "";
    state.highlightSeq = Number(seq) || 0; switchTab("board"); renderBoard();
    el.feed?.querySelector?.(`[data-seq="${state.highlightSeq}"]`)?.scrollIntoView?.({ block: "center" });
  }
  function rebuildIndexes(snap) {
    state.msgBySeq.clear();
    for (const m of (Array.isArray(snap?.messages) ? snap.messages : []).slice(-MAX_MESSAGES)) if (m?.seq != null) state.msgBySeq.set(Number(m.seq), m);
    state.nodeByAlias.clear();
    for (const n of (Array.isArray(snap?.nodes) ? snap.nodes : []).slice(0, MAX_NODES)) if (n?.alias) state.nodeByAlias.set(String(n.alias), n);
  }

  function renderHeader() {
    const snap = state.snap, fleets = Array.isArray(snap?.fleets) ? snap.fleets : [], active = snap?.fleet || null;
    if (el.fleetSelect) {
      clearEl(el.fleetSelect);
      for (const f of (fleets.length ? fleets : (active ? [active] : []))) {
        const opt = mk(doc, "option", "", `${f.title || f.fleet_id} (${f.status || "active"})`);
        opt.value = String(f.fleet_id || "");
        if (active && opt.value === String(active.fleet_id || "")) opt.selected = true;
        el.fleetSelect.appendChild(opt);
      }
    }
    if (active) {
      const title = `Fleet · ${active.title || active.fleet_id}`;
      if (doc) doc.title = title;
      bridge?.setTabTitle?.(title);
    }
    const q = snap?.quota || null;
    if (el.quotaPill) {
      const dec = String(q?.decision || "unknown").toLowerCase(), pct = q?.remaining_pct != null ? `${Number(q.remaining_pct).toFixed(0)}%` : "--";
      el.quotaPill.className = `pill ${dec === "block" ? "pill-danger" : dec === "soft_warn" ? "pill-warn" : dec === "allow" ? "pill-ok" : "pill-muted"}`;
      el.quotaPill.textContent = q && q.available !== false ? `Quota ${pct} · ${dec}` : "Quota --";
    }
    const nodes = Array.isArray(snap?.nodes) ? snap.nodes : [];
    const hostSet = new Set((Array.isArray(snap?.members) ? snap.members : []).map((m) => String(m?.node_alias || m?.host_label || "")).filter(Boolean));
    const totalN = nodes.length || hostSet.size;
    const online = nodes.length ? nodes.filter((n) => n && n.reachable !== false).length : hostSet.size;
    if (el.nodesPill) {
      el.nodesPill.className = `pill ${totalN && online === totalN ? "pill-ok" : totalN ? "pill-warn" : "pill-muted"}`;
      el.nodesPill.textContent = `${online}/${totalN} nodes`;
    }
    if (el.tabCountBoard) el.tabCountBoard.textContent = String(Array.isArray(snap?.messages) ? snap.messages.length : 0);
    if (el.tabCountMembers) el.tabCountMembers.textContent = String(Array.isArray(snap?.members) ? snap.members.length : 0);
  }

  function renderOverview() {
    const snap = state.snap, alerts = deriveAlerts(snap);
    if (el.tabBadgeOv) { el.tabBadgeOv.textContent = String(alerts.length); el.tabBadgeOv.classList.toggle("hidden", !alerts.length); }
    if (el.ovAlerts) {
      clearEl(el.ovAlerts); el.ovAlerts.classList.toggle("hidden", !alerts.length);
      for (const a of alerts) {
        const sev = (a.severity === "danger" || a.severity === "error") ? "danger" : (a.severity === "warn" || a.severity === "warning") ? "warn" : "info";
        const row = mk(doc, "div", `alert-row alert-${sev}`), txt = mk(doc, "div", "");
        row.setAttribute("role", "listitem");
        const label = a.title || (a.member ? `${a.kind || "Alert"} (${a.member})` : (a.kind || "Alert"));
        txt.appendChild(mk(doc, "strong", "", `${label}: `));
        txt.appendChild(doc.createTextNode(String(a.message || "")));
        row.appendChild(txt);
        if (a.seq) {
          const b = mk(doc, "button", "seq-pill", `#${a.seq}`);
          b.type = "button"; b.addEventListener("click", () => jumpToSeq(a.seq)); row.appendChild(b);
        }
        el.ovAlerts.appendChild(row);
      }
    }
    const plan = snap?.plan || {}, goal = plan.goal && typeof plan.goal === "object" ? plan.goal : {};
    if (el.ovGoal) {
      clearEl(el.ovGoal);
      const goalLine = goal.line || goal.summary || goal.description || (typeof plan.goal === "string" ? plan.goal.trim() : "") || "No plan.json goal recorded yet. Run fleet_plan to publish threads.";
      el.ovGoal.appendChild(mk(doc, "h2", "goal-title", goal.title || snap?.fleet?.title || "Fleet Goal"));
      el.ovGoal.appendChild(mk(doc, "p", "goal-line", goalLine));
    }
    const byName = new Map((Array.isArray(snap?.members) ? snap.members : []).map((m) => [String(m.name), m]));
    if (el.ovThreads) {
      clearEl(el.ovThreads); el.ovThreads.appendChild(mk(doc, "h3", "section-title", "Plan Threads"));
      const threads = Array.isArray(plan.threads) && plan.threads.length ? plan.threads
        : (plan.tasks && typeof plan.tasks === "object" && Object.keys(plan.tasks).length ? [{ id: "default", title: "Active Assignments", goal: "", tasks: Object.keys(plan.tasks) }] : []);
      if (!threads.length) el.ovThreads.appendChild(mk(doc, "div", "card muted", "No threads defined in plan.json."));
      for (const th of threads) {
        const card = mk(doc, "div", "thread-card"), head = mk(doc, "div", "thread-head"), tasks = Array.isArray(th.tasks) ? th.tasks : [];
        const taskKey = (n) => (n && typeof n === "object" ? String(n.id || n.name || n.member || "") : String(n));
        const done = tasks.filter((n) => normState(byName.get(taskKey(n))) === "stopped").length;
        head.appendChild(mk(doc, "span", "thread-title", th.title || th.id || "Thread"));
        head.appendChild(mk(doc, "span", "pill pill-muted", `${done}/${tasks.length}`));
        card.appendChild(head);
        const thGoal = typeof th.goal === "string" ? th.goal : (th.goal?.line || th.goal?.summary || th.goal?.description || th.goal?.title || "");
        if (thGoal) card.appendChild(mk(doc, "div", "muted", thGoal));
        const list = mk(doc, "div", "thread-tasks");
        for (const tn of tasks) {
          const tKey = taskKey(tn), tVal = tn && typeof tn === "object" ? tn : plan.tasks?.[tKey];
          const mem = byName.get(tKey), st = normState(mem), row = mk(doc, "div", "task-row");
          row.appendChild(mk(doc, "span", `dot dot-${st}`));
          row.appendChild(mk(doc, "span", "task-member", tKey));
          row.appendChild(mk(doc, "span", "task-desc", formatTaskDesc(tVal, mem, st)));
          list.appendChild(row);
        }
        card.appendChild(list); el.ovThreads.appendChild(card);
      }
    }
    if (el.ovHarvests) {
      clearEl(el.ovHarvests); el.ovHarvests.appendChild(mk(doc, "h3", "section-title", "Gate 2 Harvests"));
      const harvests = (Array.isArray(snap?.harvests) ? snap.harvests : []).slice(0, MAX_HARVESTS);
      if (!harvests.length) el.ovHarvests.appendChild(mk(doc, "div", "card muted", "No worker branches queued for Gate 2 landing."));
      for (const h of harvests) {
        const card = mk(doc, "div", "harvest-card"), head = mk(doc, "div", "harvest-head");
        const verdict = String(h.gate2_verdict || h.status || "pending").toUpperCase();
        head.appendChild(mk(doc, "span", "thread-title", h.worker_name || "worker"));
        head.appendChild(mk(doc, "span", `pill ${verdict === "PASS" ? "pill-ok" : verdict === "FAIL" ? "pill-danger" : "pill-warn"}`, `Gate 2: ${verdict}`));
        card.appendChild(head);
        const branch = String(h.branch_name || `fleet/${snap?.fleet?.fleet_id || "id"}/${h.worker_name || "worker"}`);
        card.appendChild(mk(doc, "div", "harvest-branch", branch));
        const actions = mk(doc, "div", "harvest-actions");
        const landBtn = mk(doc, "button", "btn btn-sm btn-primary", "Land / Gate 2");
        landBtn.type = "button"; landBtn.setAttribute("data-action", "land");
        landBtn.addEventListener("click", () => runAction({ action: "land", fleet_id: state.fleetId, worker_name: h.worker_name, branch_name: branch }, landBtn));
        const copyBtn = mk(doc, "button", "btn btn-sm", "Copy GPG Merge");
        copyBtn.type = "button";
        const mergeCmd = String(h.merge_command || `git merge --no-ff -S ${branch}`);
        copyBtn.addEventListener("click", async () => { await bridge.copyText(mergeCmd); showToast("Copied GPG merge command"); });
        actions.appendChild(landBtn); actions.appendChild(copyBtn);
        card.appendChild(actions); el.ovHarvests.appendChild(card);
      }
    }
    if (el.ovShots) {
      clearEl(el.ovShots);
      const shots = (Array.isArray(snap?.screenshots) ? snap.screenshots : []).map((s) => ({ ...s, safeUrl: safeFrameUrl(s) })).filter((s) => Boolean(s.safeUrl)).slice(-MAX_SCREENSHOTS);
      el.ovShots.classList.toggle("hidden", !shots.length);
      if (shots.length) {
        el.ovShots.appendChild(mk(doc, "h3", "section-title", `Progress Reel (${shots.length}/${MAX_SCREENSHOTS})`));
        const grid = mk(doc, "div", "shot-grid");
        for (const s of shots) {
          const btn = mk(doc, "button", "shot-item"), img = doc.createElement("img");
          btn.type = "button"; img.className = "shot-thumb"; img.src = s.safeUrl; img.alt = String(s.caption || s.agent || "Fleet screenshot");
          btn.appendChild(img); btn.appendChild(mk(doc, "div", "shot-cap", s.caption || `${s.agent || "worker"} #${s.seq || "?"}`));
          btn.addEventListener("click", () => openLightbox(s));
          grid.appendChild(btn);
        }
        el.ovShots.appendChild(grid);
      }
    }
  }

  function appendBody(container, text) {
    const src = String(text || ""); let last = 0, m; TOKEN_RE.lastIndex = 0;
    while ((m = TOKEN_RE.exec(src)) !== null) {
      if (m.index > last) container.appendChild(doc.createTextNode(src.slice(last, m.index)));
      const tok = m[1];
      if (tok.startsWith("#")) {
        const num = Number(tok.slice(1)), b = mk(doc, "button", "seq-pill", tok);
        b.type = "button"; b.setAttribute("data-seq-ref", String(num)); b.addEventListener("click", () => jumpToSeq(num));
        container.appendChild(b);
      } else container.appendChild(mk(doc, "span", "mention-chip", tok));
      last = m.index + tok.length;
    }
    if (last < src.length) container.appendChild(doc.createTextNode(src.slice(last)));
  }

  function renderBoard() {
    const snap = state.snap, msgs = Array.isArray(snap?.messages) ? snap.messages : [], chans = new Set(["main"]);
    for (const c of Array.isArray(snap?.channels) ? snap.channels : []) if (c?.name) chans.add(String(c.name));
    for (const m of msgs) if (m?.channel) chans.add(String(m.channel));
    if (el.channelPills) {
      clearEl(el.channelPills);
      for (const ch of ["all", ...chans]) {
        const b = mk(doc, "button", `ch-pill${state.channel === ch ? " active" : ""}`, ch === "all" ? "All" : `#${ch}`);
        b.type = "button"; b.setAttribute("role", "tab"); b.setAttribute("data-channel", ch);
        b.addEventListener("click", () => { state.channel = ch; renderBoard(); });
        el.channelPills.appendChild(b);
      }
    }
    if (el.compCh) {
      const prev = el.compCh.value || "main"; clearEl(el.compCh);
      for (const ch of chans) { const o = mk(doc, "option", "", `#${ch}`); o.value = ch; if (ch === prev) o.selected = true; el.compCh.appendChild(o); }
    }
    const q = state.search.trim().toLowerCase();
    const filtered = msgs.filter((m) => m && (state.channel === "all" || String(m.channel || "main") === state.channel)
      && (!q || String(m.text || "").toLowerCase().includes(q) || String(m.agent || "").toLowerCase().includes(q) || `#${m.seq}`.includes(q) || String(m.channel || "").toLowerCase().includes(q)));
    if (el.feed) {
      clearEl(el.feed);
      if (!filtered.length) el.feed.appendChild(mk(doc, "div", "card muted", "No board messages match the current filter."));
      for (const m of filtered) {
        const seqNum = Number(m.seq || 0), card = mk(doc, "article", `msg-card${seqNum === state.highlightSeq ? " is-highlight" : ""}`);
        card.setAttribute("data-seq", String(seqNum));
        const head = mk(doc, "div", "msg-head");
        head.appendChild(mk(doc, "span", "msg-seq", `#${seqNum}`));
        head.appendChild(mk(doc, "span", "msg-agent", m.agent || "unknown"));
        if (m.node_alias) head.appendChild(mk(doc, "span", "pill pill-muted", m.node_alias));
        if (m.channel && m.channel !== "main") head.appendChild(mk(doc, "span", "pill pill-muted", `#${m.channel}`));
        for (const tag of parseTags(m)) head.appendChild(mk(doc, "span", `pill ${tag === "done" ? "pill-ok" : tag === "stall" ? "pill-warn" : "pill-danger"}`, `[${tag}]`));
        head.appendChild(mk(doc, "span", "msg-time", fmtTime(m.ts || m.created_at)));
        card.appendChild(head);
        const body = mk(doc, "div", "msg-body"); appendBody(body, m.text || "");
        card.appendChild(body); el.feed.appendChild(card);
      }
      if (state.follow && el.feed.scrollHeight != null) el.feed.scrollTop = el.feed.scrollHeight;
    }
  }

  function renderMembers() {
    const raw = Array.isArray(state.snap?.members) ? state.snap.members : [], list = raw.filter((m) => m && (!state.hideKilled || normState(m) !== "killed"));
    if (el.mSummary) el.mSummary.textContent = `${raw.filter((m) => normState(m) === "working").length} working · ${raw.length} total members`;
    if (!el.membersList) return;
    clearEl(el.membersList);
    if (!list.length) { el.membersList.appendChild(mk(doc, "div", "card muted", "No fleet members registered yet.")); return; }
    const groups = new Map();
    for (const m of list) { const h = String(m.node_alias || m.host_label || (m.local ? "anchor" : "remote")); if (!groups.has(h)) groups.set(h, []); groups.get(h).push(m); }
    for (const [host, members] of groups.entries()) {
      const node = state.nodeByAlias.get(host) || state.nodeByAlias.get(members.find((m) => state.nodeByAlias.has(m.resolved_node))?.resolved_node) || members.find((m) => m.hw)?.hw || null;
      const wrap = mk(doc, "div", "host-group"), hdr = mk(doc, "div", "host-header"), title = mk(doc, "span", "host-title");
      wrap.setAttribute("role", "listitem");
      title.appendChild(mk(doc, "span", `dot ${node?.reachable === false ? "dot-killed" : "dot-working"}`));
      title.appendChild(doc.createTextNode(host)); hdr.appendChild(title);
      const ram = node?.ram_used_mb != null && node?.ram_total_mb ? `${(node.ram_used_mb / 1024).toFixed(1)}/${(node.ram_total_mb / 1024).toFixed(0)}G` : "";
      hdr.appendChild(mk(doc, "span", "host-hw", [node?.gpu, ram, node?.cpu_load ? `load ${node.cpu_load}` : ""].filter(Boolean).join(" · ") || "telemetry pending"));
      wrap.appendChild(hdr);
      const grid = mk(doc, "div", "member-grid");
      for (const m of members) {
        const st = normState(m), card = mk(doc, "div", "member-card"), top = mk(doc, "div", "member-top"), meta = mk(doc, "div", "member-meta"), actions = mk(doc, "div", "member-actions");
        top.appendChild(mk(doc, "span", `dot dot-${st}`));
        top.appendChild(mk(doc, "span", "member-owner", m.owner?.label || `${m.name}@${m.host_label || host}`));
        top.appendChild(mk(doc, "span", "pill pill-muted", st));
        card.appendChild(top);
        meta.appendChild(mk(doc, "span", "pill pill-muted", m.transport || m.mode || "local"));
        if (m.workspace_mode) meta.appendChild(mk(doc, "span", "pill pill-muted", `ws:${m.workspace_mode}`));
        meta.appendChild(mk(doc, "span", "pill pill-muted", `${Number(m.steps || 0)} steps`));
        meta.appendChild(mk(doc, "span", "pill pill-muted", `${fmtTok(m.tokens_used)} tok`));
        card.appendChild(meta);
        if (m.activity) card.appendChild(mk(doc, "div", "member-activity", m.activity));
        const isLocal = m.local === 1 || m.local === true;
        if (isLocal && m.conversation_id) {
          const b = mk(doc, "button", "btn btn-sm btn-primary", "Open Thread");
          b.type = "button"; b.addEventListener("click", () => bridge.toggleConversation(String(m.conversation_id))); actions.appendChild(b);
        } else if (!isLocal) {
          const cmd = m.workspace_path ? `ssh -t ${host} ${shSq(`cd ${shSq(m.workspace_path)} && exec "$SHELL" -l`)}` : `ssh -t ${host}`;
          const b = mk(doc, "button", "btn btn-sm", "Copy SSH Attach");
          b.type = "button"; b.addEventListener("click", async () => { await bridge.copyText(cmd); showToast(`Copied SSH command for ${host}`); }); actions.appendChild(b);
        }
        if (st !== "killed" && String(m.role || "") !== "coordinator") {
          const kb = mk(doc, "button", "btn btn-sm btn-danger", "Kill");
          kb.type = "button"; kb.setAttribute("data-action", "kill");
          kb.addEventListener("click", () => runAction({ action: "kill", fleet_id: state.fleetId, member_name: m.name }, kb)); actions.appendChild(kb);
        }
        card.appendChild(actions); grid.appendChild(card);
      }
      wrap.appendChild(grid); el.membersList.appendChild(wrap);
    }
  }

  function renderRaw() {
    if (!el.rawJson) return;
    const text = JSON.stringify(state.snap || {}, null, 2);
    el.rawJson.textContent = text;
    if (el.rawMeta) el.rawMeta.textContent = `ETag: ${state.etag || "-"} · ${text.length} bytes`;
  }
  function openLightbox(s) {
    if (!el.lb || !el.lbImg) return;
    el.lbImg.src = s.safeUrl; el.lbImg.alt = String(s.caption || "Fleet screenshot");
    if (el.lbCap) el.lbCap.textContent = String(s.caption || s.agent || "worker");
    if (el.lbSeq) {
      const ok = Boolean(s.seq); el.lbSeq.classList.toggle("hidden", !ok); el.lbSeq.textContent = ok ? `Jump #${s.seq}` : "";
      el.lbSeq.onclick = ok ? () => { closeLightbox(); jumpToSeq(s.seq); } : null;
    }
    el.lb.classList.remove("hidden");
  }
  const closeLightbox = () => el.lb?.classList.add("hidden");

  function renderAll() {
    const snap = state.snap, hasFleet = Boolean(snap && (snap.fleet || (Array.isArray(snap.fleets) && snap.fleets.length)));
    el.loading?.classList.add("hidden"); el.empty?.classList.toggle("hidden", hasFleet); el.board?.classList.toggle("hidden", !hasFleet);
    if (!hasFleet) return;
    rebuildIndexes(snap); renderHeader(); renderOverview(); renderBoard(); renderMembers();
    if (state.tab === "graph") graphCtrl.update(snap);
    if (state.tab === "raw") renderRaw();
  }
  function applySnapshot(data) {
    if (!data || typeof data !== "object") return;
    if (data.unchanged === true) { setLive("live", "Live"); return; }
    state.snap = (data.delta === true && state.snap)
      ? { ...state.snap, ...data, delta: false, unchanged: false, messages: mergeMessages(state.snap.messages, data.messages) }
      : { ...data, messages: mergeMessages([], data.messages) };
    if (state.snap.etag) state.etag = String(state.snap.etag);
    if (state.snap.fleet?.fleet_id) state.fleetId = String(state.snap.fleet.fleet_id);
    const msgs = state.snap.messages || [];
    state.lastSeq = msgs.length ? Number(msgs[msgs.length - 1].seq || 0) : 0;
    setLive("live", "Live"); renderAll();
  }
  async function runAction(payload, btn) {
    if (btn) btn.disabled = true;
    try { await bridge.postJson("/api/action", payload); showToast(`${payload.action} succeeded`); state.etag = ""; await pollOnce(); }
    catch (err) { showToast(`Action failed: ${err?.message || "error"}`); }
    finally { if (btn) btn.disabled = false; }
  }
  const nextPollDelayMs = () => (doc?.hidden ? POLL_HIDDEN_MS : ((Array.isArray(state.snap?.members) ? state.snap.members : []).some((m) => normState(m) === "working") ? POLL_ACTIVE_MS : POLL_IDLE_MS));
  function schedulePoll() {
    if (!autoPoll || state.destroyed) return;
    if (state.pollTimer) clearTimeout(state.pollTimer);
    state.pollTimer = setTimeout(async () => { await pollOnce(); schedulePoll(); }, nextPollDelayMs());
  }
  async function pollOnce() {
    const qs = new URLSearchParams();
    if (state.fleetId) qs.set("fleet_id", state.fleetId);
    if (state.etag) qs.set("etag", state.etag);
    if (state.lastSeq > 0) qs.set("since", String(state.lastSeq));
    qs.set("tail", String(MAX_MESSAGES));
    if (state.workspaceFilter) qs.set("workspace", state.workspaceFilter);
    try { applySnapshot(await bridge.getJson(`/api/fleet?${qs.toString()}`)); }
    catch {
      if (!state.snap) { applySnapshot({ fleet: null, fleets: [], members: [], messages: [] }); setLive("offline", "Offline"); }
      else setLive("stale", "Reconnecting");
    }
  }

  doc.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => switchTab(b.getAttribute("data-tab"))));
  el.fleetSelect?.addEventListener("change", () => { state.fleetId = el.fleetSelect.value; state.etag = ""; state.lastSeq = 0; pollOnce(); });
  el.fSearch?.addEventListener("input", () => { state.search = el.fSearch.value; renderBoard(); });
  el.fFollow?.addEventListener("change", () => { state.follow = Boolean(el.fFollow.checked); if (state.follow && el.feed) el.feed.scrollTop = el.feed.scrollHeight; el.jumpLatest?.classList.toggle("hidden", state.follow); });
  el.feed?.addEventListener("scroll", () => {
    if (!el.feed || el.feed.scrollHeight == null || el.feed.clientHeight == null) return;
    const atBottom = el.feed.scrollHeight - el.feed.scrollTop - el.feed.clientHeight < 28;
    state.follow = atBottom;
    if (el.fFollow) el.fFollow.checked = atBottom;
    el.jumpLatest?.classList.toggle("hidden", atBottom);
  });
  el.jumpLatest?.addEventListener("click", () => { state.follow = true; if (el.fFollow) el.fFollow.checked = true; if (el.feed) el.feed.scrollTop = el.feed.scrollHeight; el.jumpLatest.classList.add("hidden"); });
  el.mHideKilled?.addEventListener("change", () => { state.hideKilled = Boolean(el.mHideKilled.checked); renderMembers(); });
  el.composer?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const text = String(el.compIn?.value || "").trim();
    if (!text) return;
    if (el.compSend) el.compSend.disabled = true;
    try {
      await bridge.postJson("/api/board/post", { fleet_id: state.fleetId, channel: el.compCh?.value || "main", text });
      if (el.compIn) el.compIn.value = "";
      if (el.compSt) { el.compSt.textContent = "Posted to board"; el.compSt.classList.remove("hidden", "is-error"); }
      state.etag = ""; await pollOnce();
    } catch (err) {
      if (el.compSt) { el.compSt.textContent = `Post failed: ${err?.message || "error"}`; el.compSt.classList.remove("hidden"); el.compSt.classList.add("is-error"); }
    } finally { if (el.compSend) el.compSend.disabled = false; }
  });
  el.rawCopy?.addEventListener("click", async () => { await bridge.copyText(JSON.stringify(state.snap || {}, null, 2)); showToast("Copied snapshot JSON"); });
  el.lbClose?.addEventListener("click", closeLightbox);
  el.lb?.addEventListener("click", (ev) => { if (ev.target === el.lb) closeLightbox(); });
  $("qs-copy-slash")?.addEventListener("click", async () => { await bridge.copyText("/fleet"); showToast("Copied /fleet"); });
  $("qs-copy-cli")?.addEventListener("click", async () => { await bridge.copyText('agyis fleet start --title "Wave Fleet"'); showToast("Copied CLI command"); });
  $("empty-retry")?.addEventListener("click", () => pollOnce());
  el.wsClear?.addEventListener("click", () => { state.workspaceFilter = ""; el.wsStrip?.classList.add("hidden"); state.etag = ""; pollOnce(); });

  const unsubWs = bridge.onWorkspaceChange((uris) => {
    state.workspaceFilter = uris[0] || "";
    if (el.wsStrip && el.wsLabel) { el.wsLabel.textContent = state.workspaceFilter ? `Workspace: ${state.workspaceFilter}` : ""; el.wsStrip.classList.toggle("hidden", !state.workspaceFilter); }
    state.etag = ""; pollOnce();
  });
  const unsubFocus = bridge.onFocusFleet((p) => {
    if (p.fleetId && p.fleetId !== state.fleetId) { state.fleetId = String(p.fleetId); state.etag = ""; state.lastSeq = 0; pollOnce(); }
    if (p.tab) switchTab(String(p.tab));
    if (p.seq) jumpToSeq(Number(p.seq));
  });
  const onVis = () => { if (!doc.hidden) pollOnce().then(schedulePoll); };
  const onEsc = (ev) => { if (ev?.key === "Escape") closeLightbox(); };
  doc?.addEventListener?.("visibilitychange", onVis);
  win?.addEventListener?.("keydown", onEsc);
  if (autoPoll) pollOnce().then(schedulePoll);

  return {
    state, applySnapshot, pollOnce, switchTab, jumpToSeq, nextPollDelayMs,
    destroy() {
      state.destroyed = true; if (state.pollTimer) clearTimeout(state.pollTimer); if (state.toastTimer) clearTimeout(state.toastTimer);
      graphCtrl.destroy(); unsubWs(); unsubFocus();
      doc?.removeEventListener?.("visibilitychange", onVis); win?.removeEventListener?.("keydown", onEsc);
    },
  };
}

return { createFleetBoardApp, formatTaskDesc };
});
