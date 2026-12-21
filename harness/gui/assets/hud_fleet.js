// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Arafat Zahan (@kuasha420)
// Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
// Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

(function (root) {
  "use strict";

  var MAX_FEED_ITEMS = 24;
  var DEFAULT_POLL_MS = 30000;
  var instanceSeq = 0;

  var TIERS = [
    { key: "priority", label: "Priority" },
    { key: "p0", label: "P0" },
    { key: "p1", label: "P1" },
    { key: "p2", label: "Cooling" },
    { key: "retired", label: "Retired" }
  ];

  function esc(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function isSafeHref(raw) {
    if (typeof raw !== "string") return false;
    var trimmed = raw.trim();
    if (!trimmed) return false;
    var lower = trimmed.toLowerCase();
    return lower.indexOf("conversation://") === 0 || lower.indexOf("file://") === 0;
  }

  function formatAge(sec) {
    if (sec === null || sec === undefined || sec === "") return "--";
    var num = Number(sec);
    if (!isFinite(num) || num < 0) return "--";
    var s = Math.floor(num);
    if (s < 60) return s + "s";
    var m = Math.floor(s / 60);
    if (m < 60) return m + "m";
    var h = Math.floor(m / 60);
    if (h < 48) {
      var remM = m % 60;
      return h + "h" + (remM < 10 ? "0" : "") + remM + "m";
    }
    return Math.floor(h / 24) + "d" + (h % 24) + "h";
  }

  function formatSteps(n) {
    if (n === null || n === undefined || !isFinite(Number(n))) return "--";
    var num = Number(n);
    return num >= 1000 ? (num / 1000).toFixed(1) + "k" : String(Math.round(num));
  }

  function makeEl(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clearNode(node) {
    if (!node) return;
    node.innerHTML = "";
    if (Array.isArray(node.children)) {
      node.children.length = 0;
    }
  }

  function tierClass(tier) {
    var t = String(tier || "").toLowerCase();
    if (t === "p0") return "tier-p0";
    if (t === "p1") return "tier-p1";
    if (t === "p2") return "tier-p2";
    return "tier-retired";
  }

  function renderPulseChart(targetEl, hourly) {
    var series = Array.isArray(hourly) ? hourly.slice(0, 24) : [];
    if (!series.length) {
      if (targetEl) {
        clearNode(targetEl);
        targetEl.appendChild(makeEl("div", "wt-fleet-empty", "No 24h cycle data yet."));
      }
      return "";
    }
    var maxSteps = 1;
    for (var i = 0; i < series.length; i++) {
      var st = Number(series[i] && series[i][1]) || 0;
      if (st > maxSteps) maxSteps = st;
    }
    var width = 384;
    var height = 74;
    var bw = 10;
    var gap = 5;
    var parts = [];
    for (var j = 0; j < series.length; j++) {
      var entry = series[j] || ["", 0, "sleep"];
      var lbl = String(entry[0] == null ? "" : entry[0]);
      var steps = Math.max(0, Number(entry[1]) || 0);
      var mode = String(entry[2] || "sleep");
      var x = 14 + j * (bw + gap);
      var barH = mode === "sleep" ? 8 : Math.max(6, Math.round((steps / maxSteps) * 46));
      var y = 52 - barH;
      var fill = mode === "sleep"
        ? "var(--wt-pass)"
        : (steps >= maxSteps * 0.72 ? "var(--wt-warn)" : "var(--wt-rose)");
      var opacity = mode === "sleep" ? "0.45" : "1";
      parts.push(
        '<rect x="' + x + '" y="' + y + '" width="' + bw + '" height="' + barH
        + '" rx="2" fill="' + fill + '" fill-opacity="' + opacity + '">'
        + "<title>" + esc(lbl) + ":00 · " + steps + " steps (" + esc(mode) + ")</title>"
        + "</rect>"
      );
      if (j % 3 === 0) {
        parts.push(
          '<text x="' + (x + bw / 2) + '" y="69" text-anchor="middle" font-size="11" fill="var(--wt-muted)">'
          + esc(lbl) + "</text>"
        );
      }
    }
    var svg = '<svg viewBox="0 0 ' + width + " " + height
      + '" class="wt-pulse-svg" role="img" aria-label="24h compute and sleep cycle">'
      + parts.join("") + "</svg>";
    if (targetEl) {
      targetEl.innerHTML = svg;
    }
    return svg;
  }

  function setStatus(inst, mode, label) {
    if (!inst || !inst.refs) return;
    if (inst.refs.liveDot) {
      inst.refs.liveDot.className = "wt-live-dot " + (
        mode === "live" ? "is-live" : (mode === "poll" ? "is-poll" : "is-offline")
      );
    }
    if (inst.refs.liveMode) {
      inst.refs.liveMode.textContent = label;
    }
  }

  function setPsychosisPinned(inst, pinned) {
    if (!inst || !inst.refs || !inst.refs.psyCard) return;
    inst.psyPinned = Boolean(pinned);
    if (inst.refs.psyCard.classList) {
      inst.refs.psyCard.classList.toggle("is-pinned", inst.psyPinned);
    }
    if (typeof inst.refs.psyCard.setAttribute === "function") {
      inst.refs.psyCard.setAttribute("aria-expanded", inst.psyPinned ? "true" : "false");
    }
  }

  function renderTriageFeed(inst) {
    if (!inst || !inst.refs || !inst.refs.feedList) return;
    var listEl = inst.refs.feedList;
    clearNode(listEl);
    var st = inst.state;
    if (!st || typeof st !== "object") {
      listEl.appendChild(makeEl("div", "wt-fleet-empty", "Loading live fleet state..."));
      return;
    }
    var items = Array.isArray(st.items) ? st.items : [];
    var filtered = [];
    for (var i = 0; i < items.length; i++) {
      var item = items[i];
      if (!item || typeof item !== "object") continue;
      if (inst.activeTier === "priority") {
        if (item.tier === "p0" || item.tier === "p1") filtered.push(item);
      } else if (item.tier === inst.activeTier) {
        filtered.push(item);
      }
    }
    if (!filtered.length) {
      listEl.appendChild(makeEl("div", "wt-fleet-empty", "Clear — none in this tier."));
      return;
    }
    var slice = filtered.slice(0, MAX_FEED_ITEMS);
    for (var k = 0; k < slice.length; k++) {
      var it = slice[k];
      var row = makeEl("div", "wt-triage-row");
      var body = makeEl("div", "wt-triage-body");
      var top = makeEl("div", "wt-triage-top");

      top.appendChild(makeEl("span", "wt-tier-badge " + tierClass(it.tier), it.badge || String(it.tier || "").toUpperCase()));

      if (isSafeHref(it.href)) {
        var titleLink = makeEl("a", "wt-triage-link", it.title || it.id || "-");
        titleLink.href = it.href.trim();
        titleLink.setAttribute("rel", "noopener noreferrer");
        top.appendChild(titleLink);
      } else {
        top.appendChild(makeEl("span", "wt-triage-title", it.title || it.id || "-"));
      }

      var genNum = Number(it.gen || 0);
      if (genNum > 1) {
        top.appendChild(makeEl("span", "wt-gen-pill", "Gen " + Math.floor(genNum)));
      }

      var disp = it.dispatch && typeof it.dispatch === "object" ? it.dispatch : null;
      if (disp && disp.status === "DISPATCHED" && isSafeHref(disp.href)) {
        var healLink = makeEl("a", "wt-heal-pill", "↗ Heal");
        healLink.href = disp.href.trim();
        healLink.setAttribute("rel", "noopener noreferrer");
        if (disp.dispatched_local) {
          healLink.title = "Dispatched " + String(disp.dispatched_local);
        }
        top.appendChild(healLink);
      } else if (disp && disp.status === "DRY_RUN") {
        top.appendChild(makeEl("span", "wt-d6-pill", "D6 OK"));
      }

      body.appendChild(top);
      if (it.sub) {
        body.appendChild(makeEl("div", "wt-triage-sub", it.sub));
      }
      row.appendChild(body);
      row.appendChild(makeEl("span", "wt-triage-age", it.age || formatAge(it.age_s)));
      listEl.appendChild(row);
    }
  }

  function updateLiveSensors(inst, live) {
    if (!inst || !inst.refs || !live || typeof live !== "object") return;
    if (inst.refs.streamTs) {
      inst.refs.streamTs.textContent = live.ts || "--:--:--";
    }
    var repoShort = String(live.latest_git_repo || "").replace("opencode-", "oc-");
    if (inst.refs.liveGit) {
      var ageText = formatAge(live.git_age_s);
      inst.refs.liveGit.textContent = repoShort ? (repoShort + " " + ageText) : ageText;
    }
    if (inst.refs.liveOc) {
      inst.refs.liveOc.textContent = formatAge(live.oc_age_s);
    }
    if (inst.refs.liveLoad) {
      inst.refs.liveLoad.textContent = (live.load1 !== undefined && live.load1 !== null) ? String(live.load1) : "--";
    }
  }

  function applyStateToInstance(inst, st) {
    if (!inst || !inst.refs || !st || typeof st !== "object") return;
    inst.state = st;
    var refs = inst.refs;

    var counts = st.counts || {};
    for (var i = 0; i < TIERS.length; i++) {
      var k = TIERS[i].key;
      if (refs.counts[k]) {
        refs.counts[k].textContent = String(Number(counts[k] || 0));
      }
    }

    var macro = st.macro || {};
    refs.macroTag.textContent = "MACRO #" + Number(macro.tick || 0);
    refs.macroVerdict.textContent = macro.verdict || "Awaiting macro verdict...";
    refs.macroTs.textContent = macro.updated_local || "--:--";

    var health = st.health || {};
    refs.scanBadge.textContent = Number(health.watched_repos || 0) + " repos · " + Math.round(Number(health.last_scan_ms || 0)) + "ms";

    var dispatches = st.dispatches || {};
    var dMode = String(dispatches.mode || "");
    if (dMode === "armed") {
      refs.healMode.textContent = "Heal: ARMED";
      refs.healMode.className = "wt-heal-mode tone-pass";
    } else if (dMode === "dry_run") {
      refs.healMode.textContent = "Heal: D6 DRY";
      refs.healMode.className = "wt-heal-mode tone-warn";
    } else if (dMode === "paused") {
      refs.healMode.textContent = "Heal: PAUSED";
      refs.healMode.className = "wt-heal-mode tone-muted";
    } else {
      refs.healMode.textContent = "Heal: --";
      refs.healMode.className = "wt-heal-mode tone-muted";
    }

    updateLiveSensors(inst, st.live || {});

    var m = st.metrics_24h || {};
    refs.tokLabel.textContent = "24h Tok (" + (m.cache_hit_pct != null ? m.cache_hit_pct : "--") + "%)";
    refs.tokVal.textContent = m.total_tokens_m != null ? (m.total_tokens_m + "M") : "--";

    var vibe = st.vibe || {};
    var sleepHrs = vibe.sleep_hours != null ? vibe.sleep_hours : (m.sleep_hours != null ? m.sleep_hours : "--");
    refs.vibeLabel.textContent = "Vibe · " + sleepHrs + "h Zzz";
    refs.vibeVal.textContent = (vibe.score != null ? vibe.score : "--") + (vibe.label ? (" · " + vibe.label) : "");

    var psy = st.psychosis || {};
    var psyScore = Number(psy.score || 0);
    var psyTone = psyScore >= 85 ? "tone-fail" : (psyScore >= 50 ? "tone-warn" : "tone-pass");
    refs.psyVal.className = "wt-kpi-card-val " + psyTone;
    refs.psyVal.textContent = psy.score != null ? (psy.score + (psy.short_tier ? (" · " + psy.short_tier) : "")) : "--/100";
    refs.psyTipTitle.className = "wt-psychosis-tip-title " + psyTone;
    refs.psyTipTitle.textContent = "AI Psychosis: " + (psy.score != null ? psy.score : "--") + "/100" + (psy.tier ? (" · " + psy.tier) : "");
    refs.psyTipBody.textContent = psy.tooltip || "Calibrating telemetry...";
    refs.psyCard.title = (psy.score != null ? psy.score : "--") + "/100 (" + (psy.tier || "") + ")";

    var sleepNum = Number(m.sleep_hours || 0);
    var activeHrs = Math.max(0, 24 - sleepNum);
    refs.cycleSummary.textContent = "24h Cycle (" + sleepNum + "h Sleep · " + activeHrs + "h Active)";
    refs.cycleTotals.textContent = Number(m.commits_24h || 0) + "c · " + formatSteps(m.steps_24h) + " st";

    renderTriageFeed(inst);
    renderPulseChart(refs.pulseChart, m.hourly_24h);
  }

  function buildDom(container, inst) {
    clearNode(container);
    var tipId = "wt-psy-tip-" + (++instanceSeq);
    var rootEl = makeEl("div", "wt-fleet-root");

    // Top bar: tier filter bar + live status + refresh
    var topbar = makeEl("div", "wt-fleet-topbar");
    var tierBar = makeEl("div", "wt-tier-bar");
    tierBar.setAttribute("role", "tablist");
    tierBar.setAttribute("aria-label", "Watchtower Priority Tiers");

    var countSpans = {};
    var tierButtons = [];
    for (var i = 0; i < TIERS.length; i++) {
      var t = TIERS[i];
      var btn = makeEl("button", "wt-tier-btn" + (t.key === inst.activeTier ? " active" : ""));
      btn.type = "button";
      btn.setAttribute("role", "tab");
      btn.setAttribute("data-tier", t.key);
      btn.setAttribute("aria-selected", t.key === inst.activeTier ? "true" : "false");
      btn.appendChild(document.createTextNode(t.label + " ("));
      var cnt = makeEl("span", "wt-tier-cnt", "0");
      countSpans[t.key] = cnt;
      btn.appendChild(cnt);
      btn.appendChild(document.createTextNode(")"));
      tierBar.appendChild(btn);
      tierButtons.push(btn);
    }

    var statusGroup = makeEl("div", "wt-fleet-status-group");
    var statusBadge = makeEl("span", "wt-live-status");
    var liveDot = makeEl("span", "wt-live-dot is-offline");
    var liveMode = makeEl("span", "wt-live-mode", "CONNECTING");
    statusBadge.appendChild(liveDot);
    statusBadge.appendChild(liveMode);

    var refreshBtn = makeEl("button", "wt-btn wt-fleet-refresh-btn", "Refresh");
    refreshBtn.type = "button";

    statusGroup.appendChild(statusBadge);
    statusGroup.appendChild(refreshBtn);
    topbar.appendChild(tierBar);
    topbar.appendChild(statusGroup);
    rootEl.appendChild(topbar);

    // Macro Verdict Banner
    var macroBanner = makeEl("div", "wt-macro-banner");
    var macroLeft = makeEl("div", "wt-macro-left");
    var macroTag = makeEl("span", "wt-macro-tag", "MACRO #0");
    var macroVerdict = makeEl("span", "wt-macro-verdict", "Connecting to Watchtower v2...");
    macroLeft.appendChild(macroTag);
    macroLeft.appendChild(macroVerdict);
    var macroTs = makeEl("span", "wt-macro-ts", "--:--");
    macroBanner.appendChild(macroLeft);
    macroBanner.appendChild(macroTs);
    rootEl.appendChild(macroBanner);

    // Responsive Split Grid
    var grid = makeEl("div", "wt-fleet-grid");

    // Left: Fleet Triage Feed
    var feedCol = makeEl("div", "wt-fleet-col wt-fleet-col-feed");
    var feedHead = makeEl("div", "wt-fleet-col-head");
    feedHead.appendChild(makeEl("span", "wt-fleet-col-title", "Fleet Triage Feed"));
    var feedMeta = makeEl("span", "wt-fleet-col-meta");
    var healMode = makeEl("span", "wt-heal-mode tone-muted", "Heal: --");
    var scanBadge = makeEl("span", "wt-scan-badge", "watchtower.v2");
    feedMeta.appendChild(healMode);
    feedMeta.appendChild(makeEl("span", "wt-meta-sep", " · "));
    feedMeta.appendChild(scanBadge);
    feedHead.appendChild(feedMeta);

    var feedList = makeEl("div", "wt-triage-list");
    feedList.appendChild(makeEl("div", "wt-fleet-empty", "Loading live fleet state..."));
    feedCol.appendChild(feedHead);
    feedCol.appendChild(feedList);

    // Right: Live 0-Token Pulse + KPIs + 24h SVG
    var pulseCol = makeEl("div", "wt-fleet-col wt-fleet-col-pulse");
    var pulseHead = makeEl("div", "wt-fleet-col-head");
    pulseHead.appendChild(makeEl("span", "wt-fleet-col-title", "Live 0-Token Pulse"));
    var streamTs = makeEl("span", "wt-stream-ts", "--:--:--");
    pulseHead.appendChild(streamTs);
    pulseCol.appendChild(pulseHead);

    // 3-card Live Pulse sensor strip
    var pulseGrid = makeEl("div", "wt-pulse-grid");
    var gitCard = makeEl("div", "wt-sensor-card");
    gitCard.appendChild(makeEl("div", "wt-sensor-label", "Latest Git"));
    var liveGit = makeEl("div", "wt-sensor-val", "--");
    gitCard.appendChild(liveGit);

    var ocCard = makeEl("div", "wt-sensor-card");
    ocCard.appendChild(makeEl("div", "wt-sensor-label", "OpenCode DB"));
    var liveOc = makeEl("div", "wt-sensor-val", "--");
    ocCard.appendChild(liveOc);

    var loadCard = makeEl("div", "wt-sensor-card");
    loadCard.appendChild(makeEl("div", "wt-sensor-label", "CPU Load (1m)"));
    var liveLoad = makeEl("div", "wt-sensor-val", "--");
    loadCard.appendChild(liveLoad);

    pulseGrid.appendChild(gitCard);
    pulseGrid.appendChild(ocCard);
    pulseGrid.appendChild(loadCard);
    pulseCol.appendChild(pulseGrid);

    // 3 KPI Cards: 24h Tokens, Vibe Score, AI Psychosis Index
    var kpiStrip = makeEl("div", "wt-kpi-strip");

    var tokCard = makeEl("div", "wt-kpi-card");
    var tokLabel = makeEl("div", "wt-kpi-card-label", "24h Tok (--%)");
    var tokVal = makeEl("div", "wt-kpi-card-val", "--");
    tokCard.appendChild(tokLabel);
    tokCard.appendChild(tokVal);

    var vibeCard = makeEl("div", "wt-kpi-card");
    var vibeLabel = makeEl("div", "wt-kpi-card-label", "Vibe · --h Zzz");
    var vibeVal = makeEl("div", "wt-kpi-card-val tone-pass", "--/100");
    vibeCard.appendChild(vibeLabel);
    vibeCard.appendChild(vibeVal);

    var psyCard = makeEl("div", "wt-kpi-card wt-psychosis-card");
    psyCard.setAttribute("tabindex", "0");
    psyCard.setAttribute("role", "button");
    psyCard.setAttribute("aria-expanded", "false");
    psyCard.setAttribute("aria-describedby", tipId);
    var psyHead = makeEl("div", "wt-kpi-card-label wt-psychosis-head");
    psyHead.appendChild(makeEl("span", "", "AI Psychosis"));
    var psyIcon = makeEl("span", "wt-psychosis-info", "ⓘ");
    psyIcon.setAttribute("aria-hidden", "true");
    psyHead.appendChild(psyIcon);
    var psyVal = makeEl("div", "wt-kpi-card-val tone-warn", "--/100");

    var psyTip = makeEl("div", "wt-psychosis-tip");
    psyTip.id = tipId;
    psyTip.setAttribute("role", "tooltip");
    var psyTipTitle = makeEl("div", "wt-psychosis-tip-title tone-warn", "AI Psychosis Index");
    var psyTipBody = makeEl("div", "wt-psychosis-tip-body", "Waiting for telemetry...");
    psyTip.appendChild(psyTipTitle);
    psyTip.appendChild(psyTipBody);

    psyCard.appendChild(psyHead);
    psyCard.appendChild(psyVal);
    psyCard.appendChild(psyTip);

    kpiStrip.appendChild(tokCard);
    kpiStrip.appendChild(vibeCard);
    kpiStrip.appendChild(psyCard);
    pulseCol.appendChild(kpiStrip);

    // 24h Compute & Sleep Cycle SVG
    var cycleBlock = makeEl("div", "wt-cycle-block");
    var cycleHead = makeEl("div", "wt-cycle-head");
    var cycleSummary = makeEl("span", "wt-cycle-summary", "24h Cycle (Compute + Sleep)");
    var cycleTotals = makeEl("span", "wt-cycle-totals", "--c · -- st");
    cycleHead.appendChild(cycleSummary);
    cycleHead.appendChild(cycleTotals);
    var pulseChart = makeEl("div", "wt-pulse-chart");
    cycleBlock.appendChild(cycleHead);
    cycleBlock.appendChild(pulseChart);
    pulseCol.appendChild(cycleBlock);

    grid.appendChild(feedCol);
    grid.appendChild(pulseCol);
    rootEl.appendChild(grid);
    container.appendChild(rootEl);

    inst.refs = {
      rootEl: rootEl,
      tierBar: tierBar,
      tierButtons: tierButtons,
      counts: countSpans,
      liveDot: liveDot,
      liveMode: liveMode,
      refreshBtn: refreshBtn,
      macroTag: macroTag,
      macroVerdict: macroVerdict,
      macroTs: macroTs,
      healMode: healMode,
      scanBadge: scanBadge,
      feedList: feedList,
      streamTs: streamTs,
      liveGit: liveGit,
      liveOc: liveOc,
      liveLoad: liveLoad,
      tokLabel: tokLabel,
      tokVal: tokVal,
      vibeLabel: vibeLabel,
      vibeVal: vibeVal,
      psyCard: psyCard,
      psyVal: psyVal,
      psyTip: psyTip,
      psyTipTitle: psyTipTitle,
      psyTipBody: psyTipBody,
      cycleSummary: cycleSummary,
      cycleTotals: cycleTotals,
      pulseChart: pulseChart
    };
  }

  function fetchWatchtowerState(inst, forceRefresh) {
    if (!inst || inst.unmounted || typeof fetch !== "function") return Promise.resolve(null);
    var url = inst.baseUrl + "/api/v2/watchtower/state" + (forceRefresh ? "?refresh=1" : "");
    return fetch(url, { cache: "no-store", headers: { Accept: "application/json" } })
      .then(function (resp) {
        if (!resp.ok) throw new Error("HTTP " + resp.status);
        return resp.json();
      })
      .then(function (data) {
        if (inst.unmounted) return null;
        if (data && typeof data === "object") {
          applyStateToInstance(inst, data);
          if (!inst.sseOpen) {
            setStatus(inst, "poll", "POLL");
          }
        }
        return data;
      })
      .catch(function () {
        if (!inst.unmounted && !inst.sseOpen) {
          setStatus(inst, "offline", "OFFLINE");
        }
        return null;
      });
  }

  function startPollFallback(inst) {
    if (!inst || inst.unmounted || inst.pollTimer) return;
    fetchWatchtowerState(inst, false);
    inst.pollTimer = setInterval(function () {
      if (inst.unmounted) return;
      fetchWatchtowerState(inst, false);
    }, inst.pollIntervalMs);
  }

  function stopPollFallback(inst) {
    if (inst && inst.pollTimer) {
      clearInterval(inst.pollTimer);
      inst.pollTimer = null;
    }
  }

  function connectStream(inst) {
    if (!inst || inst.unmounted) return;
    if (inst.eventSource) {
      try { inst.eventSource.close(); } catch (_) {}
      inst.eventSource = null;
    }
    if (typeof EventSource !== "function") {
      setStatus(inst, "poll", "POLL");
      startPollFallback(inst);
      return;
    }
    try {
      var es = new EventSource(inst.baseUrl + "/api/v2/watchtower/stream");
      inst.eventSource = es;
      es.onopen = function () {
        if (inst.unmounted) return;
        inst.sseOpen = true;
        stopPollFallback(inst);
        setStatus(inst, "live", "LIVE SSE · 0 TOK");
      };
      var handlePayload = function (ev) {
        if (inst.unmounted || !ev || !ev.data) return;
        try {
          var payload = JSON.parse(ev.data);
          if (payload && typeof payload === "object") {
            if (payload.items || payload.counts) {
              applyStateToInstance(inst, payload);
            } else if (payload.live && inst.state) {
              inst.state.live = payload.live;
              updateLiveSensors(inst, payload.live);
            } else if (payload.ts || payload.git_age_s !== undefined || payload.load1 !== undefined) {
              if (inst.state) inst.state.live = payload;
              updateLiveSensors(inst, payload);
            }
          }
        } catch (_) {}
      };
      es.onmessage = handlePayload;
      if (typeof es.addEventListener === "function") {
        es.addEventListener("state", handlePayload);
        es.addEventListener("pulse", handlePayload);
      }
      es.onerror = function () {
        if (inst.unmounted) return;
        inst.sseOpen = false;
        setStatus(inst, "poll", "POLL");
        startPollFallback(inst);
      };
    } catch (_) {
      inst.sseOpen = false;
      setStatus(inst, "poll", "POLL");
      startPollFallback(inst);
    }
  }

  function bindEvents(inst) {
    var refs = inst.refs;
    var onTierClick = function (ev) {
      var target = ev && ev.target;
      var btn = null;
      if (target && typeof target.closest === "function") {
        btn = target.closest(".wt-tier-btn");
      } else if (target && typeof target.getAttribute === "function" && target.getAttribute("data-tier")) {
        btn = target;
      }
      if (!btn) return;
      var tier = btn.getAttribute("data-tier");
      if (!tier) return;
      inst.activeTier = tier;
      for (var i = 0; i < refs.tierButtons.length; i++) {
        var b = refs.tierButtons[i];
        var isAct = b.getAttribute("data-tier") === tier;
        if (b.classList) b.classList.toggle("active", isAct);
        if (typeof b.setAttribute === "function") {
          b.setAttribute("aria-selected", isAct ? "true" : "false");
        }
      }
      renderTriageFeed(inst);
    };
    refs.tierBar.addEventListener("click", onTierClick);
    inst.cleanups.push(function () {
      if (typeof refs.tierBar.removeEventListener === "function") {
        refs.tierBar.removeEventListener("click", onTierClick);
      }
    });

    var onRefreshClick = function () {
      fetchWatchtowerState(inst, true);
    };
    refs.refreshBtn.addEventListener("click", onRefreshClick);
    inst.cleanups.push(function () {
      if (typeof refs.refreshBtn.removeEventListener === "function") {
        refs.refreshBtn.removeEventListener("click", onRefreshClick);
      }
    });

    var onPsyClick = function (ev) {
      if (ev && typeof ev.stopPropagation === "function") ev.stopPropagation();
      setPsychosisPinned(inst, !inst.psyPinned);
    };
    var onPsyKeydown = function (ev) {
      if (!ev) return;
      if (ev.key === "Enter" || ev.key === " ") {
        if (typeof ev.preventDefault === "function") ev.preventDefault();
        setPsychosisPinned(inst, !inst.psyPinned);
      } else if (ev.key === "Escape") {
        setPsychosisPinned(inst, false);
      }
    };
    refs.psyCard.addEventListener("click", onPsyClick);
    refs.psyCard.addEventListener("keydown", onPsyKeydown);
    inst.cleanups.push(function () {
      if (typeof refs.psyCard.removeEventListener === "function") {
        refs.psyCard.removeEventListener("click", onPsyClick);
        refs.psyCard.removeEventListener("keydown", onPsyKeydown);
      }
    });

    if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
      var onDocClick = function (ev) {
        if (!inst.psyPinned) return;
        var tgt = ev && ev.target;
        if (refs.psyCard && typeof refs.psyCard.contains === "function" && tgt && refs.psyCard.contains(tgt)) {
          return;
        }
        setPsychosisPinned(inst, false);
      };
      var onDocKeydown = function (ev) {
        if (inst.psyPinned && ev && ev.key === "Escape") {
          setPsychosisPinned(inst, false);
        }
      };
      document.addEventListener("click", onDocClick);
      document.addEventListener("keydown", onDocKeydown);
      inst.cleanups.push(function () {
        if (typeof document.removeEventListener === "function") {
          document.removeEventListener("click", onDocClick);
          document.removeEventListener("keydown", onDocKeydown);
        }
      });
    }
  }

  function unmount(container) {
    if (!container) return;
    var inst = container.__agyisHudFleet;
    if (inst) {
      inst.unmounted = true;
      inst.sseOpen = false;
      if (inst.eventSource) {
        try { inst.eventSource.close(); } catch (_) {}
        inst.eventSource = null;
      }
      stopPollFallback(inst);
      for (var i = 0; i < inst.cleanups.length; i++) {
        try { inst.cleanups[i](); } catch (_) {}
      }
      inst.cleanups = [];
      delete container.__agyisHudFleet;
    }
    clearNode(container);
  }

  function mount(container, options) {
    if (!container) return null;
    unmount(container);
    var opts = options && typeof options === "object" ? options : {};
    var inst = {
      container: container,
      baseUrl: typeof opts.baseUrl === "string" ? opts.baseUrl.replace(/\/+$/, "") : "",
      pollIntervalMs: Number(opts.pollIntervalMs) > 0 ? Number(opts.pollIntervalMs) : DEFAULT_POLL_MS,
      activeTier: "priority",
      state: null,
      psyPinned: false,
      sseOpen: false,
      eventSource: null,
      pollTimer: null,
      unmounted: false,
      cleanups: [],
      refs: null
    };
    container.__agyisHudFleet = inst;
    buildDom(container, inst);
    bindEvents(inst);
    if (opts.initialState && typeof opts.initialState === "object") {
      applyStateToInstance(inst, opts.initialState);
    }
    if (opts.connect !== false) {
      fetchWatchtowerState(inst, false);
      connectStream(inst);
    } else {
      setStatus(inst, "poll", "SNAPSHOT");
    }
    return inst;
  }

  function renderState(container, state) {
    if (!container) return;
    var inst = container.__agyisHudFleet;
    if (!inst) {
      inst = mount(container, { connect: false });
    }
    applyStateToInstance(inst, state);
  }

  var api = {
    mount: mount,
    unmount: unmount,
    renderState: renderState,
    renderPulseChart: renderPulseChart,
    formatAge: formatAge
  };

  if (typeof window !== "undefined") {
    window.AgyisHudFleet = api;
  }
  if (root && typeof root === "object") {
    root.AgyisHudFleet = api;
  }
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : this));
