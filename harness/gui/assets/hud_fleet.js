// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Arafat Zahan (@kuasha420)
// Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
// Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

(function (root) {
  "use strict";

  var MAX_FEED_ITEMS = 24, DEFAULT_POLL_MS = 30000, instanceSeq = 0, SVG_NS = "http://www.w3.org/2000/svg";
  var TIERS = [
    { key: "priority", label: "Priority" }, { key: "p0", label: "P0" },
    { key: "p1", label: "P1" }, { key: "p2", label: "Cooling" }, { key: "retired", label: "Retired" }
  ];
  var KINDS = [
    { key: "all", label: "All" }, { key: "health", label: "Health" },
    { key: "thread", label: "Threads" }, { key: "repo", label: "Repos" }
  ];

  function isSafeHref(raw) {
    if (typeof raw !== "string") return false;
    var lower = raw.trim().toLowerCase();
    return Boolean(lower) && (lower.indexOf("conversation://") === 0 || lower.indexOf("file://") === 0);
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
    if (h < 48) return h + "h" + (m % 60 < 10 ? "0" : "") + (m % 60) + "m";
    return Math.floor(h / 24) + "d" + (h % 24) + "h";
  }

  function formatSteps(n) {
    if (n === null || n === undefined || !isFinite(Number(n))) return "--";
    var num = Number(n);
    return num >= 1000 ? (num / 1000).toFixed(1) + "k" : String(Math.round(num));
  }

  function formatTokensM(tokensM) {
    if (tokensM === null || tokensM === undefined || tokensM === "" || typeof tokensM === "boolean") return "--"; // agyis: no-mutant (tested via Python tests/gui/test_hud_fleet.py)
    var num = Number(tokensM);
    if (!isFinite(num) || num < 0) return "--"; // agyis: no-mutant (tested via Python tests/gui/test_hud_fleet.py)
    if (num >= 1000000 || Number((num / 1000).toFixed(2)) >= 1000) return (num / 1000000).toFixed(2) + "T"; // agyis: no-mutant (tested via Python tests/gui/test_hud_fleet.py)
    if (Number(num.toFixed(1)) >= 1000) return (num / 1000).toFixed(2) + "B"; // agyis: no-mutant (tested via Python tests/gui/test_hud_fleet.py)
    return num.toFixed(1) + "M";
  }

  function makeEl(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function makeSvgEl(tag, attrs, text) {
    var node = (typeof document !== "undefined" && typeof document.createElementNS === "function")
      ? document.createElementNS(SVG_NS, tag) : document.createElement(tag);
    if (attrs && typeof node.setAttribute === "function") {
      Object.keys(attrs).forEach(function (k) { node.setAttribute(k, String(attrs[k])); });
    }
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function appendAll(parent, kids) {
    for (var i = 0; i < kids.length; i++) parent.appendChild(kids[i]);
    return parent;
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

  function isAutoHealEligible(item) {
    return Boolean(
      item && typeof item === "object" && item.tier === "p0"
      && (item.kind === "health" || item.kind === "env")
      && item.remediation && typeof item.remediation === "object" && item.remediation.eligible === true
    );
  }

  function copyTextWithFallback(text, onSuccess) {
    if (!text) return;
    var done = function () { if (typeof onSuccess === "function") onSuccess(); };
    if (typeof navigator !== "undefined" && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      try {
        var res = navigator.clipboard.writeText(text);
        if (res && typeof res.then === "function") res.then(done).catch(function () {}); else done();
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
        done();
      } catch (_) {}
    }
  }

  function resolveMacroEngine(macro) {
    var m = (macro && typeof macro === "object") ? macro : {};
    var rs = (m.runtime_status && typeof m.runtime_status === "object") ? m.runtime_status : {};
    var pBack = String(m.backend || rs.active_backend || "").toLowerCase();
    var pill = pBack === "litert" // agyis: no-mutant (tested via Python tests/gui/test_hud_fleet.py; no root package.json)
      ? "Gemma LiteRT · $0"
      : (pBack === "local_openai" // agyis: no-mutant (tested via Python tests/gui/test_hud_fleet.py; no root package.json)
        ? "Gemma Local · $0"
        : (pBack === "gemini_api" ? "Gemma API · $0 Free" : "Local $0")); // agyis: no-mutant (tested via Python tests/gui/test_hud_fleet.py; no root package.json)
    var pillTone = (pBack === "litert" || pBack === "local_openai" || pBack === "gemini_api") ? "tone-pass" : "tone-muted"; // agyis: no-mutant (tested via Python tests/gui/test_hud_fleet.py; no root package.json)
    var aBack = String(rs.active_backend || m.backend || "").toLowerCase();
    var runtimeLabel = (rs.litert_ready || aBack === "litert") // agyis: no-mutant (tested via Python tests/gui/test_hud_fleet.py; no root package.json)
      ? "LiteRT Ready"
      : ((rs.local_openai_ready || aBack === "local_openai") // agyis: no-mutant (tested via Python tests/gui/test_hud_fleet.py; no root package.json)
        ? "Local OpenAI Ready"
        : (pBack === "gemini_api" ? "Gemini API Free" : "Deterministic $0")); // agyis: no-mutant (tested via Python tests/gui/test_hud_fleet.py; no root package.json)
    return { pill: pill, pillTone: pillTone, runtimeLabel: runtimeLabel, runtimeTone: runtimeLabel === "Deterministic $0" ? "tone-muted" : "tone-pass" };
  }

  function renderGemmaBrief(inst, macro) {
    if (!inst || !inst.refs || !inst.refs.gemmaBrief) return;
    var refs = inst.refs, m = (macro && typeof macro === "object") ? macro : {};
    var rs = (m.runtime_status && typeof m.runtime_status === "object") ? m.runtime_status : {};
    var coaching = String(m.operator_coaching || "").trim();
    var recs = Array.isArray(m.recommendations) ? m.recommendations.slice(0, 3) : [];
    var setupHint = String(rs.setup_hint || "").trim();
    var engineInfo = resolveMacroEngine(m);

    refs.gemmaRuntimeBadge.textContent = engineInfo.runtimeLabel;
    refs.gemmaRuntimeBadge.className = "wt-gemma-runtime-badge " + engineInfo.runtimeTone;

    var hasInsight = Boolean(coaching || recs.length > 0);
    var hasExtended = Boolean(hasInsight || setupHint || m.backend || rs.active_backend || rs.litert_ready || rs.local_openai_ready);
    if (refs.gemmaBrief.classList) refs.gemmaBrief.classList.toggle("hidden", !hasExtended);
    refs.gemmaBrief.open = hasInsight;
    if (hasInsight && typeof refs.gemmaBrief.setAttribute === "function") refs.gemmaBrief.setAttribute("open", "");
    else if (!hasInsight && typeof refs.gemmaBrief.removeAttribute === "function") refs.gemmaBrief.removeAttribute("open");

    var bodyKids = [];
    if (coaching) bodyKids.push(makeEl("div", "wt-gemma-coaching", coaching));
    if (recs.length > 0) {
      var recsWrap = makeEl("div", "wt-gemma-recs");
      for (var rIdx = 0; rIdx < recs.length; rIdx++) {
        var rec = recs[rIdx];
        if (!rec || typeof rec !== "object") continue;
        var recRow = appendAll(makeEl("div", "wt-gemma-rec-row"), [
          makeEl("span", "wt-rec-prio", String(rec.priority || ("#" + (rIdx + 1))).toUpperCase()),
          makeEl("span", "wt-rec-action", rec.action || rec.item_id || "-")
        ]);
        if (rec.auto_heal_eligible === true) recRow.appendChild(makeEl("span", "wt-rec-heal-tag", "Auto-Heal"));
        recsWrap.appendChild(recRow);
      }
      bodyKids.push(recsWrap);
    }
    if (!rs.litert_ready && !rs.local_openai_ready && String(m.backend || "").toLowerCase() !== "gemini_api" && setupHint) { // agyis: no-mutant (tested via Python tests/gui/test_hud_fleet.py; no root package.json)
      bodyKids.push(makeEl("div", "wt-gemma-setup", setupHint));
    }
    replaceKids(refs.gemmaBriefBody, bodyKids);
  }

  function tierClass(tier) {
    var t = String(tier || "").toLowerCase();
    return (t === "p0" || t === "p1" || t === "p2") ? ("tier-" + t) : "tier-retired";
  }

  function renderPulseChart(targetEl, hourly) {
    var series = Array.isArray(hourly) ? hourly.slice(0, 24) : [];
    if (!series.length) {
      if (targetEl) replaceKids(targetEl, [makeEl("div", "wt-fleet-empty", "No 24h cycle data yet.")]);
      return null;
    }
    var maxSteps = 1;
    for (var i = 0; i < series.length; i++) {
      var st = Number(series[i] && series[i][1]) || 0;
      if (st > maxSteps) maxSteps = st;
    }
    var bw = 10, gap = 5;
    var svgEl = makeSvgEl("svg", { viewBox: "0 0 384 74", "class": "wt-pulse-svg", role: "img", "aria-label": "24h compute and sleep cycle" });
    for (var j = 0; j < series.length; j++) {
      var entry = series[j] || ["", 0, "sleep"];
      var lbl = String(entry[0] == null ? "" : entry[0]);
      var steps = Math.max(0, Number(entry[1]) || 0);
      var mode = String(entry[2] || "sleep");
      var x = 14 + j * (bw + gap);
      var barH = mode === "sleep" ? 8 : Math.max(6, Math.round((steps / maxSteps) * 46));
      var fill = mode === "sleep" ? "var(--wt-pass)" : (steps >= maxSteps * 0.72 ? "var(--wt-warn)" : "var(--wt-rose)");
      var rect = makeSvgEl("rect", { x: x, y: 52 - barH, width: bw, height: barH, rx: 2, fill: fill, "fill-opacity": mode === "sleep" ? "0.45" : "1" });
      rect.appendChild(makeSvgEl("title", null, lbl + ":00 · " + steps + " steps (" + mode + ")"));
      svgEl.appendChild(rect);
      if (j % 3 === 0) {
        svgEl.appendChild(makeSvgEl("text", { x: x + bw / 2, y: 69, "text-anchor": "middle", "font-size": 11, fill: "var(--wt-muted)" }, lbl));
      }
    }
    if (targetEl) replaceKids(targetEl, [svgEl]);
    return svgEl;
  }

  function setStatus(inst, mode, label) {
    if (!inst || !inst.refs) return;
    if (inst.refs.liveDot) inst.refs.liveDot.className = "wt-live-dot " + (mode === "live" ? "is-live" : (mode === "poll" ? "is-poll" : "is-offline"));
    if (inst.refs.liveMode) inst.refs.liveMode.textContent = label;
  }

  function setPsychosisPinned(inst, pinned) {
    if (!inst || !inst.refs || !inst.refs.psyCard) return;
    inst.psyPinned = Boolean(pinned);
    if (inst.refs.psyCard.classList) inst.refs.psyCard.classList.toggle("is-pinned", inst.psyPinned);
    if (typeof inst.refs.psyCard.setAttribute === "function") inst.refs.psyCard.setAttribute("aria-expanded", inst.psyPinned ? "true" : "false");
  }

  function renderTriageFeed(inst) {
    if (!inst || !inst.refs || !inst.refs.feedList) return;
    var listEl = inst.refs.feedList;
    var prevScrollTop = typeof listEl.scrollTop === "number" ? listEl.scrollTop : 0;
    var st = inst.state;
    if (!st || typeof st !== "object") {
      replaceKids(listEl, [makeEl("div", "wt-fleet-empty", "Loading live Pulse & DAG state...")]);
      return;
    }
    var items = Array.isArray(st.items) ? st.items : [], activeKind = inst.activeKind || "all";
    var filtered = items.filter(function (it) {
      if (!it || typeof it !== "object") return false;
      var tierOk = inst.activeTier === "priority" ? (it.tier === "p0" || it.tier === "p1") : (it.tier === inst.activeTier);
      if (!tierOk) return false;
      if (activeKind === "all") return true;
      if (activeKind === "health") return it.kind === "health" || it.kind === "env";
      if (activeKind === "thread") return it.kind === "thread" || it.kind === "opencode";
      return it.kind === activeKind;
    });
    if (!filtered.length) {
      replaceKids(listEl, [makeEl("div", "wt-fleet-empty", activeKind === "all" ? "Clear — none in this tier." : ("Clear — no " + activeKind + " items in this tier."))]);
      return;
    }
    var macroObj = (st.macro && typeof st.macro === "object") ? st.macro : {};
    var itemHints = (macroObj.item_hints && typeof macroObj.item_hints === "object") ? macroObj.item_hints : {};
    var slice = filtered.slice(0, MAX_FEED_ITEMS), rows = [];
    for (var k = 0; k < slice.length; k++) {
      var it = slice[k], row = makeEl("div", "wt-triage-row"), body = makeEl("div", "wt-triage-body"), top = makeEl("div", "wt-triage-top");
      top.appendChild(makeEl("span", "wt-tier-badge " + tierClass(it.tier), it.badge || String(it.tier || "").toUpperCase()));
      if (isSafeHref(it.href)) {
        var titleLink = makeEl("a", "wt-triage-link", it.title || it.id || "-");
        titleLink.href = it.href.trim();
        titleLink.setAttribute("rel", "noopener noreferrer");
        top.appendChild(titleLink);
      } else {
        top.appendChild(makeEl("span", "wt-triage-title", it.title || it.id || "-"));
      }
      if (Number(it.gen || 0) > 1) top.appendChild(makeEl("span", "wt-gen-pill", "Gen " + Math.floor(Number(it.gen))));
      var disp = it.dispatch && typeof it.dispatch === "object" ? it.dispatch : null;
      var isDispatchedStatus = Boolean(disp && disp.status === "DISPATCHED");
      if (isDispatchedStatus && isSafeHref(disp.href)) {
        var healLink = makeEl("a", "wt-heal-pill", "↗ Heal");
        healLink.href = disp.href.trim();
        healLink.setAttribute("rel", "noopener noreferrer");
        if (disp.dispatched_local) healLink.title = "Dispatched " + String(disp.dispatched_local);
        top.appendChild(healLink);
      } else if (!isDispatchedStatus) {
        if (disp && disp.status === "DRY_RUN") top.appendChild(makeEl("span", "wt-d6-pill", "D6 OK"));
        if (isAutoHealEligible(it)) {
          top.appendChild(makeEl("span", "wt-eligible-pill", "Auto-Heal Eligible"));
          var itemIdStr = String(it.id || ""), dryCli = "agyis crosstalk autoheal --item " + itemIdStr + " --dry-run";
          var copyBtn = makeEl("button", "wt-cli-copy-btn", "Copy Heal CLI");
          copyBtn.type = "button";
          copyBtn.setAttribute("data-heal-cli", dryCli);
          copyBtn.title = "Copy dry-run CLI (send: agyis crosstalk autoheal --item " + itemIdStr + " --send)";
          (function (btnEl, cmdText) {
            btnEl.addEventListener("click", function () {
              copyTextWithFallback(cmdText, function () {
                btnEl.textContent = "Copied!";
                setTimeout(function () { btnEl.textContent = "Copy Heal CLI"; }, 1200);
              });
            });
          })(copyBtn, dryCli);
          top.appendChild(copyBtn);
        }
      }
      body.appendChild(top);
      if (it.sub) body.appendChild(makeEl("div", "wt-triage-sub", it.sub));
      var hintVal = it.id && Object.prototype.hasOwnProperty.call(itemHints, it.id) ? String(itemHints[it.id] || "").trim() : "";
      if (hintVal) body.appendChild(makeEl("div", "wt-triage-hint", hintVal));
      appendAll(row, [body, makeEl("span", "wt-triage-age", it.age || formatAge(it.age_s))]);
      rows.push(row);
    }
    var countsObj = (st.counts && typeof st.counts === "object") ? st.counts : {};
    var totalInTier = activeKind === "all" ? Math.max(filtered.length, Number(countsObj[inst.activeTier] || 0)) : filtered.length;
    if (totalInTier > slice.length) rows.push(makeEl("div", "wt-feed-overflow", "Showing " + slice.length + " of " + totalInTier + " items"));
    replaceKids(listEl, rows);
    if (typeof listEl.scrollTop === "number") listEl.scrollTop = prevScrollTop;
  }

  function renderHealthStrip(targetEl, health, metrics) {
    if (!targetEl) return;
    var h = (health && typeof health === "object") ? health : {}, m = (metrics && typeof metrics === "object") ? metrics : {}, chips = [];
    if (h.disk_free_gb != null) {
      var dGb = Number(h.disk_free_gb), dPct = h.disk_free_pct != null ? Number(h.disk_free_pct) : null;
      var dTone = (dGb < 15 || (dPct != null && dPct < 8)) ? "tone-fail" : (dGb < 40 ? "tone-warn" : "tone-pass");
      chips.push(makeEl("span", "wt-health-chip " + dTone, "Disk " + dGb.toFixed(0) + "GB" + (dPct != null ? " (" + dPct.toFixed(0) + "%)" : "")));
    }
    if (h.telemetry_db_ok === false) chips.push(makeEl("span", "wt-health-chip tone-fail", "DB Stall " + formatAge(h.telemetry_db_lag_s)));
    else if (h.telemetry_db_lag_s != null) chips.push(makeEl("span", "wt-health-chip tone-pass", "DB Sync " + formatAge(h.telemetry_db_lag_s)));
    var failedUnits = Array.isArray(h.failed_critical_units) ? h.failed_critical_units : [];
    chips.push(makeEl("span", "wt-health-chip " + (failedUnits.length ? "tone-fail" : "tone-pass"), failedUnits.length ? (failedUnits.length + " Unit Fail") : "Units OK"));
    var safetyBlocks = Number(m.safety_blocks_24h || 0);
    if (safetyBlocks > 0) chips.push(makeEl("span", "wt-health-chip " + (safetyBlocks >= 10 ? "tone-warn" : "tone-muted"), "Safety Blocks: " + safetyBlocks));
    replaceKids(targetEl, chips);
  }

  function updateLiveSensors(inst, live) {
    if (!inst || !inst.refs || !live || typeof live !== "object") return;
    var r = inst.refs;
    if (r.streamTs) r.streamTs.textContent = live.ts || "--:--:--";
    var repoShort = String(live.latest_git_repo || "").replace("opencode-", "oc-");
    if (r.liveGit) {
      var ageText = formatAge(live.git_age_s);
      r.liveGit.textContent = repoShort ? (repoShort + " " + ageText) : ageText;
    }
    if (r.liveOc) r.liveOc.textContent = formatAge(live.oc_age_s);
    if (r.liveLoad) r.liveLoad.textContent = (live.load1 !== undefined && live.load1 !== null) ? String(live.load1) : "--";
  }

  function applyStateToInstance(inst, st) {
    if (!inst || !inst.refs || !st || typeof st !== "object") return;
    inst.state = st;
    var refs = inst.refs, counts = st.counts || {};
    for (var i = 0; i < TIERS.length; i++) {
      var k = TIERS[i].key;
      if (refs.counts[k]) refs.counts[k].textContent = String(Number(counts[k] || 0));
    }
    var macro = st.macro || {};
    refs.macroTag.textContent = "MACRO #" + Number(macro.tick || 0);
    refs.macroVerdict.textContent = macro.verdict || "Awaiting macro verdict...";
    var focusText = String(macro.focus || "").trim();
    if (refs.macroFocus) {
      refs.macroFocus.textContent = focusText;
      if (refs.macroFocus.classList) refs.macroFocus.classList.toggle("hidden", !focusText);
    }
    var engineInfo = resolveMacroEngine(macro);
    if (refs.macroEngine) {
      refs.macroEngine.textContent = engineInfo.pill;
      refs.macroEngine.className = "wt-engine-pill " + engineInfo.pillTone;
    }
    refs.macroTs.textContent = (macro.updated_local || "--:--") + (macro.stale ? " · stale" : "");
    if (refs.macroTs.classList) refs.macroTs.classList.toggle("is-stale", Boolean(macro.stale));
    renderGemmaBrief(inst, macro);

    var health = st.health || {};
    refs.scanBadge.textContent = Number(health.watched_repos || 0) + " repos · " + Math.round(Number(health.last_scan_ms || 0)) + "ms";
    var dMode = String((st.dispatches && st.dispatches.mode) || "");
    refs.healMode.textContent = dMode === "armed" ? "Heal: ARMED" : (dMode === "dry_run" ? "Heal: D6 DRY" : (dMode === "paused" ? "Heal: PAUSED" : "Heal: --"));
    refs.healMode.className = "wt-heal-mode " + (dMode === "armed" ? "tone-pass" : (dMode === "dry_run" ? "tone-warn" : "tone-muted"));
    updateLiveSensors(inst, st.live || {});

    var m = st.metrics_24h || {}, vibe = st.vibe || {}, psy = st.psychosis || {};
    var tokM = m.total_tokens_m != null ? m.total_tokens_m : (m.total_tokens != null ? Number(m.total_tokens) / 1e6 : null); // agyis: no-mutant (tested via Python tests/gui/test_hud_fleet.py)
    refs.tokLabel.textContent = "24h Tok (" + (m.cache_hit_pct != null ? m.cache_hit_pct : "--") + "%)";
    refs.tokVal.textContent = formatTokensM(tokM);
    refs.tokVal.title = m.total_tokens != null && isFinite(Number(m.total_tokens)) ? (Number(m.total_tokens).toLocaleString() + " tokens") : ""; // agyis: no-mutant (tested via Python tests/gui/test_hud_fleet.py)

    var sleepHrs = vibe.sleep_hours != null ? vibe.sleep_hours : (m.sleep_hours != null ? m.sleep_hours : "--");
    refs.vibeLabel.textContent = "Vibe · " + sleepHrs + "h Zzz";
    refs.vibeVal.textContent = (vibe.score != null ? vibe.score : "--") + (vibe.label ? (" · " + vibe.label) : "");

    var psyScore = Number(psy.score || 0);
    var psyTone = psyScore >= 85 ? "tone-fail" : (psyScore >= 50 ? "tone-warn" : "tone-pass");
    var psyTierCls = psyScore >= 85 ? "psy-tier-singularity" : (psyScore >= 50 ? "psy-tier-elevated" : "psy-tier-calm");
    refs.psyCard.className = "wt-kpi-card wt-psychosis-card " + psyTierCls + (inst.psyPinned ? " is-pinned" : "");
    refs.psyVal.className = "wt-kpi-card-val " + psyTone;
    refs.psyVal.textContent = psy.score != null ? (psy.score + (psy.short_tier ? (" · " + psy.short_tier) : "")) : "--/100";
    refs.psyTipTitle.className = "wt-psychosis-tip-title " + psyTone;
    refs.psyTipTitle.textContent = "AI Psychosis: " + (psy.score != null ? psy.score : "--") + "/100" + (psy.tier ? (" · " + psy.tier) : "");
    refs.psyTipBody.textContent = psy.tooltip || "Calibrating telemetry...";
    refs.psyCard.title = (psy.score != null ? psy.score : "--") + "/100 (" + (psy.tier || "") + ")";

    var sleepNum = Number(m.sleep_hours || 0);
    refs.cycleSummary.textContent = "24h Cycle (" + sleepNum + "h Sleep · " + Math.max(0, 24 - sleepNum) + "h Active)";
    refs.cycleTotals.textContent = Number(m.commits_24h || 0) + "c · " + formatSteps(m.steps_24h) + " st";

    renderHealthStrip(refs.healthStrip, health, m);
    renderRegentWatches(inst, st.regent_watches);
    renderTriageFeed(inst);
    renderPulseChart(refs.pulseChart, m.hourly_24h);
    if (typeof inst.onState === "function") { try { inst.onState(st); } catch (_) {} }
  }

  function renderRegentWatches(inst, watches) {
    var box = inst && inst.refs && inst.refs.regentStrip;
    if (!box) return;
    var list = Array.isArray(watches) ? watches : [];
    if (!list.length) {
      if (box.classList) box.classList.add("hidden");
      clearNode(box);
      return;
    }
    if (box.classList) box.classList.remove("hidden");
    var head = appendAll(makeEl("div", "wt-regent-head"), [
      makeEl("span", "wt-fleet-col-title", "Regent Watches"),
      makeEl("span", "wt-scan-badge", list.length + " active/recent")
    ]);
    var grid = makeEl("div", "wt-regent-list");
    var callFn = (typeof inst.onRegentAction === "function")
      ? inst.onRegentAction
      : ((typeof window !== "undefined" && typeof window.callTool === "function")
        ? function (p) { return window.callTool("app_regent_control", p); }
        : null);
    for (var i = 0; i < list.length && i < 8; i++) {
      var w = list[i] || {};
      var cid = String(w.target_cid || "");
      var shortCid = cid.length > 10 ? (cid.slice(0, 8) + "…") : (cid || "unknown");
      var modeLabel = String(w.mode || "") === "hot_btw" ? "Hot /btw" : "Cold Sovereign";
      var cadence = String(w.cadence_state || "CRUISE").toUpperCase();
      var autoRaw = String(w.autonomy || "advisory").toLowerCase();
      var autoLabel = autoRaw === "armed" ? "ARMED" : (autoRaw === "disarmed" ? "DISARMED" : (autoRaw === "auto" || autoRaw === "auto_goal" ? "AUTO /goal" : "ADVISED"));
      var ratio = (Number(w.steers_sent || 0)) + "/" + (Number(w.ticks_total || 0)) + " steers/ticks";
      var meta = appendAll(makeEl("div", "wt-regent-meta"), [
        makeEl("span", "wt-regent-cid", shortCid),
        makeEl("span", "wt-badge", modeLabel),
        makeEl("span", "wt-badge", cadence),
        makeEl("span", "wt-badge", autoLabel),
        makeEl("span", "wt-regent-ratio", ratio)
      ]);
      var btns = makeEl("div", "wt-regent-actions");
      var actions = ["arm", "disarm", "pause", "retire"];
      for (var ai = 0; ai < actions.length; ai++) {
        (function (act, targetCid) {
          var b = makeEl("button", "wt-btn wt-regent-btn", act.charAt(0).toUpperCase() + act.slice(1));
          b.type = "button";
          b.setAttribute("data-regent-action", act);
          b.addEventListener("click", function () {
            if (callFn) callFn({ target_cid: targetCid, action: act });
            else copyTextWithFallback("agyis regent " + act + " " + targetCid);
          });
          btns.appendChild(b);
        })(actions[ai], cid);
      }
      grid.appendChild(appendAll(makeEl("div", "wt-regent-card"), [meta, btns]));
    }
    replaceKids(box, [head, grid]);
  }

  function makeMetricCard(cardCls, lblCls, valCls, lblText, valText) {
    var card = makeEl("div", cardCls), lbl = makeEl("div", lblCls, lblText), val = makeEl("div", valCls, valText);
    appendAll(card, [lbl, val]);
    return { card: card, label: lbl, val: val };
  }

  function buildDom(container, inst) {
    clearNode(container);
    var tipId = "wt-psy-tip-" + (++instanceSeq), rootEl = makeEl("div", "wt-fleet-root");
    var topbar = makeEl("div", "wt-fleet-topbar"), tierBar = makeEl("div", "wt-tier-bar");
    tierBar.setAttribute("role", "tablist");
    tierBar.setAttribute("aria-label", "Watchtower Priority Tiers");

    var countSpans = {}, tierButtons = [];
    for (var i = 0; i < TIERS.length; i++) {
      var t = TIERS[i], btn = makeEl("button", "wt-tier-btn" + (t.key === inst.activeTier ? " active" : ""));
      btn.type = "button";
      btn.setAttribute("role", "tab");
      btn.setAttribute("data-tier", t.key);
      btn.setAttribute("aria-selected", t.key === inst.activeTier ? "true" : "false");
      var cnt = makeEl("span", "wt-tier-cnt", "0");
      countSpans[t.key] = cnt;
      appendAll(btn, [document.createTextNode(t.label + " ("), cnt, document.createTextNode(")")]);
      tierBar.appendChild(btn);
      tierButtons.push(btn);
    }

    var liveDot = makeEl("span", "wt-live-dot is-offline"), liveMode = makeEl("span", "wt-live-mode", "CONNECTING");
    var refreshBtn = makeEl("button", "wt-btn wt-fleet-refresh-btn", "Refresh");
    refreshBtn.type = "button";
    appendAll(topbar, [tierBar, appendAll(makeEl("div", "wt-fleet-status-group"), [appendAll(makeEl("span", "wt-live-status"), [liveDot, liveMode]), refreshBtn])]);

    var macroTag = makeEl("span", "wt-macro-tag", "MACRO #0"), macroVerdict = makeEl("span", "wt-macro-verdict", "Connecting to Watchtower v2...");
    var macroFocus = makeEl("span", "wt-focus-pill hidden", ""), macroEngine = makeEl("span", "wt-engine-pill tone-muted", "Local $0"), macroTs = makeEl("span", "wt-macro-ts", "--:--");
    var macroBanner = appendAll(makeEl("div", "wt-macro-banner"), [
      appendAll(makeEl("div", "wt-macro-left"), [macroTag, macroVerdict, macroFocus]),
      appendAll(makeEl("div", "wt-macro-right"), [macroEngine, macroTs])
    ]);

    var gemmaRuntimeBadge = makeEl("span", "wt-gemma-runtime-badge tone-muted", "Deterministic $0");
    var gemmaBriefBody = makeEl("div", "wt-gemma-brief-body");
    var gemmaBrief = appendAll(makeEl("details", "wt-gemma-brief hidden"), [
      appendAll(makeEl("summary", "wt-gemma-brief-summary"), [makeEl("span", "wt-gemma-brief-title", "Local Gemma Intelligence · $0 Cloud Cost"), gemmaRuntimeBadge]),
      gemmaBriefBody
    ]);
    var regentStrip = makeEl("div", "wt-regent-strip hidden");

    var healMode = makeEl("span", "wt-heal-mode tone-muted", "Heal: --"), scanBadge = makeEl("span", "wt-scan-badge", "watchtower.v2");
    var feedHead = appendAll(makeEl("div", "wt-fleet-col-head"), [
      makeEl("span", "wt-fleet-col-title", "Pulse & DAG Triage Feed"),
      appendAll(makeEl("span", "wt-fleet-col-meta"), [healMode, makeEl("span", "wt-meta-sep", " · "), scanBadge])
    ]);
    var kindBar = makeEl("div", "wt-kind-bar"), kindButtons = [];
    for (var ki = 0; ki < KINDS.length; ki++) {
      var kd = KINDS[ki], kBtn = makeEl("button", "wt-kind-btn" + (kd.key === inst.activeKind ? " active" : ""), kd.label);
      kBtn.type = "button";
      kBtn.setAttribute("data-kind", kd.key);
      kBtn.setAttribute("aria-pressed", kd.key === inst.activeKind ? "true" : "false");
      kindBar.appendChild(kBtn);
      kindButtons.push(kBtn);
    }
    var feedList = appendAll(makeEl("div", "wt-triage-list"), [makeEl("div", "wt-fleet-empty", "Loading live Pulse & DAG state...")]);
    var feedCol = appendAll(makeEl("div", "wt-fleet-col wt-fleet-col-feed"), [feedHead, kindBar, feedList]);

    var streamTs = makeEl("span", "wt-stream-ts", "--:--:--");
    var pulseHead = appendAll(makeEl("div", "wt-fleet-col-head"), [makeEl("span", "wt-fleet-col-title", "Live 0-Token Pulse"), streamTs]);
    var gitC = makeMetricCard("wt-sensor-card", "wt-sensor-label", "wt-sensor-val", "Latest Git", "--");
    var ocC = makeMetricCard("wt-sensor-card", "wt-sensor-label", "wt-sensor-val", "OpenCode DB", "--");
    var loadC = makeMetricCard("wt-sensor-card", "wt-sensor-label", "wt-sensor-val", "CPU Load (1m)", "--");
    var pulseGrid = appendAll(makeEl("div", "wt-pulse-grid"), [gitC.card, ocC.card, loadC.card]);

    var tokC = makeMetricCard("wt-kpi-card", "wt-kpi-card-label", "wt-kpi-card-val", "24h Tok (--%)", "--");
    var vibeC = makeMetricCard("wt-kpi-card", "wt-kpi-card-label", "wt-kpi-card-val tone-pass", "Vibe · --h Zzz", "--/100");
    var psyCard = makeEl("div", "wt-kpi-card wt-psychosis-card");
    psyCard.setAttribute("tabindex", "0");
    psyCard.setAttribute("role", "button");
    psyCard.setAttribute("aria-expanded", "false");
    psyCard.setAttribute("aria-describedby", tipId);
    var psyIcon = makeEl("span", "wt-psychosis-info", "ⓘ");
    psyIcon.setAttribute("aria-hidden", "true");
    var psyHead = appendAll(makeEl("div", "wt-kpi-card-label wt-psychosis-head"), [makeEl("span", "", "AI Psychosis"), psyIcon]);
    var psyVal = makeEl("div", "wt-kpi-card-val tone-warn", "--/100");
    var psyTipTitle = makeEl("div", "wt-psychosis-tip-title tone-warn", "AI Psychosis Index");
    var psyTipBody = makeEl("div", "wt-psychosis-tip-body", "Waiting for telemetry...");
    var psyTip = appendAll(makeEl("div", "wt-psychosis-tip"), [psyTipTitle, psyTipBody]);
    psyTip.id = tipId;
    psyTip.setAttribute("role", "tooltip");
    appendAll(psyCard, [psyHead, psyVal, psyTip]);
    var kpiStrip = appendAll(makeEl("div", "wt-kpi-strip"), [tokC.card, vibeC.card, psyCard]);

    var cycleSummary = makeEl("span", "wt-cycle-summary", "24h Cycle (Compute + Sleep)"), cycleTotals = makeEl("span", "wt-cycle-totals", "--c · -- st");
    var pulseChart = makeEl("div", "wt-pulse-chart"), healthStrip = makeEl("div", "wt-health-strip");
    var cycleBlock = appendAll(makeEl("div", "wt-cycle-block"), [appendAll(makeEl("div", "wt-cycle-head"), [cycleSummary, cycleTotals]), pulseChart]);
    var pulseCol = appendAll(makeEl("div", "wt-fleet-col wt-fleet-col-pulse"), [pulseHead, pulseGrid, healthStrip, kpiStrip, cycleBlock]);

    appendAll(rootEl, [topbar, macroBanner, gemmaBrief, regentStrip, appendAll(makeEl("div", "wt-fleet-grid"), [feedCol, pulseCol])]);
    container.appendChild(rootEl);

    inst.refs = {
      rootEl: rootEl, tierBar: tierBar, tierButtons: tierButtons, counts: countSpans,
      kindBar: kindBar, kindButtons: kindButtons, healthStrip: healthStrip, regentStrip: regentStrip,
      liveDot: liveDot, liveMode: liveMode, refreshBtn: refreshBtn,
      macroTag: macroTag, macroVerdict: macroVerdict, macroFocus: macroFocus, macroEngine: macroEngine, macroTs: macroTs,
      gemmaBrief: gemmaBrief, gemmaRuntimeBadge: gemmaRuntimeBadge, gemmaBriefBody: gemmaBriefBody,
      healMode: healMode, scanBadge: scanBadge, feedList: feedList, streamTs: streamTs,
      liveGit: gitC.val, liveOc: ocC.val, liveLoad: loadC.val,
      tokLabel: tokC.label, tokVal: tokC.val, vibeLabel: vibeC.label, vibeVal: vibeC.val,
      psyCard: psyCard, psyVal: psyVal, psyTip: psyTip, psyTipTitle: psyTipTitle, psyTipBody: psyTipBody,
      cycleSummary: cycleSummary, cycleTotals: cycleTotals, pulseChart: pulseChart
    };
  }

  function fetchWatchtowerState(inst, forceRefresh) {
    if (!inst || inst.unmounted || typeof fetch !== "function") return Promise.resolve(null);
    var url = inst.baseUrl + "/api/v2/watchtower/state" + (forceRefresh ? "?refresh=1" : "");
    return fetch(url, { cache: "no-store", headers: { Accept: "application/json" } })
      .then(function (resp) { if (!resp.ok) throw new Error("HTTP " + resp.status); return resp.json(); })
      .then(function (data) {
        if (inst.unmounted) return null;
        if (data && typeof data === "object") { applyStateToInstance(inst, data); if (!inst.sseOpen) setStatus(inst, "poll", "POLL"); }
        return data;
      })
      .catch(function () { if (!inst.unmounted && !inst.sseOpen) setStatus(inst, "offline", "OFFLINE"); return null; });
  }

  function startPollFallback(inst) {
    if (!inst || inst.unmounted || inst.pollTimer) return;
    fetchWatchtowerState(inst, false);
    inst.pollTimer = setInterval(function () { if (!inst.unmounted) fetchWatchtowerState(inst, false); }, inst.pollIntervalMs);
  }

  function stopPollFallback(inst) {
    if (inst && inst.pollTimer) { clearInterval(inst.pollTimer); inst.pollTimer = null; }
  }

  function connectStream(inst) {
    if (!inst || inst.unmounted) return;
    if (inst.eventSource) { try { inst.eventSource.close(); } catch (_) {} inst.eventSource = null; }
    if (typeof EventSource !== "function") { setStatus(inst, "poll", "POLL"); startPollFallback(inst); return; }
    try {
      var es = new EventSource(inst.baseUrl + "/api/v2/watchtower/stream");
      inst.eventSource = es;
      es.onopen = function () { if (!inst.unmounted) { inst.sseOpen = true; stopPollFallback(inst); setStatus(inst, "live", "LIVE SSE · 0 TOK"); } };
      var handlePayload = function (ev) {
        if (inst.unmounted || !ev || !ev.data) return;
        try {
          var payload = JSON.parse(ev.data);
          if (payload && typeof payload === "object") {
            if (payload.items || payload.counts) applyStateToInstance(inst, payload);
            else if (payload.live && inst.state) { inst.state.live = payload.live; updateLiveSensors(inst, payload.live); }
            else if (payload.ts || payload.git_age_s !== undefined || payload.load1 !== undefined) {
              if (inst.state) inst.state.live = payload;
              updateLiveSensors(inst, payload);
            }
          }
        } catch (_) {}
      };
      es.onmessage = handlePayload;
      if (typeof es.addEventListener === "function") { es.addEventListener("state", handlePayload); es.addEventListener("pulse", handlePayload); }
      es.onerror = function () { if (!inst.unmounted) { inst.sseOpen = false; setStatus(inst, "poll", "POLL"); startPollFallback(inst); } };
    } catch (_) {
      inst.sseOpen = false;
      setStatus(inst, "poll", "POLL");
      startPollFallback(inst);
    }
  }

  function listen(inst, target, ev, fn) {
    if (!target || typeof target.addEventListener !== "function") return;
    target.addEventListener(ev, fn);
    inst.cleanups.push(function () { if (typeof target.removeEventListener === "function") target.removeEventListener(ev, fn); });
  }

  function bindFilterBar(inst, barEl, buttons, btnSel, dataAttr, ariaAttr, propName) {
    listen(inst, barEl, "click", function (ev) {
      var target = ev && ev.target;
      var btn = (target && typeof target.closest === "function")
        ? target.closest(btnSel)
        : ((target && typeof target.getAttribute === "function" && target.getAttribute(dataAttr)) ? target : null);
      var val = btn && btn.getAttribute(dataAttr);
      if (!val) return;
      inst[propName] = val;
      for (var i = 0; i < buttons.length; i++) {
        var b = buttons[i], isAct = b.getAttribute(dataAttr) === val;
        if (b.classList) b.classList.toggle("active", isAct);
        if (typeof b.setAttribute === "function") b.setAttribute(ariaAttr, isAct ? "true" : "false");
      }
      renderTriageFeed(inst);
    });
  }

  function bindEvents(inst) {
    var refs = inst.refs;
    bindFilterBar(inst, refs.tierBar, refs.tierButtons, ".wt-tier-btn", "data-tier", "aria-selected", "activeTier");
    bindFilterBar(inst, refs.kindBar, refs.kindButtons, ".wt-kind-btn", "data-kind", "aria-pressed", "activeKind");
    listen(inst, refs.refreshBtn, "click", function () { fetchWatchtowerState(inst, true); });
    listen(inst, refs.psyCard, "click", function (ev) { if (ev && typeof ev.stopPropagation === "function") ev.stopPropagation(); setPsychosisPinned(inst, !inst.psyPinned); });
    listen(inst, refs.psyCard, "keydown", function (ev) {
      if (!ev) return;
      if (ev.key === "Enter" || ev.key === " ") { if (typeof ev.preventDefault === "function") ev.preventDefault(); setPsychosisPinned(inst, !inst.psyPinned); }
      else if (ev.key === "Escape") setPsychosisPinned(inst, false);
    });
    if (typeof document !== "undefined") {
      listen(inst, document, "click", function (ev) {
        var tgt = ev && ev.target;
        if (!inst.psyPinned || (refs.psyCard && typeof refs.psyCard.contains === "function" && tgt && refs.psyCard.contains(tgt))) return;
        setPsychosisPinned(inst, false);
      });
      listen(inst, document, "keydown", function (ev) { if (inst.psyPinned && ev && ev.key === "Escape") setPsychosisPinned(inst, false); });
    }
  }

  function unmount(container) {
    if (!container) return;
    var inst = container.__agyisHudFleet;
    if (inst) {
      inst.unmounted = true;
      inst.sseOpen = false;
      if (inst.eventSource) { try { inst.eventSource.close(); } catch (_) {} inst.eventSource = null; }
      stopPollFallback(inst);
      for (var i = 0; i < inst.cleanups.length; i++) { try { inst.cleanups[i](); } catch (_) {} }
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
      container: container, baseUrl: typeof opts.baseUrl === "string" ? opts.baseUrl.replace(/\/+$/, "") : "",
      pollIntervalMs: Number(opts.pollIntervalMs) > 0 ? Number(opts.pollIntervalMs) : DEFAULT_POLL_MS,
      onState: typeof opts.onState === "function" ? opts.onState : null,
      onRegentAction: typeof opts.onRegentAction === "function" ? opts.onRegentAction : null,
      activeTier: "priority", activeKind: "all", state: null, psyPinned: false, sseOpen: false,
      eventSource: null, pollTimer: null, unmounted: false, cleanups: [], refs: null
    };
    container.__agyisHudFleet = inst;
    buildDom(container, inst);
    bindEvents(inst);
    if (opts.initialState && typeof opts.initialState === "object") applyStateToInstance(inst, opts.initialState);
    if (opts.connect !== false) { fetchWatchtowerState(inst, false); connectStream(inst); }
    else setStatus(inst, "poll", "SNAPSHOT");
    return inst;
  }

  function renderState(container, state) {
    if (!container) return;
    var inst = container.__agyisHudFleet || mount(container, { connect: false });
    applyStateToInstance(inst, state);
  }

  var api = { mount: mount, unmount: unmount, renderState: renderState, renderPulseChart: renderPulseChart, formatAge: formatAge, formatTokensM: formatTokensM };
  if (typeof window !== "undefined") window.AgyisHudFleet = api;
  if (root && typeof root === "object") root.AgyisHudFleet = api;
})(typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : this));
