// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Arafat Zahan (@kuasha420)
// Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
// Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

(function () {
  "use strict";

  var MAX_CACHE_ENTRIES = 16;
  var MAX_LIST_ROWS = 100;
  var AUTO_REFRESH_MS = 15000;
  var responseCache = new Map();
  var activeTab = "re";
  var autoTimer = null;

  var ROUTES = {
    summary: "/api/watchtower/summary",
    re: "/api/watchtower/re-overlay?limit=100",
    mcp: "/api/watchtower/mcp-telemetry",
    fleet: "/api/watchtower/fleet",
    obligations: "/api/watchtower/obligations",
    policy: "/api/watchtower/policy"
  };

  var el = {
    version: document.getElementById("wt-version"),
    refresh: document.getElementById("wt-refresh"),
    auto: document.getElementById("wt-auto"),
    status: document.getElementById("wt-status"),
    updated: document.getElementById("wt-updated"),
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
      obligations: document.getElementById("panel-obligations"),
      policy: document.getElementById("panel-policy")
    }
  };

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
          td.textContent = cell === undefined || cell === null ? "-" : String(cell);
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

  function fetchSection(key, bypassCache) {
    var url = ROUTES[key];
    if (!url) return Promise.reject(new Error("Unknown route: " + key));
    if (!bypassCache) {
      var cached = cacheGet(key);
      if (cached) return Promise.resolve(cached);
    }
    return fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (resp) {
        if (!resp.ok) {
          throw new Error("HTTP " + resp.status + " on " + url);
        }
        return resp.json();
      })
      .then(function (data) {
        cacheSet(key, data);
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
    if (el.updated) el.updated.textContent = "Updated " + new Date().toLocaleTimeString();
  }

  function renderRePanel(data) {
    var panel = el.panels.re;
    clearNode(panel);
    if (!data || !data.available) {
      var emptyCard = makeCard("RE Overlay (dirtyroom.db v2)");
      emptyCard.appendChild(makeEl("div", "wt-empty", "No .dirtyroom/dirtyroom.db overlay found in workspace."));
      panel.appendChild(emptyCard);
      return;
    }
    var annCard = makeCard("Named Annotations (" + (data.annotations || []).length + ")");
    var annRows = (data.annotations || []).map(function (a) {
      return [makeEl("span", "wt-mono", a.va || "-"), a.symbol_name || "-", a.summary || ""];
    });
    annCard.appendChild(annRows.length ? makeTable(["VA", "Symbol", "Summary"], annRows) : makeEl("div", "wt-empty", "No annotations recorded."));
    panel.appendChild(annCard);

    var unkCard = makeCard("Unknowns (" + (data.unknowns || []).length + ")");
    var unkRows = (data.unknowns || []).map(function (u) {
      var st = String(u.status || "open");
      return [
        makeEl("span", "wt-mono", u.id || "-"),
        makeEl("span", "wt-mono", u.va || "-"),
        makePill(st, st === "resolved" ? "pass" : "warn"),
        u.question || u.summary || ""
      ];
    });
    unkCard.appendChild(unkRows.length ? makeTable(["ID", "VA", "Status", "Question"], unkRows) : makeEl("div", "wt-empty", "No open or resolved unknowns."));
    panel.appendChild(unkCard);
  }

  function renderMcpPanel(data) {
    var panel = el.panels.mcp;
    clearNode(panel);
    var card = makeCard("MCP Output Pruning Savings");
    if (!data || !data.available) {
      card.appendChild(makeEl("div", "wt-empty", "No MCP pruner telemetry recorded yet."));
      panel.appendChild(card);
      return;
    }
    var summary = "Saved " + Number(data.saved_bytes || 0).toLocaleString() + " B (" + Number(data.saved_pct || 0).toFixed(1) + "%) · "
      + Number(data.est_tokens_saved || 0).toLocaleString() + " est. tokens · "
      + Number(data.spills_prevented || 0) + " spill(s) prevented.";
    card.appendChild(makeEl("div", "wt-mono", summary));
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

  function renderFleetPanel(data) {
    var panel = el.panels.fleet;
    clearNode(panel);
    var dagCard = makeCard("Teamwork Barrier DAG");
    var dag = (data && data.dag) || {};
    var nodes = Array.isArray(dag.nodes) ? dag.nodes : [];
    var nodeRows = nodes.map(function (n) {
      var st = String(n.status || "pending");
      var tone = st === "done" || st === "completed" ? "pass" : (st === "failed" ? "fail" : "warn");
      return [
        makeEl("span", "wt-mono", n.id || n.name || "-"),
        makePill(st, tone),
        Array.isArray(n.deps) ? n.deps.join(", ") : "-",
        n.barrier_group || "-"
      ];
    });
    dagCard.appendChild(nodeRows.length ? makeTable(["Node", "Status", "Deps", "Barrier"], nodeRows) : makeEl("div", "wt-empty", "No active teamwork manifest DAG."));
    panel.appendChild(dagCard);

    var subCard = makeCard("Active Subagents (" + ((data && data.subagents) || []).length + ")");
    var subRows = ((data && data.subagents) || []).map(function (s) {
      return [makeEl("span", "wt-mono", String(s.id || "").slice(0, 12)), s.role || "-", s.status || "active", s.summary || ""];
    });
    subCard.appendChild(subRows.length ? makeTable(["CID", "Role", "Status", "Summary"], subRows) : makeEl("div", "wt-empty", "No active subagents."));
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
    card.appendChild(makeEl("div", "wt-mono",
      "Verified " + Number(data.verified || 0) + "/" + Number(data.total_obligations || 0)
      + " (" + Number(data.coverage_pct || 0).toFixed(1) + "%) · "
      + "V1=" + Number(vec.v1_static || 0) + " V2=" + Number(vec.v2_golden || 0)
      + " V3=" + Number(vec.v3_runtime || 0) + " V4=" + Number(vec.v4_cleanroom || 0)
    ));
    var items = Array.isArray(data.items) ? data.items : [];
    var rows = items.map(function (item) {
      var st = String(item.status || "open");
      var tone = st === "verified" ? "pass" : (st === "partial" ? "warn" : "fail");
      return [
        makeEl("span", "wt-mono", item.id || "-"),
        makePill(st, tone),
        item.vector || "-",
        item.title || item.summary || ""
      ];
    });
    card.appendChild(rows.length ? makeTable(["ID", "Status", "Vector", "Description"], rows) : makeEl("div", "wt-empty", "Ledger has no items."));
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

  function renderTab(tab, data) {
    if (tab === "re") renderRePanel(data);
    else if (tab === "mcp") renderMcpPanel(data);
    else if (tab === "fleet") renderFleetPanel(data);
    else if (tab === "obligations") renderObligationsPanel(data);
    else if (tab === "policy") renderPolicyPanel(data);
  }

  function loadTab(tab, bypassCache) {
    return fetchSection(tab, bypassCache)
      .then(function (data) {
        renderTab(tab, data);
      })
      .catch(function (err) {
        setStatus(err.message || "Failed to load " + tab, true);
      });
  }

  function refreshAll(bypassCache) {
    setStatus("Refreshing...", false);
    Promise.all([
      fetchSection("summary", bypassCache).then(renderSummary),
      loadTab(activeTab, bypassCache)
    ])
      .then(function () {
        setStatus("Ready", false);
      })
      .catch(function (err) {
        setStatus(err.message || "Refresh failed", true);
      });
  }

  function switchTab(tab) {
    activeTab = tab;
    document.querySelectorAll(".wt-tab").forEach(function (btn) {
      var isActive = btn.getAttribute("data-tab") === tab;
      btn.classList.toggle("active", isActive);
      btn.setAttribute("aria-selected", isActive ? "true" : "false");
    });
    Object.keys(el.panels).forEach(function (k) {
      if (el.panels[k]) el.panels[k].classList.toggle("hidden", k !== tab);
    });
    loadTab(tab, false);
  }

  document.querySelectorAll(".wt-tab").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var tab = btn.getAttribute("data-tab");
      if (tab) switchTab(tab);
    });
  });

  if (el.refresh) {
    el.refresh.addEventListener("click", function () {
      refreshAll(true);
    });
  }

  if (el.auto) {
    el.auto.addEventListener("change", function () {
      if (autoTimer) {
        clearInterval(autoTimer);
        autoTimer = null;
      }
      if (el.auto.checked) {
        autoTimer = setInterval(function () {
          refreshAll(true);
        }, AUTO_REFRESH_MS);
      }
    });
  }

  refreshAll(true);
})();
