// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Arafat Zahan (@kuasha420)
// Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
// Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

(function () {
  "use strict";

  var MAX_CACHE_ENTRIES = 16, MAX_LIST_ROWS = 100, AUTO_REFRESH_MS = 15000, STATE_DEDUPE_TTL_MS = 15000, RE_SEARCH_DEBOUNCE_MS = 180;
  var BOARD_URI = "sidecar://agyis-harness/fleet_board/";
  var TAB_ORDER = ["fleet", "fleet_cloud", "re", "mcp", "obligations", "policy"];
  var VALID_TABS = { fleet: true, fleet_cloud: true, re: true, mcp: true, obligations: true, policy: true };
  var responseCache = new Map(), activeTab = "fleet", autoTimer = null, reQuery = "", reSearchTimer = null, refreshSeq = 0, activeRefreshCtrl = null, fleetLiveContainer = null, liveBoardHttpUrl = "";

  var ROUTES = {
    summary: "/api/watchtower/summary",
    re: "/api/watchtower/re-overlay?limit=100",
    mcp: "/api/watchtower/mcp-telemetry",
    fleet: "/api/watchtower/fleet",
    fleet_cloud: "/api/v2/watchtower/state",
    obligations: "/api/watchtower/obligations",
    policy: "/api/watchtower/policy"
  };

  var $ = function (id) { return document.getElementById(id); };
  var el = {
    portBadge: $("wt-port-badge"), version: $("wt-version"), fleetBoardLink: $("wt-fleet-board-link"),
    fleetBoardBadge: $("wt-fleet-board-badge"), themeToggle: $("wt-theme-toggle"), themeLabel: $("wt-theme-label"),
    refresh: $("wt-refresh"), auto: $("wt-auto"), status: $("wt-status"), updated: $("wt-updated"),
    reSearch: $("re-search-input"), reSearchClear: $("re-search-clear"), reBody: $("panel-re-body"),
    kpiConvos: $("kpi-convos"), kpiReNamed: $("kpi-re-named"), kpiReUnknowns: $("kpi-re-unknowns"),
    kpiMcpSaved: $("kpi-mcp-saved"), kpiObligations: $("kpi-obligations"), kpiFleet: $("kpi-fleet"),
    tcFleet: $("wt-tc-fleet"), tcFleetCloud: $("wt-tc-fleet-cloud"), tcRe: $("wt-tc-re"), tcObligations: $("wt-tc-obligations"),
    panels: { re: $("panel-re"), mcp: $("panel-mcp"), fleet: $("panel-fleet"), fleet_cloud: $("panel-fleet-cloud"), obligations: $("panel-obligations"), policy: $("panel-policy") }
  };

  if (el.portBadge && typeof window !== "undefined" && window.location) el.portBadge.textContent = "RO :" + (window.location.port || "40624");

  function setStatus(msg, isError) {
    if (!el.status) return;
    el.status.textContent = msg;
    el.status.classList.toggle("is-error", Boolean(isError));
  }

  function isSafeLoopbackHttpUrl(raw) {
    return typeof raw === "string" && /^http:\/\/(?:127\.0\.0\.1|localhost|\[::1\]):\d{1,5}\/?$/.test(raw.trim());
  }

  function isStandaloneBrowser() {
    if (typeof window === "undefined" || !window.location) return false;
    var proto = String(window.location.protocol || "").toLowerCase();
    return proto === "http:" || proto === "https:";
  }

  function applyFleetBoardHref(linkEl) {
    if (!linkEl) return;
    if (isStandaloneBrowser() && isSafeLoopbackHttpUrl(liveBoardHttpUrl)) {
      linkEl.href = liveBoardHttpUrl;
      linkEl.target = "_blank";
      linkEl.rel = "noopener noreferrer";
      if (typeof linkEl.setAttribute === "function") {
        linkEl.setAttribute("target", "_blank");
        linkEl.setAttribute("rel", "noopener noreferrer");
        linkEl.setAttribute("data-board-uri", BOARD_URI);
      }
      linkEl.title = "Open live Fleet Board (" + liveBoardHttpUrl + ") · Sidecar URI: " + BOARD_URI;
    } else {
      linkEl.href = BOARD_URI;
      linkEl.target = "";
      linkEl.rel = "";
      if (typeof linkEl.removeAttribute === "function") {
        linkEl.removeAttribute("target");
        linkEl.removeAttribute("rel");
      }
      linkEl.title = "Open native Fleet Board Aux Pane (" + BOARD_URI + ")";
    }
  }

  function updateLiveBoardHttpUrl(rawUrl) {
    liveBoardHttpUrl = isSafeLoopbackHttpUrl(rawUrl) ? String(rawUrl).trim() : "";
    applyFleetBoardHref(el.fleetBoardLink);
    var cardLink = $("wt-fc-board-link");
    if (cardLink) applyFleetBoardHref(cardLink);
  }

  function syncThemeUi() {
    var root = typeof document !== "undefined" ? document.documentElement : null;
    var isLight = Boolean(root && root.dataset && root.dataset.theme === "light");
    var palette = String((root && root.dataset && root.dataset.agyisPalette) || "xray").toLowerCase();
    var label;
    if (palette === "crimson") label = isLight ? "Porcelain Carmine" : "Obsidian Crimson";
    else if (palette === "aegis") label = isLight ? "Orbital Aegis Light" : "Orbital Aegis Dark";
    else label = isLight ? "Clinical Lightbox" : "Radiograph Obsidian";
    if (el.themeToggle) el.themeToggle.textContent = isLight ? "Dark" : "Light";
    if (el.themeLabel) el.themeLabel.textContent = label;
  }

  function syncStickyHeaderOffset() {
    if (typeof document === "undefined" || !document.documentElement || !document.documentElement.style) return;
    var hdr = typeof document.querySelector === "function" ? document.querySelector(".wt-header") : null;
    if (!hdr || typeof hdr.getBoundingClientRect !== "function") return;
    var h = Math.floor(hdr.getBoundingClientRect().height || 0);
    if (h > 0 && typeof document.documentElement.style.setProperty === "function") {
      document.documentElement.style.setProperty("--wt-header-h", h + "px");
    }
  }

  function cacheSet(key, value) {
    if (responseCache.has(key)) responseCache.delete(key);
    while (responseCache.size >= MAX_CACHE_ENTRIES) {
      var oldest = responseCache.keys().next().value;
      responseCache.delete(oldest);
    }
    responseCache.set(key, { value: value, at: Date.now() });
  }

  function makeEl(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function replaceKids(node, kids) {
    if (!node) return;
    if (typeof node.replaceChildren === "function") { node.replaceChildren.apply(node, kids); return; }
    while (node.firstChild && typeof node.removeChild === "function") node.removeChild(node.firstChild);
    node.textContent = "";
    if (Array.isArray(node.children)) node.children.length = 0;
    for (var i = 0; i < kids.length; i++) node.appendChild(kids[i]);
  }

  function clearNode(node) { replaceKids(node, []); }
  function appendKids(parent, kids) { for (var i = 0; i < kids.length; i++) if (kids[i]) parent.appendChild(kids[i]); return parent; }
  function makeCard(title) { return appendKids(makeEl("div", "wt-card"), [makeEl("h2", "", title)]); }
  function makePill(text, tone) { return makeEl("span", "wt-pill" + (tone ? " " + tone : ""), text); }

  function copyText(text, btn, idleLabel) {
    if (!text) return;
    var flash = function () { if (btn) { btn.textContent = "Copied!"; setTimeout(function () { btn.textContent = idleLabel || "Copy"; }, 1200); } };
    if (typeof navigator !== "undefined" && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      try {
        var res = navigator.clipboard.writeText(text);
        if (res && typeof res.then === "function") res.then(flash).catch(function () {}); else flash();
        return;
      } catch (_) {}
    }
    if (typeof document !== "undefined" && typeof document.execCommand === "function" && document.body) {
      try {
        var ta = document.createElement("textarea");
        ta.value = text;
        if (ta.style) { ta.style.position = "fixed"; ta.style.opacity = "0"; }
        document.body.appendChild(ta);
        if (typeof ta.focus === "function") ta.focus();
        if (typeof ta.select === "function") ta.select();
        document.execCommand("copy");
        if (typeof document.body.removeChild === "function") document.body.removeChild(ta);
        flash();
      } catch (_) {}
    }
  }

  function makeCopyButton(cmdText, label) {
    var btnLabel = label || "Copy", btn = makeEl("button", "wt-btn wt-btn-sm", btnLabel);
    btn.type = "button";
    btn.setAttribute("data-testid", "wt-copy-cmd");
    btn.setAttribute("data-copy-cmd", cmdText);
    btn.addEventListener("click", function () { copyText(cmdText, btn, btnLabel); });
    return btn;
  }

  function makeEmptyQuickstartCard(badgeText, titleText, copyBody, quickstarts, cardId) {
    var card = appendKids(makeEl("div", "wt-empty-card"), [
      makeEl("span", "wt-empty-badge", badgeText),
      makeEl("h3", "wt-empty-title", titleText),
      makeEl("p", "wt-empty-copy", copyBody)
    ]);
    if (cardId) card.id = cardId;
    (quickstarts || []).forEach(function (qs) {
      card.appendChild(appendKids(makeEl("div", "wt-qs-blk"), [
        makeEl("div", "wt-qs-lbl", qs.label),
        appendKids(makeEl("div", "wt-qs-row"), [makeEl("code", "", qs.cmd), makeCopyButton(qs.cmd, "Copy")])
      ]));
    });
    return card;
  }

  function setTabCount(badgeEl, text, toneCls) {
    if (!badgeEl) return;
    badgeEl.textContent = text ? String(text) : "";
    badgeEl.className = text ? ("tab-count" + (toneCls ? " " + toneCls : "")) : "tab-count hidden";
  }

  function updateHiveBadges(af, asw, on, tot) {
    var txt = af + "F · " + asw + "S" + (tot > 0 ? (" · " + on + "/" + tot) : "");
    if (el.fleetBoardBadge) el.fleetBoardBadge.textContent = txt;
    if (el.fleetBoardLink && el.fleetBoardLink.classList) el.fleetBoardLink.classList.toggle("has-live", af > 0 || asw > 0 || on > 0);
    if (af > 0 || asw > 0) setTabCount(el.tcFleetCloud, af + "F · " + asw + "S", "tab-count-ok");
    else if (tot > 0) setTabCount(el.tcFleetCloud, on + "/" + tot, on === tot ? "tab-count-ok" : "tab-count-pri");
    else setTabCount(el.tcFleetCloud, "", "");
  }

  function updatePulseTabBadge(st) {
    if (!st || typeof st !== "object") return;
    var cnt = st.counts || {}, p0 = Number(cnt.p0 || 0), pri = Number(cnt.priority || 0);
    if (p0 > 0) setTabCount(el.tcFleet, p0 + " P0", "tab-count-crit");
    else if (pri > 0) setTabCount(el.tcFleet, String(pri), "");
    else setTabCount(el.tcFleet, "", "");
  }

  function makeScaleFill(cls, pct) {
    var fill = makeEl("div", cls), clamped = Math.max(0, Math.min(100, Number(pct || 0)));
    fill.style.transform = "scaleX(" + (clamped / 100).toFixed(3) + ")";
    fill.setAttribute("data-pct", clamped.toFixed(1) + "%");
    return fill;
  }

  function makeHwMini(label, ratio, tip) {
    var clamped = Math.max(0, Math.min(1, Number(ratio || 0)));
    var tone = clamped >= 0.88 ? "hw-err" : (clamped >= 0.7 ? "hw-warn" : "hw-ok");
    var fill = makeEl("span", "wt-hw-fill " + tone);
    fill.style.transform = "scaleX(" + clamped.toFixed(3) + ")";
    var wrap = appendKids(makeEl("span", "wt-hw-mini"), [makeEl("span", "", label), appendKids(makeEl("span", "wt-hw-track"), [fill])]);
    if (tip) wrap.title = tip;
    return wrap;
  }

  function buildNodeHwBars(n) {
    var bars = [], cores = Number(n.cpu_cores || 0), loadNum = parseFloat(String(n.cpu_load || "").split(/[\s,]+/)[0]);
    if (cores > 0 && isFinite(loadNum) && loadNum >= 0) bars.push(makeHwMini("CPU", Math.min(1, loadNum / cores), "Load " + loadNum.toFixed(2) + " / " + cores + "c"));
    if (n.ram_used_mb != null && Number(n.ram_total_mb || 0) > 0) bars.push(makeHwMini("RAM", Math.min(1, Number(n.ram_used_mb) / Number(n.ram_total_mb)), (n.ram_used_mb / 1024).toFixed(1) + "/" + (n.ram_total_mb / 1024).toFixed(1) + "G"));
    var dm = /\((\d+(?:\.\d+)?)%\)/.exec(String(n.disk_root || ""));
    if (dm && isFinite(Number(dm[1]))) bars.push(makeHwMini("DSK", Number(dm[1]) / 100, "Disk " + n.disk_root));
    return bars.length ? appendKids(makeEl("div", "wt-hw-bars"), bars) : null;
  }

  function makeTable(headers, rows) {
    var table = makeEl("table", "wt-table"), thead = makeEl("thead"), hrow = makeEl("tr"), tbody = makeEl("tbody");
    headers.forEach(function (h) { hrow.appendChild(makeEl("th", "", h)); });
    thead.appendChild(hrow);
    rows.slice(0, MAX_LIST_ROWS).forEach(function (cells) {
      var tr = makeEl("tr");
      cells.forEach(function (cell) {
        var td = makeEl("td");
        if (cell && typeof cell === "object" && cell.nodeType) td.appendChild(cell);
        else td.textContent = (cell === undefined || cell === null || cell === "") ? "-" : String(cell);
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    return appendKids(makeEl("div", "wt-table-wrap"), [appendKids(table, [thead, tbody])]);
  }

  function statusTone(raw) {
    var st = String(raw || "").toLowerCase();
    if (/^(done|completed|verified|pass|resolved|enabled|active)$/.test(st)) return "pass";
    if (/^(failed|fail|error|blocked)$/.test(st)) return "fail";
    return "warn";
  }

  function fetchSection(key, bypassCache, signal) {
    var url = ROUTES[key], cacheKey = key;
    if (key === "re" && reQuery) { url = ROUTES.re + "&q=" + encodeURIComponent(reQuery); cacheKey = "re:" + reQuery; }
    if (!url) return Promise.reject(new Error("Unknown route: " + key));
    if (!bypassCache) {
      var entry = responseCache.get(cacheKey);
      if (entry && (key !== "fleet_cloud" || (Date.now() - entry.at) < STATE_DEDUPE_TTL_MS)) return Promise.resolve(entry.value);
    }
    var opts = { credentials: "same-origin", headers: { Accept: "application/json" } };
    if (signal) opts.signal = signal;
    return fetch(url, opts)
      .then(function (resp) { if (!resp.ok) throw new Error("HTTP " + resp.status + " on " + url); return resp.json(); })
      .then(function (data) { cacheSet(cacheKey, data); return data; });
  }

  function renderSummary(data) {
    if (!data || typeof data !== "object") return;
    if (el.version && data.version) el.version.textContent = "v" + data.version;
    if (el.kpiConvos) el.kpiConvos.textContent = String(Number(data.conversations_count || 0));
    var reCounts = data.re_counts || {}, reNamed = Number(reCounts.annotations || 0), reUnk = Number(reCounts.unknowns_open || 0);
    if (el.kpiReNamed) el.kpiReNamed.textContent = String(reNamed);
    if (el.kpiReUnknowns) el.kpiReUnknowns.textContent = String(reUnk);
    setTabCount(el.tcRe, reUnk > 0 ? (reUnk + "?") : (reNamed > 0 ? String(reNamed) : ""), reUnk > 0 ? "tab-count-pri" : "");
    var mcp = data.mcp_savings || {}, ob = data.obligation_coverage || {}, obPct = Number(ob.coverage_pct || 0);
    if (el.kpiMcpSaved) el.kpiMcpSaved.textContent = Number(mcp.saved_pct || 0).toFixed(1) + "%";
    if (el.kpiObligations) el.kpiObligations.textContent = obPct.toFixed(1) + "%";
    setTabCount(el.tcObligations, Number(ob.total || 0) > 0 ? (Math.round(obPct) + "%") : "", obPct >= 90 ? "tab-count-ok" : "");
    if (el.kpiFleet) el.kpiFleet.textContent = String(Number(data.fleet_active_count || 0));
    var fbs = data.fleet_board_summary;
    if (fbs && typeof fbs === "object") {
      updateHiveBadges(Number(fbs.active_fleets || 0), Number(fbs.active_subswarms || 0), Number(fbs.reachable_nodes || 0), Number(fbs.total_nodes || 0));
      if (Object.prototype.hasOwnProperty.call(fbs, "board_http_url")) updateLiveBoardHttpUrl(fbs.board_http_url);
    }
    if (el.updated) el.updated.textContent = "Updated " + new Date().toLocaleTimeString();
  }

  function renderRePanel(data) {
    var container = el.reBody || el.panels.re;
    clearNode(container);
    if (!data || !data.available) {
      container.appendChild(makeEmptyQuickstartCard(
        "RE OVERLAY", "No RE Overlay Database Found",
        "Initialize a cleanroom .dirtyroom/dirtyroom.db overlay to track named symbols, structs, unknowns, and working sets.",
        [{ label: "Scaffold RE Workspace", cmd: "agyis re init" }]
      ));
      return;
    }
    var counts = data.counts || {}, annotations = Array.isArray(data.annotations) ? data.annotations : [];
    var structs = Array.isArray(data.structs) ? data.structs : [], unknowns = Array.isArray(data.unknowns) ? data.unknowns : [];
    var workingSet = Array.isArray(data.working_set) ? data.working_set : [];
    container.appendChild(makeEl("div", "wt-sub-note",
      "Annotations: " + annotations.length + "/" + Number(counts.annotations || annotations.length)
      + " · Structs: " + structs.length + "/" + Number(counts.structs || structs.length)
      + " · Unknowns: " + unknowns.length + " (" + Number(counts.unknowns_open || 0) + " open)"
      + " · Working Set: " + workingSet.length + "/" + Number(counts.working_set || workingSet.length)
      + (reQuery ? " · filter: \"" + reQuery + "\"" : "")
    ));
    var annRows = annotations.map(function (a) { return [makeEl("span", "wt-mono", a.va || "-"), a.symbol_name || "-", makePill(a.confidence || "inferred", a.confidence === "confirmed" || a.confidence === "verified" ? "pass" : "warn"), a.binary_name || "-", a.summary || ""]; });
    var stRows = structs.map(function (s) { return [makeEl("span", "wt-mono", s.name || "-"), makeEl("span", "wt-mono", Number(s.size_bytes || 0) + " B"), makeEl("span", "wt-mono", String(Number(s.field_count || 0))), s.notes || ""]; });
    var unkRows = unknowns.map(function (u) { var st = String(u.status || "open"); return [makeEl("span", "wt-mono", u.id || "-"), makeEl("span", "wt-mono", u.va || "-"), makePill(st, statusTone(st)), u.question || u.summary || "", u.resolution || ""]; });
    var wsRows = workingSet.map(function (w) { return [makeEl("span", "wt-mono", w.va || "-"), makePill(w.tool || "tool", ""), makeEl("span", "wt-mono", w.binary_name || "-"), makeEl("span", "wt-mono", w.cache_path || "-"), w.summary || ""]; });
    appendKids(container, [
      appendKids(makeCard("Named Annotations (" + annotations.length + ")"), [annRows.length ? makeTable(["VA", "Symbol", "Confidence", "Binary", "Summary"], annRows) : makeEl("div", "wt-empty", "No annotations matched.")]),
      appendKids(makeCard("Structs (" + structs.length + ")"), [stRows.length ? makeTable(["Name", "Size", "Fields", "Notes"], stRows) : makeEl("div", "wt-empty", "No structs recorded.")]),
      appendKids(makeCard("Unknowns (" + unknowns.length + ")"), [unkRows.length ? makeTable(["ID", "VA", "Status", "Question", "Resolution"], unkRows) : makeEl("div", "wt-empty", "No open or resolved unknowns.")]),
      appendKids(makeCard("Working Set (" + workingSet.length + ")"), [wsRows.length ? makeTable(["VA", "Tool", "Binary", "Cache Path", "Summary"], wsRows) : makeEl("div", "wt-empty", "No working set entries recorded.")])
    ]);
  }

  function renderPricingRefTable(pricingRef) {
    var qCard = makeCard("Empirical Quota Pricing (Helium / Neon / Carbon 3x)");
    if (!pricingRef || typeof pricingRef !== "object") { qCard.appendChild(makeEl("div", "wt-empty", "No pricing reference available.")); return qCard; }
    var metaParts = [];
    if (pricingRef.paid_pro_gemini_5h_usd !== undefined) metaParts.push("Pro Gemini 5h: $" + Number(pricingRef.paid_pro_gemini_5h_usd).toFixed(2));
    if (pricingRef.paid_pro_3p_5h_usd !== undefined) metaParts.push("Pro 3P 5h: $" + Number(pricingRef.paid_pro_3p_5h_usd).toFixed(2));
    if (pricingRef.ultra_20x_gemini_5h_usd !== undefined) metaParts.push("Ultra 20x Gemini 5h: $" + Number(pricingRef.ultra_20x_gemini_5h_usd).toFixed(2));
    if (pricingRef.ultra_20x_3p_5h_usd !== undefined) metaParts.push("Ultra 20x 3P 5h: $" + Number(pricingRef.ultra_20x_3p_5h_usd).toFixed(2));
    if (pricingRef.carbon_surcharge_flag) metaParts.push("Carbon Surcharge: " + pricingRef.carbon_surcharge_flag);
    if (metaParts.length) qCard.appendChild(makeEl("div", "wt-sub-note", metaParts.join(" · ")));
    var tiers = Array.isArray(pricingRef.tiers) ? pricingRef.tiers : [];
    if (tiers.length) {
      qCard.appendChild(makeTable(["Account Tier", "Basis", "Gemini (5h / wk)", "3P Claude (5h / wk)"], tiers.map(function (t) {
        var basis = String(t.basis || "measured"), cls = basis === "measured" ? "pass" : (basis === "inferred" ? "warn" : "");
        var gem5 = Number(t.gemini_5h_usd || 0) > 0 ? "$" + Number(t.gemini_5h_usd).toFixed(2) : "Weekly only";
        var gemW = Number(t.gemini_weekly_usd || 0) > 0 ? "$" + Number(t.gemini_weekly_usd).toFixed(2) : "Unmeasured";
        var tp5 = Number(t.third_party_5h_usd || 0) > 0 ? "$" + Number(t.third_party_5h_usd).toFixed(2) : "-";
        var tpW = Number(t.third_party_weekly_usd || 0) > 0 ? "$" + Number(t.third_party_weekly_usd).toFixed(2) : "-";
        return [makeEl("span", "wt-mono", t.label || t.key || "-"), makePill(basis, cls), makeEl("span", "wt-mono", gem5 + " / " + gemW), makeEl("span", "wt-mono", tp5 + " / " + tpW)];
      })));
    }
    var models = Array.isArray(pricingRef.models) ? pricingRef.models : [];
    if (!models.length) { qCard.appendChild(makeEl("div", "wt-empty", "No model pricing rows.")); return qCard; }
    qCard.appendChild(makeTable(["Model Family", "Input / 1M", "Output / 1M", "Surcharge"], models.map(function (m) {
      var flag = m.surcharge_flag || "", is3x = flag.toLowerCase().indexOf("3x") !== -1 || flag.toLowerCase().indexOf("carbon") !== -1;
      return [makeEl("span", "wt-mono", m.family || "-"), makeEl("span", "wt-mono", "$" + Number(m.input_per_m || 0).toFixed(2)), makeEl("span", "wt-mono", "$" + Number(m.output_per_m || 0).toFixed(2)), flag ? makePill(flag, is3x ? "warn" : "pass") : makePill("standard", "pass")];
    })));
    return qCard;
  }

  function renderMcpPanel(data) {
    var panel = el.panels.mcp;
    clearNode(panel);
    var card = makeCard("MCP Output Pruning Savings");
    if (!data || !data.available) {
      card.appendChild(makeEl("div", "wt-empty", "No MCP pruner telemetry recorded yet."));
    } else {
      card.appendChild(makeEl("div", "wt-sub-note",
        "Saved " + Number(data.saved_bytes || 0).toLocaleString() + " B (" + Number(data.saved_pct || 0).toFixed(1) + "%) · "
        + Number(data.est_tokens_saved || 0).toLocaleString() + " est. tokens · " + Number(data.spills_prevented || 0) + " spill(s) prevented."
      ));
      (Array.isArray(data.by_tool) ? data.by_tool : []).slice(0, 12).forEach(function (t) {
        var pct = Math.max(0, Math.min(100, Number(t.saved_pct || 0)));
        card.appendChild(appendKids(makeEl("div", "wt-bar-row"), [
          makeEl("span", "wt-mono", t.tool || t.name || "tool"),
          appendKids(makeEl("div", "wt-bar-track"), [makeScaleFill("wt-bar-fill", pct)]),
          makeEl("span", "wt-mono", pct.toFixed(1) + "%")
        ]));
      });
    }
    panel.appendChild(card);
    if (data && data.pricing_ref) panel.appendChild(renderPricingRefTable(data.pricing_ref));
  }

  function handleLiveWatchtowerState(st) {
    if (!st || typeof st !== "object") return;
    cacheSet("fleet_cloud", st);
    updatePulseTabBadge(st);
    if (fleetLiveContainer && typeof fleetLiveContainer.querySelector === "function" && st.macro && typeof st.macro === "object") {
      var mv = fleetLiveContainer.querySelector(".wt-macro-verdict");
      if (mv && st.macro.verdict) mv.title = String(st.macro.verdict);
      var mf = fleetLiveContainer.querySelector(".wt-focus-pill");
      if (mf && st.macro.focus) mf.title = String(st.macro.focus);
    }
    var fc = st.fleet_cloud && typeof st.fleet_cloud === "object" ? st.fleet_cloud : null;
    if (fc) {
      var bs = fc.board_summary || {}, sw = fc.sub_swarms || {}, s = fc.summary || {};
      updateHiveBadges(Number(bs.active_fleets || 0), Number(sw.active_subswarms || 0), Number(s.reachable_nodes || 0), Array.isArray(fc.nodes) ? fc.nodes.length : Number(s.total_nodes || 0));
      if (Object.prototype.hasOwnProperty.call(fc, "board_http_url")) updateLiveBoardHttpUrl(fc.board_http_url);
    }
  }

  function unmountWatchtowerFleet() {
    if (fleetLiveContainer && typeof window !== "undefined" && window.AgyisHudFleet && typeof window.AgyisHudFleet.unmount === "function") {
      try { window.AgyisHudFleet.unmount(fleetLiveContainer); } catch (_) {}
    }
    fleetLiveContainer = null;
  }

  function renderFleetPanel(data) {
    var panel = el.panels.fleet;
    unmountWatchtowerFleet();
    clearNode(panel);
    if (data && typeof data === "object" && Object.prototype.hasOwnProperty.call(data, "board_http_url")) {
      updateLiveBoardHttpUrl(data.board_http_url);
    }
    if (typeof window !== "undefined" && window.AgyisHudFleet && typeof window.AgyisHudFleet.mount === "function") {
      var liveCard = makeCard("Pulse & DAG · 0-Token Live Triage");
      liveCard.className = "wt-card wt-fleet-live-card";
      var liveHost = makeEl("div", "wt-fleet-live-host");
      liveHost.id = "wt-fleet-live-mount";
      liveCard.appendChild(liveHost);
      panel.appendChild(liveCard);
      fleetLiveContainer = liveHost;
      if (activeTab === "fleet") window.AgyisHudFleet.mount(liveHost, { baseUrl: "", onState: handleLiveWatchtowerState });
    }
    var dagCard = makeCard("Barrier DAG"), dag = (data && data.dag) || {}, barriers = Array.isArray(dag.barriers) ? dag.barriers : [];
    if (barriers.length) {
      var bGrid = makeEl("div", "wt-barrier-grid");
      barriers.forEach(function (b) {
        var bState = String(b.state || "pending");
        bGrid.appendChild(appendKids(makeEl("div", "wt-barrier-card"), [
          appendKids(makeEl("div", "wt-barrier-head"), [makeEl("span", "wt-mono", b.phase || "phase"), makePill(bState, statusTone(bState))]),
          makeEl("div", "wt-barrier-meta", "barrier: " + (b.barrier || "all_pass") + " · tasks: " + Number(b.task_count || 0))
        ]));
      });
      dagCard.appendChild(bGrid);
    }
    var nodeRows = (Array.isArray(dag.nodes) ? dag.nodes : []).map(function (n) {
      var st = String(n.status || "pending"), deps = Array.isArray(n.depends_on) ? n.depends_on : (Array.isArray(n.deps) ? n.deps : []);
      var cidNode = n.conversation_id ? (function () { var a = makeEl("a", "wt-mono wt-cid-link", String(n.conversation_id).slice(0, 12)); a.href = "/?id=" + encodeURIComponent(String(n.conversation_id)); return a; })() : "-";
      return [makeEl("span", "wt-mono", n.id || n.name || "-"), makePill(st, statusTone(st)), deps.length ? deps.join(", ") : "-", n.barrier_group || n.phase || "-", cidNode];
    });
    dagCard.appendChild(nodeRows.length ? makeTable(["Node", "Status", "Depends On", "Barrier", "CID"], nodeRows) : makeEl("div", "wt-empty", "No active teamwork manifest DAG."));
    panel.appendChild(dagCard);

    var subs = (data && Array.isArray(data.subagents)) ? data.subagents : [], subCard = makeCard("Local Subagents & Sessions (" + subs.length + ")");
    var subRows = subs.map(function (s) {
      var cidStr = String(s.id || ""), cidCell = cidStr ? (function () { var a = makeEl("a", "wt-mono wt-cid-link", cidStr.slice(0, 12)); a.href = "/?id=" + encodeURIComponent(cidStr); a.title = "Open " + cidStr + " in Trajectory Playback"; return a; })() : makeEl("span", "wt-mono", "-");
      var parentCell = s.parent_id ? (function () { var pid = String(s.parent_id), p = makeEl("a", "wt-mono wt-cid-link", pid.slice(0, 12)); p.href = "/?id=" + encodeURIComponent(pid); p.title = "Open parent " + pid; return p; })() : "-";
      return [cidCell, makePill(s.role || (s.is_subagent ? "subagent" : "session"), s.is_subagent ? "" : "pass"), parentCell, makePill(s.status || "active", statusTone(s.status || "active")), s.display_title || s.summary || ""];
    });
    subCard.appendChild(subRows.length ? makeTable(["CID", "Role", "Parent", "Status", "Summary"], subRows) : makeEl("div", "wt-empty", "No active subagents."));
    panel.appendChild(subCard);
  }

  function renderObligationsPanel(data) {
    var panel = el.panels.obligations;
    clearNode(panel);
    if (!data || !data.available) {
      panel.appendChild(makeEmptyQuickstartCard("OBLIGATIONS", "No Cleanroom Obligation Ledger Found", "Generate an REA 6.9.0 4-vector obligation ledger to track static, golden, runtime, and cleanroom verification.", [{ label: "Verify Cleanroom Suite", cmd: "agyis verify --spec" }]));
      return;
    }
    var card = makeCard("Cleanroom Obligation Coverage (REA 6.9.0)"), vec = data.vectors || {};
    card.appendChild(makeEl("div", "wt-sub-note",
      "Verified " + Number(data.verified || 0) + "/" + Number(data.total_obligations || 0) + " (" + Number(data.coverage_pct || 0).toFixed(1) + "%) · "
      + "V1=" + Number(vec.v1_static || 0) + " V2=" + Number(vec.v2_golden || 0) + " V3=" + Number(vec.v3_runtime || 0) + " V4=" + Number(vec.v4_cleanroom || 0)
    ));
    var rows = (Array.isArray(data.items) ? data.items : []).map(function (item) {
      var verSt = item.verifier_status || item.status || "open";
      return [makeEl("span", "wt-mono", item.obligation_id || item.id || "-"), makePill(verSt, statusTone(item.status || verSt)), item.layer || item.vector || "-", makeEl("span", "wt-mono", item.location || item.spec_path || "-"), item.title || item.summary || ""];
    });
    card.appendChild(rows.length ? makeTable(["ID", "Verifier", "Layer", "Location", "Description"], rows) : makeEl("div", "wt-empty", "Ledger has no items."));
    panel.appendChild(card);
  }

  function renderPolicyPanel(data) {
    var panel = el.panels.policy;
    clearNode(panel);
    var polCard = makeCard("Policy (.agyis/policy.toml)");
    polCard.appendChild(data && data.policy_available ? makeEl("pre", "wt-pre", JSON.stringify(data.policy || {}, null, 2)) : makeEl("div", "wt-empty", "No .agyis/policy.toml configured (defaults active)."));
    var cronCard = makeCard("Registered Automations (sidecars/)");
    var rows = ((data && Array.isArray(data.automations)) ? data.automations : []).map(function (a) {
      return [makeEl("span", "wt-mono", a.id || "-"), a.title || "-", makeEl("span", "wt-mono", a.schedule || "-"), makePill(a.disabled ? "disabled" : "enabled", a.disabled ? "warn" : "pass")];
    });
    cronCard.appendChild(rows.length ? makeTable(["ID", "Title", "Schedule", "State"], rows) : makeEl("div", "wt-empty", "No sidecar automations found."));
    appendKids(panel, [polCard, cronCard]);
  }

  function formatTokCompact(n) {
    var v = Number(n || 0);
    return (!isFinite(v) || v <= 0) ? "0" : (v >= 1e6 ? (v / 1e6).toFixed(1) + "M" : (v >= 1e3 ? (v / 1e3).toFixed(1) + "k" : String(Math.round(v))));
  }

  function renderFleetCloudPanel(data) {
    var panel = el.panels.fleet_cloud;
    if (!panel) return;
    clearNode(panel);
    if (data && typeof data === "object") updatePulseTabBadge(data);
    var fc = (data && data.fleet_cloud && typeof data.fleet_cloud === "object") ? data.fleet_cloud : null;
    if (!fc) { panel.appendChild(appendKids(makeCard("Fleet & Cloud Control Plane"), [makeEl("div", "wt-empty", "Fleet & Cloud telemetry unavailable.")])); return; }
    var summary = fc.summary || {}, bs = fc.board_summary || {}, sw = fc.sub_swarms || {};
    var quota = fc.quota || {}, cacheTtl = fc.cache_ttl || {}, ledger = fc.anchor_ledger || {};
    var remPct = quota.remaining_pct != null ? Number(quota.remaining_pct) : null, qDec = String(quota.decision || "unknown");
    var qTone = qDec === "block" ? "fail" : (/soft_warn|allow_forced/.test(qDec) ? "warn" : (quota.available ? "pass" : ""));
    var tp = cacheTtl.third_party_ttl && typeof cacheTtl.third_party_ttl === "object" ? cacheTtl.third_party_ttl : null;
    var fk = cacheTtl.fork_cold_prefill && Number(cacheTtl.fork_cold_prefill.context_tokens || 0) > 0 ? cacheTtl.fork_cold_prefill : null;
    var fkPill = (fk && fk.label) ? makePill(fk.label, "warn") : null;
    if (fkPill && fk.warning) fkPill.title = fk.warning;

    var af = Number(bs.active_fleets || 0), tf = Number(bs.total_fleets || 0), wm = Number(bs.working_members || 0), tm = Number(bs.total_members || 0);
    var asw = Number(sw.active_subswarms || 0), tsw = Number(sw.total_subswarms || 0), aswk = Number(sw.active_subworkers || 0);
    var onlineCount = Number(summary.reachable_nodes || 0), totalNodes = Array.isArray(fc.nodes) ? fc.nodes.length : Number(summary.total_nodes || 0);
    updateHiveBadges(af, asw, onlineCount, totalNodes);
    if (Object.prototype.hasOwnProperty.call(fc, "board_http_url")) updateLiveBoardHttpUrl(fc.board_http_url);

    var hiveCard = makeCard("Fleet & Swarm Summary");
    hiveCard.setAttribute("data-fleet-board-card", "1");
    var fbLink = makeEl("a", "wt-link", "Open Fleet Board");
    fbLink.id = "wt-fc-board-link";
    applyFleetBoardHref(fbLink);
    hiveCard.appendChild(appendKids(makeEl("div", "wt-fc-strip"), [
      appendKids(makeEl("div", "wt-fc-badges"), [
        makePill(af > 0 ? (af + "/" + tf + " active fleet" + (tf === 1 ? "" : "s")) : "0 active fleets", af > 0 ? "pass" : ""),
        tm > 0 ? makePill(wm + "/" + tm + " working", wm > 0 ? "pass" : "info") : null,
        makePill(asw + "/" + tsw + " local swarms" + (aswk > 0 ? (" · " + aswk + " active") : ""), asw > 0 ? "pass" : ""),
        makePill(onlineCount + "/" + totalNodes + " nodes", totalNodes > 0 && onlineCount === totalNodes ? "pass" : (totalNodes > 0 ? "warn" : ""))
      ]),
      appendKids(makeEl("div", "wt-fc-badges"), [makeCopyButton(BOARD_URI, "Copy URI"), fbLink])
    ]));
    if (bs.latest_fleet_title) hiveCard.appendChild(makeEl("div", "wt-sub-note", "Latest Fleet: " + bs.latest_fleet_title));
    var swarmList = Array.isArray(sw.swarms) ? sw.swarms : [];
    if (swarmList.length) {
      hiveCard.appendChild(appendKids(makeEl("div", "wt-subswarm-grid"), swarmList.slice(0, 6).map(function (item) {
        return appendKids(makeEl("div", "wt-subswarm-chip"), [
          appendKids(makeEl("div", "wt-subswarm-head"), [makeEl("span", "wt-mono", item.title || String(item.swarm_id || "").slice(0, 12) || "local swarm"), makePill(item.surface || "desktop", item.active_count > 0 ? "pass" : "info")]),
          appendKids(makeEl("div", "wt-fc-badges"), [makePill(Number(item.active_count || 0) + "/" + Number(item.total_count || 0) + " active", Number(item.active_count || 0) > 0 ? "pass" : ""), makeEl("span", "wt-mono wt-sub-note", "#" + Number(item.head || 0))])
        ]);
      })));
    }
    panel.appendChild(hiveCard);

    var qCard = makeCard("Shared Quota & 3P Cache Governance");
    qCard.appendChild(appendKids(makeEl("div", "wt-fc-strip"), [
      appendKids(makeEl("div", "wt-fc-badges"), [
        makePill(fc.configured ? "CONFIGURED" : "UNCONFIGURED", fc.configured ? "pass" : "warn"),
        fc.anchor ? makePill("Coordinator: " + fc.anchor, "") : null,
        fc.snapshot_stale ? makePill("STALE SNAPSHOT", "warn") : null
      ]),
      fc.generated_at ? makeEl("span", "wt-mono wt-sub-note", "Snapshot: " + fc.generated_at) : null
    ]));
    qCard.appendChild(appendKids(makeEl("div", "wt-fc-badges"), [
      makePill(remPct !== null ? ("Quota " + remPct.toFixed(1) + "% · " + qDec.toUpperCase()) : "Quota Unavailable", qTone),
      (quota.downgraded && quota.recommended_effort) ? makePill("Effort -> " + quota.recommended_effort, "warn") : null,
      (tp && tp.label) ? makePill(tp.label, tp.is_cold ? "fail" : (tp.state === "warning" ? "warn" : "pass")) : makePill("3P 300s-TTL: none active", ""),
      fkPill
    ]));
    if (remPct !== null) qCard.appendChild(appendKids(makeEl("div", "wt-fc-quota-bar"), [makeScaleFill("wt-fc-quota-fill" + (qTone ? " " + qTone : ""), remPct)]));
    panel.appendChild(qCard);

    if (!fc.configured) {
      panel.appendChild(makeEmptyQuickstartCard(
        "UNCONFIGURED", "Fleet & Cloud Not Configured",
        "No Ring 3 physical nodes (fleet_nodes.json) or Ring 4 cloud jobs (jobs.db) found yet. Run any command below to bootstrap your multi-host control plane.",
        [
          { label: "Start Multi-Device Fleet", cmd: "/fleet" },
          { label: "Initialize & Probe Ring 3 LAN Fleet", cmd: fc.empty_guidance || "agyis fleet init && agyis fleet status" },
          { label: "Onboard Ring 4 Remote Cloud Agent", cmd: "agyis onboard --remote-agent" }
        ], "fc-empty-state"
      ));
      return;
    }

    var nodes = Array.isArray(fc.nodes) ? fc.nodes : [];
    var nRows = nodes.map(function (n) {
      var ram = (n.ram_used_mb != null && n.ram_total_mb) ? ((n.ram_used_mb / 1024).toFixed(1) + "/" + (n.ram_total_mb / 1024).toFixed(1) + "G") : "-", rc = String(n.remote_control_daemon || "unknown"), repos = Array.isArray(n.git_repos) ? n.git_repos : [];
      var gitCell = repos.length ? appendKids(makeEl("div", "wt-fc-repo-list"), repos.slice(0, 3).map(function (r) {
        return appendKids(makeEl("div", "wt-fc-badges"), [makeEl("span", "wt-mono", (r.branch || "?") + (r.head ? "@" + r.head : "")), makePill(r.dirty ? Number(r.dirty_count || 0) + " dirty" : "clean", r.dirty ? "warn" : "pass")]);
      })) : (n.error ? String(n.error) : "-");
      var gpuDisk = (n.gpu || "none") + " · " + (n.disk_root || "unknown");
      var gpuCell = makeEl("span", "wt-mono wt-gpu-cell", gpuDisk);
      gpuCell.title = gpuDisk;
      return [
        makeEl("span", "wt-mono wt-node-name", (n.alias || "-") + (n.role ? " (" + (n.role === "anchor" ? "coordinator" : n.role) + ")" : "")),
        n.reachable ? makePill("ONLINE · " + Number(n.latency_ms || 0).toFixed(0) + "ms", "pass") : makePill("OFFLINE", "fail"),
        appendKids(makeEl("div"), [makeEl("div", "wt-mono", (n.cpu_cores ? n.cpu_cores + "c" : "-") + (n.cpu_load ? " · " + n.cpu_load : "") + " / " + ram), n.reachable ? buildNodeHwBars(n) : null]),
        gpuCell,
        appendKids(makeEl("div", "wt-fc-badges"), [makePill("rc:" + rc, rc === "active" ? "pass" : (rc === "inactive" ? "warn" : "")), makePill("LS:" + Number(n.active_ls_count || 0), "")]),
        gitCell
      ];
    });
    panel.appendChild(appendKids(makeCard("Ring 3 Physical Fleet (" + onlineCount + "/" + nodes.length + " Online)"), [nRows.length ? makeTable(["Node", "Status", "CPU / RAM", "GPU / Disk", "RC / LS", "Git"], nRows) : makeEl("div", "wt-empty", "No Ring 3 nodes cached.")]));

    var jobs = Array.isArray(fc.jobs) ? fc.jobs : [], r4s = Array.isArray((fc.ring4a || {}).sessions) ? fc.ring4a.sessions : [];
    var jRows = jobs.map(function (j) {
      var tokTxt = j.token_budget ? (formatTokCompact(j.tokens_used) + " / " + formatTokCompact(j.token_budget) + (j.token_pct != null ? " (" + j.token_pct + "%)" : "")) : formatTokCompact(j.tokens_used);
      var hSt = String((j.harvest && j.harvest.status) || "none");
      var g2 = hSt === "pass" ? makePill("PASS", "pass") : (hSt === "fail" ? makePill("FAIL", "fail") : (hSt === "pending" ? makePill("PENDING", "warn") : makeEl("span", "wt-mono", "-")));
      return [makeEl("span", "wt-mono", j.job_id || "-"), makePill(j.ring || "-", ""), makeEl("span", "wt-mono", j.target || "-"), makePill(j.status || "unknown", statusTone(j.status)), makeEl("span", "wt-mono", tokTxt), makeEl("span", "wt-mono", j.branch_or_pr || "-"), g2];
    });
    panel.appendChild(appendKids(makeCard("Ring 4A/4B Cloud Jobs & Operator Ledger (" + jobs.length + " Jobs · " + r4s.length + " R4A)"), [
      appendKids(makeEl("div", "wt-fc-badges"), [
        makePill("Gate 2 PASS: " + Number(ledger.gate2_passed || 0), "pass"),
        makePill("Gate 2 FAIL: " + Number(ledger.gate2_failed || 0), Number(ledger.gate2_failed || 0) > 0 ? "fail" : ""),
        makePill("Pending Harvest: " + Number(ledger.pending_harvest || 0), Number(ledger.pending_harvest || 0) > 0 ? "warn" : ""),
        (ledger.latest && ledger.latest.ledger_path) ? makeEl("span", "wt-mono wt-sub-note", "Latest: " + ledger.latest.ledger_path) : null
      ]),
      jRows.length ? makeTable(["Job ID", "Ring", "Target", "Status", "Tokens", "Branch / PR", "Gate 2"], jRows) : makeEl("div", "wt-empty", "No jobs recorded in jobs.db.")
    ]));
  }

  function renderTab(tab, data) {
    if (tab === "re") renderRePanel(data);
    else if (tab === "mcp") renderMcpPanel(data);
    else if (tab === "fleet") renderFleetPanel(data);
    else if (tab === "fleet_cloud") renderFleetCloudPanel(data);
    else if (tab === "obligations") renderObligationsPanel(data);
    else if (tab === "policy") renderPolicyPanel(data);
  }

  function isAbortError(err) { return Boolean(err && (err.name === "AbortError" || err.code === 20)); }
  function loadTab(tab, bypassCache, signal) { return fetchSection(tab, bypassCache, signal).then(function (data) { if (!signal || !signal.aborted) renderTab(tab, data); }); }

  function refreshAll(bypassCache) {
    if (activeRefreshCtrl) { try { activeRefreshCtrl.abort(); } catch (_) {} activeRefreshCtrl = null; }
    var seq = ++refreshSeq, ctrl = (typeof AbortController !== "undefined") ? new AbortController() : null, signal = ctrl ? ctrl.signal : null, hadError = false;
    activeRefreshCtrl = ctrl;
    setStatus("Refreshing...", false);
    Promise.all([
      fetchSection("summary", bypassCache, signal).then(function (d) { if (seq === refreshSeq) renderSummary(d); }),
      loadTab(activeTab, bypassCache, signal)
    ])
      .catch(function (err) { if (!isAbortError(err) && seq === refreshSeq) { hadError = true; setStatus(err.message || "Refresh failed", true); } })
      .finally(function () { if (seq === refreshSeq) { activeRefreshCtrl = null; if (!hadError) setStatus("Ready", false); } });
  }

  function resolveInitialTab() {
    if (typeof window === "undefined" || !window.location) return "fleet";
    try {
      var m = /[?&]tab=([a-z_]+)/i.exec(String(window.location.search || ""));
      if (m && VALID_TABS[m[1].toLowerCase()]) return m[1].toLowerCase();
      var hash = String(window.location.hash || "").replace(/^#/, "").trim().toLowerCase();
      if (hash && VALID_TABS[hash]) return hash;
    } catch (_) {}
    return "fleet";
  }

  function applyTabVisibility(tab) {
    document.querySelectorAll(".wt-tab").forEach(function (btn) {
      var isActive = btn.getAttribute("data-tab") === tab;
      btn.classList.toggle("active", isActive);
      btn.setAttribute("aria-selected", isActive ? "true" : "false");
    });
    Object.keys(el.panels).forEach(function (k) { if (el.panels[k]) el.panels[k].classList.toggle("hidden", k !== tab); });
  }

  function switchTab(tab) {
    if (!VALID_TABS[tab] || activeTab === tab) return;
    if (activeTab === "fleet" && tab !== "fleet") unmountWatchtowerFleet();
    activeTab = tab;
    applyTabVisibility(tab);
    var seq = ++refreshSeq, hadError = false;
    setStatus("Loading " + tab + "...", false);
    loadTab(tab, false, null)
      .catch(function (err) { if (!isAbortError(err) && seq === refreshSeq) { hadError = true; setStatus(err.message || "Failed to load " + tab, true); } })
      .finally(function () { if (seq === refreshSeq && !hadError) setStatus("Ready", false); });
  }

  function triggerReSearch(immediate) {
    if (reSearchTimer) { clearTimeout(reSearchTimer); reSearchTimer = null; }
    var run = function () {
      reQuery = el.reSearch ? el.reSearch.value.trim() : "";
      if (activeTab !== "re") return;
      var seq = ++refreshSeq, hadError = false;
      setStatus("Searching RE...", false);
      loadTab("re", true, null)
        .catch(function (err) { if (!isAbortError(err) && seq === refreshSeq) { hadError = true; setStatus(err.message || "RE search failed", true); } })
        .finally(function () { if (seq === refreshSeq && !hadError) setStatus("Ready", false); });
    };
    if (immediate) run(); else reSearchTimer = setTimeout(run, RE_SEARCH_DEBOUNCE_MS);
  }

  if (el.themeToggle) {
    el.themeToggle.addEventListener("click", function () {
      var root = typeof document !== "undefined" ? document.documentElement : null;
      if (!root || !root.dataset) return;
      root.dataset.theme = root.dataset.theme === "light" ? "dark" : "light";
      syncThemeUi();
    });
  }
  if (typeof MutationObserver === "function" && typeof document !== "undefined" && document.documentElement) {
    try { new MutationObserver(syncThemeUi).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "data-agyis-palette"] }); } catch (_) {}
  }

  document.querySelectorAll(".wt-tab").forEach(function (btn) {
    btn.addEventListener("click", function () { var tab = btn.getAttribute("data-tab"); if (tab) switchTab(tab); });
  });

  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("keydown", function (ev) {
      if (!ev || ev.defaultPrevented || ev.isComposing || !ev.altKey || ev.ctrlKey || ev.metaKey) return;
      var tgt = ev.target, tag = tgt ? String(tgt.tagName || "").toUpperCase() : "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (tgt && tgt.isContentEditable)) return;
      if (/^[1-6]$/.test(String(ev.key || ""))) {
        var targetTab = TAB_ORDER[Number(ev.key) - 1];
        if (targetTab) { if (typeof ev.preventDefault === "function") ev.preventDefault(); switchTab(targetTab); }
      }
    });
    window.addEventListener("beforeunload", unmountWatchtowerFleet);
    window.addEventListener("resize", syncStickyHeaderOffset);
  }
  if (typeof ResizeObserver === "function" && typeof document !== "undefined" && typeof document.querySelector === "function") {
    try {
      var hdrNode = document.querySelector(".wt-header");
      if (hdrNode) new ResizeObserver(syncStickyHeaderOffset).observe(hdrNode);
    } catch (_) {}
  }

  function manualRefresh() { refreshAll(true); }
  if (el.refresh) el.refresh.addEventListener("click", manualRefresh);
  if (el.reSearch) {
    el.reSearch.addEventListener("input", function () { triggerReSearch(false); });
    el.reSearch.addEventListener("search", function () { triggerReSearch(true); });
    el.reSearch.addEventListener("keydown", function (ev) { if (ev.key === "Enter") { ev.preventDefault(); triggerReSearch(true); } });
  }
  if (el.reSearchClear) el.reSearchClear.addEventListener("click", function () { if (el.reSearch) el.reSearch.value = ""; triggerReSearch(true); });
  if (el.auto) {
    el.auto.addEventListener("change", function () {
      if (autoTimer) { clearInterval(autoTimer); autoTimer = null; }
      if (el.auto.checked) autoTimer = setInterval(manualRefresh, AUTO_REFRESH_MS);
    });
  }

  syncThemeUi();
  syncStickyHeaderOffset();
  activeTab = resolveInitialTab();
  applyTabVisibility(activeTab);
  refreshAll(true);
})();
