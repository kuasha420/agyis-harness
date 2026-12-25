// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Arafat Zahan (@kuasha420)
// Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
// Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

(function () {
  "use strict";

  var MAX_CACHE_ENTRIES = 16;
  var MAX_LIST_ROWS = 100;
  var AUTO_REFRESH_MS = 15000;
  var RE_SEARCH_DEBOUNCE_MS = 180;
  var responseCache = new Map();
  var VALID_TABS = { fleet: true, fleet_cloud: true, re: true, mcp: true, obligations: true, policy: true };
  var activeTab = "fleet";
  var autoTimer = null;
  var reQuery = "";
  var reSearchTimer = null;
  var refreshSeq = 0;
  var activeRefreshCtrl = null;
  var fleetLiveContainer = null;

  var ROUTES = {
    summary: "/api/watchtower/summary",
    re: "/api/watchtower/re-overlay?limit=100",
    mcp: "/api/watchtower/mcp-telemetry",
    fleet: "/api/watchtower/fleet",
    fleet_cloud: "/api/v2/watchtower/state",
    obligations: "/api/watchtower/obligations",
    policy: "/api/watchtower/policy"
  };

  var el = {
    portBadge: document.getElementById("wt-port-badge"),
    version: document.getElementById("wt-version"),
    fleetBoardBadge: document.getElementById("wt-fleet-board-badge"),
    refresh: document.getElementById("wt-refresh"),
    auto: document.getElementById("wt-auto"),
    status: document.getElementById("wt-status"),
    updated: document.getElementById("wt-updated"),
    reSearch: document.getElementById("re-search-input"),
    reSearchClear: document.getElementById("re-search-clear"),
    reBody: document.getElementById("panel-re-body"),
    kpiConvos: document.getElementById("kpi-convos"),
    kpiReNamed: document.getElementById("kpi-re-named"),
    kpiReUnknowns: document.getElementById("kpi-re-unknowns"),
    kpiMcpSaved: document.getElementById("kpi-mcp-saved"),
    kpiObligations: document.getElementById("kpi-obligations"),
    kpiFleet: document.getElementById("kpi-fleet"),
    panels: {
      re: document.getElementById("panel-re"),
      mcp: document.getElementById("panel-mcp"),
      fleet: document.getElementById("panel-fleet"),
      fleet_cloud: document.getElementById("panel-fleet-cloud"),
      obligations: document.getElementById("panel-obligations"),
      policy: document.getElementById("panel-policy")
    }
  };

  if (el.portBadge && typeof window !== "undefined" && window.location) {
    el.portBadge.textContent = "RO :" + (window.location.port || "40624");
  }

  function setStatus(msg, isError) {
    if (!el.status) return;
    el.status.textContent = msg;
    el.status.classList.toggle("is-error", Boolean(isError));
  }

  function cacheSet(key, value) {
    if (responseCache.has(key)) {
      responseCache.delete(key);
    }
    while (responseCache.size >= MAX_CACHE_ENTRIES) {
      var oldest = responseCache.keys().next().value;
      responseCache.delete(oldest);
    }
    responseCache.set(key, { value: value, at: Date.now() });
  }

  function cacheGet(key) {
    var entry = responseCache.get(key);
    return entry ? entry.value : null;
  }

  function makeEl(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clearNode(node) {
    if (node) node.innerHTML = "";
  }

  function makeCard(title) {
    var card = makeEl("div", "wt-card");
    card.appendChild(makeEl("h2", "", title));
    return card;
  }

  function makeTable(headers, rows) {
    var wrap = makeEl("div", "wt-table-wrap");
    var table = makeEl("table", "wt-table");
    var thead = makeEl("thead");
    var hrow = makeEl("tr");
    headers.forEach(function (h) {
      hrow.appendChild(makeEl("th", "", h));
    });
    thead.appendChild(hrow);
    table.appendChild(thead);
    var tbody = makeEl("tbody");
    rows.slice(0, MAX_LIST_ROWS).forEach(function (cells) {
      var tr = makeEl("tr");
      cells.forEach(function (cell) {
        var td = makeEl("td");
        if (cell && typeof cell === "object" && cell.nodeType) {
          td.appendChild(cell);
        } else {
          td.textContent = cell === undefined || cell === null || cell === "" ? "-" : String(cell);
        }
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    return wrap;
  }

  function makePill(text, tone) {
    return makeEl("span", "wt-pill" + (tone ? " " + tone : ""), text);
  }

  function statusTone(raw) {
    var st = String(raw || "").toLowerCase();
    if (st === "done" || st === "completed" || st === "verified" || st === "pass" || st === "resolved" || st === "enabled" || st === "active") return "pass";
    if (st === "failed" || st === "fail" || st === "error" || st === "blocked") return "fail";
    return "warn";
  }

  function buildSectionRequest(key) {
    var url = ROUTES[key];
    var cacheKey = key;
    if (key === "re" && reQuery) {
      url = ROUTES.re + "&q=" + encodeURIComponent(reQuery);
      cacheKey = "re:" + reQuery;
    }
    return { url: url, cacheKey: cacheKey };
  }

  function fetchSection(key, bypassCache, signal) {
    var req = buildSectionRequest(key);
    if (!req.url) return Promise.reject(new Error("Unknown route: " + key));
    if (!bypassCache) {
      var cached = cacheGet(req.cacheKey);
      if (cached) return Promise.resolve(cached);
    }
    var opts = { credentials: "same-origin", headers: { Accept: "application/json" } };
    if (signal) opts.signal = signal;
    return fetch(req.url, opts)
      .then(function (resp) {
        if (!resp.ok) {
          throw new Error("HTTP " + resp.status + " on " + req.url);
        }
        return resp.json();
      })
      .then(function (data) {
        cacheSet(req.cacheKey, data);
        return data;
      });
  }

  function renderSummary(data) {
    if (!data || typeof data !== "object") return;
    if (el.version && data.version) el.version.textContent = "v" + data.version;
    if (el.kpiConvos) el.kpiConvos.textContent = String(Number(data.conversations_count || 0));
    var reCounts = data.re_counts || {};
    if (el.kpiReNamed) el.kpiReNamed.textContent = String(Number(reCounts.annotations || 0));
    if (el.kpiReUnknowns) el.kpiReUnknowns.textContent = String(Number(reCounts.unknowns_open || 0));
    var mcp = data.mcp_savings || {};
    if (el.kpiMcpSaved) el.kpiMcpSaved.textContent = Number(mcp.saved_pct || 0).toFixed(1) + "%";
    var ob = data.obligation_coverage || {};
    if (el.kpiObligations) el.kpiObligations.textContent = Number(ob.coverage_pct || 0).toFixed(1) + "%";
    if (el.kpiFleet) el.kpiFleet.textContent = String(Number(data.fleet_active_count || 0));
    if (el.fleetBoardBadge) el.fleetBoardBadge.textContent = Number(data.fleet_active_count || 0) + " active";
    if (el.updated) el.updated.textContent = "Updated " + new Date().toLocaleTimeString();
  }

  function renderRePanel(data) {
    var container = el.reBody || el.panels.re;
    clearNode(container);
    if (!data || !data.available) {
      var emptyCard = makeCard("RE Overlay (dirtyroom.db v2)");
      emptyCard.appendChild(makeEl("div", "wt-empty", "No .dirtyroom/dirtyroom.db overlay found in workspace."));
      container.appendChild(emptyCard);
      return;
    }

    var counts = data.counts || {};
    var annotations = Array.isArray(data.annotations) ? data.annotations : [];
    var structs = Array.isArray(data.structs) ? data.structs : [];
    var unknowns = Array.isArray(data.unknowns) ? data.unknowns : [];
    var workingSet = Array.isArray(data.working_set) ? data.working_set : [];

    var meta = makeEl("div", "wt-sub-note",
      "Annotations: " + annotations.length + "/" + Number(counts.annotations || annotations.length)
      + " · Structs: " + structs.length + "/" + Number(counts.structs || structs.length)
      + " · Unknowns: " + unknowns.length + " (" + Number(counts.unknowns_open || 0) + " open)"
      + " · Working Set: " + workingSet.length + "/" + Number(counts.working_set || workingSet.length)
      + (reQuery ? " · filter: \"" + reQuery + "\"" : "")
    );
    container.appendChild(meta);

    var annCard = makeCard("Named Annotations (" + annotations.length + ")");
    var annRows = annotations.map(function (a) {
      return [
        makeEl("span", "wt-mono", a.va || "-"),
        a.symbol_name || "-",
        makePill(a.confidence || "inferred", a.confidence === "confirmed" ? "pass" : "warn"),
        a.binary_name || "-",
        a.summary || ""
      ];
    });
    annCard.appendChild(annRows.length ? makeTable(["VA", "Symbol", "Confidence", "Binary", "Summary"], annRows) : makeEl("div", "wt-empty", "No annotations matched."));
    container.appendChild(annCard);

    var stCard = makeCard("Structs (" + structs.length + ")");
    var stRows = structs.map(function (s) {
      return [
        makeEl("span", "wt-mono", s.name || "-"),
        makeEl("span", "wt-mono", String(Number(s.size_bytes || 0)) + " B"),
        makeEl("span", "wt-mono", String(Number(s.field_count || 0))),
        s.notes || ""
      ];
    });
    stCard.appendChild(stRows.length ? makeTable(["Name", "Size", "Fields", "Notes"], stRows) : makeEl("div", "wt-empty", "No structs recorded."));
    container.appendChild(stCard);

    var unkCard = makeCard("Unknowns (" + unknowns.length + ")");
    var unkRows = unknowns.map(function (u) {
      var st = String(u.status || "open");
      return [
        makeEl("span", "wt-mono", u.id || "-"),
        makeEl("span", "wt-mono", u.va || "-"),
        makePill(st, statusTone(st)),
        u.question || u.summary || "",
        u.resolution || ""
      ];
    });
    unkCard.appendChild(unkRows.length ? makeTable(["ID", "VA", "Status", "Question", "Resolution"], unkRows) : makeEl("div", "wt-empty", "No open or resolved unknowns."));
    container.appendChild(unkCard);

    var wsCard = makeCard("Working Set (" + workingSet.length + ")");
    var wsRows = workingSet.map(function (w) {
      return [
        makeEl("span", "wt-mono", w.va || "-"),
        makePill(w.tool || "tool", ""),
        makeEl("span", "wt-mono", w.binary_name || "-"),
        makeEl("span", "wt-mono", w.cache_path || "-"),
        w.summary || ""
      ];
    });
    wsCard.appendChild(wsRows.length ? makeTable(["VA", "Tool", "Binary", "Cache Path", "Summary"], wsRows) : makeEl("div", "wt-empty", "No working set entries recorded."));
    container.appendChild(wsCard);
  }

  function renderPricingRefTable(pricingRef) {
    var qCard = makeCard("Empirical Quota Pricing (Helium / Neon / Carbon 3x)");
    if (!pricingRef || typeof pricingRef !== "object") {
      qCard.appendChild(makeEl("div", "wt-empty", "No pricing reference available."));
      return qCard;
    }
    var metaParts = [];
    if (pricingRef.paid_pro_gemini_5h_usd !== undefined) {
      metaParts.push("Pro Gemini 5h: $" + Number(pricingRef.paid_pro_gemini_5h_usd).toFixed(2));
    }
    if (pricingRef.paid_pro_3p_5h_usd !== undefined) {
      metaParts.push("Pro 3P 5h: $" + Number(pricingRef.paid_pro_3p_5h_usd).toFixed(2));
    }
    if (pricingRef.ultra_20x_gemini_5h_usd !== undefined) {
      metaParts.push("Ultra 20x Gemini 5h: $" + Number(pricingRef.ultra_20x_gemini_5h_usd).toFixed(2));
    }
    if (pricingRef.ultra_20x_3p_5h_usd !== undefined) {
      metaParts.push("Ultra 20x 3P 5h: $" + Number(pricingRef.ultra_20x_3p_5h_usd).toFixed(2));
    }
    if (pricingRef.carbon_surcharge_flag) {
      metaParts.push("Carbon Surcharge: " + pricingRef.carbon_surcharge_flag);
    }
    if (metaParts.length) {
      qCard.appendChild(makeEl("div", "wt-sub-note", metaParts.join(" · ")));
    }
    var tiers = Array.isArray(pricingRef.tiers) ? pricingRef.tiers : [];
    if (tiers.length) {
      var tierRows = tiers.map(function (t) {
        var basis = String(t.basis || "measured");
        var cls = basis === "measured" ? "pass" : (basis === "inferred" ? "warn" : "");
        var gem5 = Number(t.gemini_5h_usd || 0) > 0 ? "$" + Number(t.gemini_5h_usd).toFixed(2) : "Weekly only";
        var gemW = Number(t.gemini_weekly_usd || 0) > 0 ? "$" + Number(t.gemini_weekly_usd).toFixed(2) : "Unmeasured";
        var tp5 = Number(t.third_party_5h_usd || 0) > 0 ? "$" + Number(t.third_party_5h_usd).toFixed(2) : "-";
        var tpW = Number(t.third_party_weekly_usd || 0) > 0 ? "$" + Number(t.third_party_weekly_usd).toFixed(2) : "-";
        return [
          makeEl("span", "wt-mono", t.label || t.key || "-"),
          makePill(basis, cls),
          makeEl("span", "wt-mono", gem5 + " / " + gemW),
          makeEl("span", "wt-mono", tp5 + " / " + tpW)
        ];
      });
      qCard.appendChild(makeTable(["Account Tier", "Basis", "Gemini (5h / wk)", "3P Claude (5h / wk)"], tierRows));
    }
    var models = Array.isArray(pricingRef.models) ? pricingRef.models : [];
    if (!models.length) {
      qCard.appendChild(makeEl("div", "wt-empty", "No model pricing rows."));
      return qCard;
    }
    var rows = models.map(function (m) {
      var flag = m.surcharge_flag || "";
      var is3x = flag.toLowerCase().indexOf("3x") !== -1 || flag.toLowerCase().indexOf("carbon") !== -1;
      return [
        makeEl("span", "wt-mono", m.family || "-"),
        makeEl("span", "wt-mono", "$" + Number(m.input_per_m || 0).toFixed(2)),
        makeEl("span", "wt-mono", "$" + Number(m.output_per_m || 0).toFixed(2)),
        flag ? makePill(flag, is3x ? "warn" : "pass") : makePill("standard", "pass")
      ];
    });
    qCard.appendChild(makeTable(["Model Family", "Input / 1M", "Output / 1M", "Surcharge"], rows));
    return qCard;
  }

  function renderMcpPanel(data) {
    var panel = el.panels.mcp;
    clearNode(panel);
    var card = makeCard("MCP Output Pruning Savings");
    if (!data || !data.available) {
      card.appendChild(makeEl("div", "wt-empty", "No MCP pruner telemetry recorded yet."));
      panel.appendChild(card);
    } else {
      var summary = "Saved " + Number(data.saved_bytes || 0).toLocaleString() + " B (" + Number(data.saved_pct || 0).toFixed(1) + "%) · "
        + Number(data.est_tokens_saved || 0).toLocaleString() + " est. tokens · "
        + Number(data.spills_prevented || 0) + " spill(s) prevented.";
      card.appendChild(makeEl("div", "wt-sub-note", summary));
      var byTool = Array.isArray(data.by_tool) ? data.by_tool : [];
      byTool.slice(0, 12).forEach(function (t) {
        var pct = Math.max(0, Math.min(100, Number(t.saved_pct || 0)));
        var row = makeEl("div", "wt-bar-row");
        row.appendChild(makeEl("span", "wt-mono", t.tool || t.name || "tool"));
        var track = makeEl("div", "wt-bar-track");
        var fill = makeEl("div", "wt-bar-fill");
        fill.style.width = pct.toFixed(1) + "%";
        track.appendChild(fill);
        row.appendChild(track);
        row.appendChild(makeEl("span", "wt-mono", pct.toFixed(1) + "%"));
        card.appendChild(row);
      });
      panel.appendChild(card);
    }
    if (data && data.pricing_ref) {
      panel.appendChild(renderPricingRefTable(data.pricing_ref));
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

    if (typeof window !== "undefined" && window.AgyisHudFleet && typeof window.AgyisHudFleet.mount === "function") {
      var liveCard = makeCard("Watchtower v2 Live Fleet & 0-Token Pulse");
      liveCard.className = "wt-card wt-fleet-live-card";
      var liveHost = makeEl("div", "wt-fleet-live-host");
      liveHost.id = "wt-fleet-live-mount";
      liveCard.appendChild(liveHost);
      panel.appendChild(liveCard);
      fleetLiveContainer = liveHost;
      if (activeTab === "fleet") {
        window.AgyisHudFleet.mount(liveHost, { baseUrl: "" });
      }
    }

    var dagCard = makeCard("Teamwork Barrier DAG");
    var dag = (data && data.dag) || {};
    var barriers = Array.isArray(dag.barriers) ? dag.barriers : [];
    if (barriers.length) {
      var bGrid = makeEl("div", "wt-barrier-grid");
      barriers.forEach(function (b) {
        var bCard = makeEl("div", "wt-barrier-card");
        var head = makeEl("div", "wt-barrier-head");
        head.appendChild(makeEl("span", "wt-mono", b.phase || "phase"));
        var bState = String(b.state || "pending");
        head.appendChild(makePill(bState, statusTone(bState)));
        bCard.appendChild(head);
        bCard.appendChild(makeEl("div", "wt-barrier-meta",
          "barrier: " + (b.barrier || "all_pass") + " · tasks: " + Number(b.task_count || 0)
        ));
        bGrid.appendChild(bCard);
      });
      dagCard.appendChild(bGrid);
    }
    var nodes = Array.isArray(dag.nodes) ? dag.nodes : [];
    var nodeRows = nodes.map(function (n) {
      var st = String(n.status || "pending");
      var deps = Array.isArray(n.depends_on) ? n.depends_on : (Array.isArray(n.deps) ? n.deps : []);
      var cidNode = n.conversation_id
        ? (function () {
          var a = makeEl("a", "wt-mono wt-cid-link", String(n.conversation_id).slice(0, 12));
          a.href = "/?id=" + encodeURIComponent(String(n.conversation_id));
          return a;
        })()
        : "-";
      return [
        makeEl("span", "wt-mono", n.id || n.name || "-"),
        makePill(st, statusTone(st)),
        deps.length ? deps.join(", ") : "-",
        n.barrier_group || n.phase || "-",
        cidNode
      ];
    });
    dagCard.appendChild(nodeRows.length ? makeTable(["Node", "Status", "Depends On", "Barrier", "CID"], nodeRows) : makeEl("div", "wt-empty", "No active teamwork manifest DAG."));
    panel.appendChild(dagCard);

    var subs = (data && Array.isArray(data.subagents)) ? data.subagents : [];
    var subCard = makeCard("Active Subagents & Sessions (" + subs.length + ")");
    var subRows = subs.map(function (s) {
      var cidStr = String(s.id || "");
      var cidCell = cidStr ? (function () {
        var link = makeEl("a", "wt-mono wt-cid-link", cidStr.slice(0, 12));
        link.href = "/?id=" + encodeURIComponent(cidStr);
        link.title = "Open " + cidStr + " in Trajectory Playback";
        return link;
      })() : makeEl("span", "wt-mono", "-");
      var roleLabel = s.role || (s.is_subagent ? "subagent" : "session");
      var stLabel = s.status || "active";
      var parentCell = s.parent_id ? (function () {
        var pid = String(s.parent_id);
        var pLink = makeEl("a", "wt-mono wt-cid-link", pid.slice(0, 12));
        pLink.href = "/?id=" + encodeURIComponent(pid);
        pLink.title = "Open parent " + pid;
        return pLink;
      })() : "-";
      return [
        cidCell,
        makePill(roleLabel, s.is_subagent ? "" : "pass"),
        parentCell,
        makePill(stLabel, statusTone(stLabel)),
        s.display_title || s.summary || ""
      ];
    });
    subCard.appendChild(subRows.length ? makeTable(["CID", "Role", "Parent", "Status", "Summary"], subRows) : makeEl("div", "wt-empty", "No active subagents."));
    panel.appendChild(subCard);
  }

  function renderObligationsPanel(data) {
    var panel = el.panels.obligations;
    clearNode(panel);
    var card = makeCard("Cleanroom Obligation Coverage (REA 6.9.0)");
    if (!data || !data.available) {
      card.appendChild(makeEl("div", "wt-empty", "No .agents/ledger/obligation_ledger.json found."));
      panel.appendChild(card);
      return;
    }
    var vec = data.vectors || {};
    card.appendChild(makeEl("div", "wt-sub-note",
      "Verified " + Number(data.verified || 0) + "/" + Number(data.total_obligations || 0)
      + " (" + Number(data.coverage_pct || 0).toFixed(1) + "%) · "
      + "V1=" + Number(vec.v1_static || 0) + " V2=" + Number(vec.v2_golden || 0)
      + " V3=" + Number(vec.v3_runtime || 0) + " V4=" + Number(vec.v4_cleanroom || 0)
    ));
    var items = Array.isArray(data.items) ? data.items : [];
    var rows = items.map(function (item) {
      var oid = item.obligation_id || item.id || "-";
      var verSt = item.verifier_status || item.status || "open";
      var overallSt = item.status || verSt;
      var layer = item.layer || item.vector || "-";
      var loc = item.location || item.spec_path || "";
      return [
        makeEl("span", "wt-mono", oid),
        makePill(verSt, statusTone(overallSt)),
        layer,
        makeEl("span", "wt-mono", loc || "-"),
        item.title || item.summary || ""
      ];
    });
    card.appendChild(rows.length ? makeTable(["ID", "Verifier", "Layer", "Location", "Description"], rows) : makeEl("div", "wt-empty", "Ledger has no items."));
    panel.appendChild(card);
  }

  function renderPolicyPanel(data) {
    var panel = el.panels.policy;
    clearNode(panel);
    var polCard = makeCard("Policy (.agyis/policy.toml)");
    if (data && data.policy_available) {
      polCard.appendChild(makeEl("pre", "wt-pre", JSON.stringify(data.policy || {}, null, 2)));
    } else {
      polCard.appendChild(makeEl("div", "wt-empty", "No .agyis/policy.toml configured (defaults active)."));
    }
    panel.appendChild(polCard);

    var cronCard = makeCard("Registered Automations (sidecars/)");
    var autos = (data && Array.isArray(data.automations)) ? data.automations : [];
    var rows = autos.map(function (a) {
      return [
        makeEl("span", "wt-mono", a.id || "-"),
        a.title || "-",
        makeEl("span", "wt-mono", a.schedule || "-"),
        makePill(a.disabled ? "disabled" : "enabled", a.disabled ? "warn" : "pass")
      ];
    });
    cronCard.appendChild(rows.length ? makeTable(["ID", "Title", "Schedule", "State"], rows) : makeEl("div", "wt-empty", "No sidecar automations found."));
    panel.appendChild(cronCard);
  }

  function formatTokCompact(n) {
    var v = Number(n || 0);
    return (!isFinite(v) || v <= 0) ? "0" : (v >= 1e6 ? (v / 1e6).toFixed(1) + "M" : (v >= 1e3 ? (v / 1e3).toFixed(1) + "k" : String(Math.round(v))));
  }

  function appendKids(parent, kids) {
    kids.forEach(function (k) { if (k) parent.appendChild(k); });
    return parent;
  }

  function renderFleetCloudPanel(data) {
    var panel = el.panels.fleet_cloud;
    if (!panel) return;
    clearNode(panel);
    var fc = (data && data.fleet_cloud && typeof data.fleet_cloud === "object") ? data.fleet_cloud : null;
    if (!fc) {
      panel.appendChild(appendKids(makeCard("Fleet & Cloud Control Plane"), [makeEl("div", "wt-empty", "Fleet & Cloud telemetry unavailable.")]));
      return;
    }
    var summary = fc.summary || {}, quota = fc.quota || {}, cacheTtl = fc.cache_ttl || {}, ledger = fc.anchor_ledger || {};
    var remPct = quota.remaining_pct != null ? Number(quota.remaining_pct) : null;
    var qDec = String(quota.decision || "unknown");
    var qTone = qDec === "block" ? "fail" : (/soft_warn|allow_forced/.test(qDec) ? "warn" : (quota.available ? "pass" : ""));
    var tp = cacheTtl.third_party_ttl && typeof cacheTtl.third_party_ttl === "object" ? cacheTtl.third_party_ttl : null;
    var fk = cacheTtl.fork_cold_prefill && Number(cacheTtl.fork_cold_prefill.context_tokens || 0) > 0 ? cacheTtl.fork_cold_prefill : null;
    var fkPill = (fk && fk.label) ? makePill(fk.label, "warn") : null;
    if (fkPill && fk.warning) fkPill.title = fk.warning;

    var qCard = makeCard("Shared Quota & 3P Cache Governance");
    var boardUri = "sidecar://agyis-harness/fleet_board/";
    var activeCount = Number((fc.board_summary && fc.board_summary.active_fleets) || summary.active_jobs || 0);
    var onlineCount = Number(summary.reachable_nodes || 0), totalNodes = Array.isArray(fc.nodes) ? fc.nodes.length : Number(summary.total_nodes || 0);
    var fbLink = makeEl("a", "wt-link", "Open Fleet Board");
    fbLink.href = boardUri;
    var fbCard = makeCard("Native Fleet Board (Aux Pane)");
    fbCard.setAttribute("data-fleet-board-card", "1");
    fbCard.appendChild(appendKids(makeEl("div", "wt-fc-strip"), [
      appendKids(makeEl("div", "wt-fc-badges"), [
        makePill(activeCount > 0 ? (activeCount + " active fleet" + (activeCount === 1 ? "" : "s")) : "No active fleet", activeCount > 0 ? "pass" : ""),
        makePill(onlineCount + "/" + totalNodes + " nodes", totalNodes > 0 && onlineCount === totalNodes ? "pass" : "warn"),
        makeEl("span", "wt-mono wt-sub-note", boardUri)
      ]),
      fbLink
    ]));
    if (el.fleetBoardBadge) el.fleetBoardBadge.textContent = activeCount > 0 ? (activeCount + " active · " + onlineCount + "/" + totalNodes) : (onlineCount + "/" + totalNodes + " nodes");
    panel.appendChild(fbCard);
    qCard.appendChild(appendKids(makeEl("div", "wt-fc-strip"), [
      appendKids(makeEl("div", "wt-fc-badges"), [
        makePill(fc.configured ? "CONFIGURED" : "UNCONFIGURED", fc.configured ? "pass" : "warn"),
        fc.anchor ? makePill("Anchor: " + fc.anchor, "") : null,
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
    if (remPct !== null) {
      var qFill = makeEl("div", "wt-fc-quota-fill" + (qTone ? " " + qTone : ""));
      qFill.style.width = Math.max(0, Math.min(100, remPct)).toFixed(1) + "%";
      qCard.appendChild(appendKids(makeEl("div", "wt-fc-quota-bar"), [qFill]));
    }
    panel.appendChild(qCard);

    if (!fc.configured) {
      panel.appendChild(appendKids(makeCard("Fleet & Cloud Not Configured"), [
        makeEl("div", "wt-empty", "No Ring 3 physical nodes (fleet_nodes.json) or Ring 4 cloud jobs (jobs.db) found."),
        makeEl("pre", "wt-fc-cmd", fc.empty_guidance || "agyis fleet init && agyis fleet status")
      ]));
      return;
    }

    var nodes = Array.isArray(fc.nodes) ? fc.nodes : [];
    var nRows = nodes.map(function (n) {
      var ram = (n.ram_used_mb != null && n.ram_total_mb) ? ((n.ram_used_mb / 1024).toFixed(1) + "/" + (n.ram_total_mb / 1024).toFixed(1) + "G") : "-";
      var rc = String(n.remote_control_daemon || "unknown");
      var repos = Array.isArray(n.git_repos) ? n.git_repos : [];
      var gitCell = repos.length
        ? appendKids(makeEl("div", "wt-fc-repo-list"), repos.slice(0, 3).map(function (r) {
          return appendKids(makeEl("div", "wt-fc-badges"), [makeEl("span", "wt-mono", (r.branch || "?") + (r.head ? "@" + r.head : "")), makePill(r.dirty ? Number(r.dirty_count || 0) + " dirty" : "clean", r.dirty ? "warn" : "pass")]);
        }))
        : (n.error ? String(n.error) : "-");
      return [
        makeEl("span", "wt-mono", (n.alias || "-") + (n.role ? " (" + n.role + ")" : "")),
        n.reachable ? makePill("ONLINE · " + Number(n.latency_ms || 0).toFixed(0) + "ms", "pass") : makePill("OFFLINE", "fail"),
        makeEl("span", "wt-mono", (n.cpu_cores ? n.cpu_cores + "c" : "-") + (n.cpu_load ? " · " + n.cpu_load : "") + " / " + ram),
        makeEl("span", "wt-mono", (n.gpu || "none") + " · " + (n.disk_root || "unknown")),
        appendKids(makeEl("div", "wt-fc-badges"), [makePill("rc:" + rc, rc === "active" ? "pass" : (rc === "inactive" ? "warn" : "")), makePill("LS:" + Number(n.active_ls_count || 0), "")]),
        gitCell
      ];
    });
    panel.appendChild(appendKids(makeCard("Ring 3 Physical Fleet (" + Number(summary.reachable_nodes || 0) + "/" + nodes.length + " Online)"), [
      nRows.length ? makeTable(["Node", "Status", "CPU / RAM", "GPU / Disk", "RC / LS", "Git"], nRows) : makeEl("div", "wt-empty", "No Ring 3 nodes cached.")
    ]));

    var jobs = Array.isArray(fc.jobs) ? fc.jobs : [], r4s = Array.isArray((fc.ring4a || {}).sessions) ? fc.ring4a.sessions : [];
    var jRows = jobs.map(function (j) {
      var tokTxt = j.token_budget ? (formatTokCompact(j.tokens_used) + " / " + formatTokCompact(j.token_budget) + (j.token_pct != null ? " (" + j.token_pct + "%)" : "")) : formatTokCompact(j.tokens_used);
      var hSt = String((j.harvest && j.harvest.status) || "none");
      var g2 = hSt === "pass" ? makePill("PASS", "pass") : (hSt === "fail" ? makePill("FAIL", "fail") : (hSt === "pending" ? makePill("PENDING", "warn") : makeEl("span", "wt-mono", "-")));
      return [makeEl("span", "wt-mono", j.job_id || "-"), makePill(j.ring || "-", ""), makeEl("span", "wt-mono", j.target || "-"), makePill(j.status || "unknown", statusTone(j.status)), makeEl("span", "wt-mono", tokTxt), makeEl("span", "wt-mono", j.branch_or_pr || "-"), g2];
    });
    panel.appendChild(appendKids(makeCard("Ring 4A/4B Cloud Jobs & Anchor Operator Ledger (" + jobs.length + " Jobs · " + r4s.length + " R4A)"), [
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

  function isAbortError(err) {
    return Boolean(err && (err.name === "AbortError" || err.code === 20));
  }

  function loadTab(tab, bypassCache, signal) {
    return fetchSection(tab, bypassCache, signal)
      .then(function (data) {
        if (signal && signal.aborted) return;
        renderTab(tab, data);
      });
  }

  function refreshAll(bypassCache) {
    if (activeRefreshCtrl) {
      try { activeRefreshCtrl.abort(); } catch (_) {}
      activeRefreshCtrl = null;
    }
    var seq = ++refreshSeq;
    var ctrl = (typeof AbortController !== "undefined") ? new AbortController() : null;
    activeRefreshCtrl = ctrl;
    var signal = ctrl ? ctrl.signal : null;
    var hadError = false;
    setStatus("Refreshing...", false);

    Promise.all([
      fetchSection("summary", bypassCache, signal).then(function (d) {
        if (seq === refreshSeq) renderSummary(d);
      }),
      loadTab(activeTab, bypassCache, signal)
    ])
      .catch(function (err) {
        if (isAbortError(err) || seq !== refreshSeq) return;
        hadError = true;
        setStatus(err.message || "Refresh failed", true);
      })
      .finally(function () {
        if (seq !== refreshSeq) return;
        activeRefreshCtrl = null;
        if (!hadError) setStatus("Ready", false);
      });
  }

  function resolveInitialTab() {
    if (typeof window === "undefined" || !window.location) return "fleet";
    try {
      var search = String(window.location.search || "");
      var m = /[?&]tab=([a-z_]+)/i.exec(search);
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
    Object.keys(el.panels).forEach(function (k) {
      if (el.panels[k]) el.panels[k].classList.toggle("hidden", k !== tab);
    });
  }

  function switchTab(tab) {
    if (!VALID_TABS[tab]) return;
    if (activeTab === tab) return;
    if (activeTab === "fleet" && tab !== "fleet") {
      unmountWatchtowerFleet();
    }
    activeTab = tab;
    applyTabVisibility(tab);
    var seq = ++refreshSeq;
    setStatus("Loading " + tab + "...", false);
    var hadError = false;
    loadTab(tab, false, null)
      .catch(function (err) {
        if (isAbortError(err) || seq !== refreshSeq) return;
        hadError = true;
        setStatus(err.message || "Failed to load " + tab, true);
      })
      .finally(function () {
        if (seq === refreshSeq && !hadError) setStatus("Ready", false);
      });
  }

  function triggerReSearch(immediate) {
    if (reSearchTimer) {
      clearTimeout(reSearchTimer);
      reSearchTimer = null;
    }
    var run = function () {
      reQuery = el.reSearch ? el.reSearch.value.trim() : "";
      if (activeTab === "re") {
        var seq = ++refreshSeq;
        setStatus("Searching RE...", false);
        var hadError = false;
        loadTab("re", true, null)
          .catch(function (err) {
            if (isAbortError(err) || seq !== refreshSeq) return;
            hadError = true;
            setStatus(err.message || "RE search failed", true);
          })
          .finally(function () {
            if (seq === refreshSeq && !hadError) setStatus("Ready", false);
          });
      }
    };
    if (immediate) run();
    else reSearchTimer = setTimeout(run, RE_SEARCH_DEBOUNCE_MS);
  }

  document.querySelectorAll(".wt-tab").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var tab = btn.getAttribute("data-tab");
      if (tab) switchTab(tab);
    });
  });

  function syncRefresh() { activeTab = resolveInitialTab(); applyTabVisibility(activeTab); refreshAll(true); }

  if (el.refresh) el.refresh.addEventListener("click", syncRefresh);

  if (el.reSearch) {
    el.reSearch.addEventListener("input", function () { triggerReSearch(false); });
    el.reSearch.addEventListener("search", function () { triggerReSearch(true); });
    el.reSearch.addEventListener("keydown", function (ev) { if (ev.key === "Enter") { ev.preventDefault(); triggerReSearch(true); } });
  }

  if (el.reSearchClear) el.reSearchClear.addEventListener("click", function () { if (el.reSearch) el.reSearch.value = ""; triggerReSearch(true); });

  if (el.auto) {
    el.auto.addEventListener("change", function () {
      if (autoTimer) { clearInterval(autoTimer); autoTimer = null; }
      if (el.auto.checked) autoTimer = setInterval(syncRefresh, AUTO_REFRESH_MS);
    });
  }

  if (typeof window !== "undefined" && typeof window.addEventListener === "function") window.addEventListener("beforeunload", unmountWatchtowerFleet);

  syncRefresh();
})();
