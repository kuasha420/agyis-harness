// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Arafat Zahan (@kuasha420)
// Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
// Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

const REGENT_CACHE_LIMIT = 4;
const REGENT_CACHE = new Map();
const SPILL_THRESHOLD_FALLBACK = 10240;

const state = {
  data: null,
  prunerTool: "procedure_pseudo_code",
  prunerMode: "lossless",
  membraneMode: "all",
  proofStep: 1,
  cockpitTab: "re",
  deadlockCapped: true,
};

function getSiteHelper(name) {
  return window.AgyisSite && typeof window.AgyisSite[name] === "function"
    ? window.AgyisSite[name]
    : null;
}

function escapeHtml(raw) {
  const shared = getSiteHelper("escapeHtml");
  if (shared) return shared(raw);
  return String(raw ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[ch]));
}

function formatInt(value) {
  const shared = getSiteHelper("formatInt");
  if (shared) return shared(value);
  return new Intl.NumberFormat("en-US").format(Math.round(Number(value) || 0));
}

function formatLatency(ms) {
  const n = Number(ms) || 0;
  if (n >= 1000) return `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)} s`;
  if (n <= 4) return "<5 ms";
  return `${Math.round(n)} ms`;
}

async function fetchRegentBundle() {
  const sharedFetch = getSiteHelper("fetchBundle");
  if (sharedFetch) return sharedFetch("regent.json");
  if (REGENT_CACHE.has("regent.json")) return REGENT_CACHE.get("regent.json");
  const rawRoot = document.body?.dataset?.dataRoot || "../data/";
  const dataRoot = rawRoot.endsWith("/") ? rawRoot : `${rawRoot}/`;
  const url = new URL(`${dataRoot}regent.json`, document.baseURI);
  const resp = await fetch(url);
  if (!resp.ok) throw new Error(`HTTP ${resp.status} loading regent.json`);
  const payload = await resp.json();
  if (REGENT_CACHE.size >= REGENT_CACHE_LIMIT) {
    const oldestKey = REGENT_CACHE.keys().next().value;
    if (oldestKey !== undefined) REGENT_CACHE.delete(oldestKey);
  }
  REGENT_CACHE.set("regent.json", payload);
  return payload;
}

function renderKpis(data) {
  const mcp = data.mcp_pruning || {};
  const tier1 = (data.re_tiers?.tiers || [])[0];
  const reductionEl = document.getElementById("kpi-reduction");
  const spillsEl = document.getElementById("kpi-spills");
  const assertionsEl = document.getElementById("kpi-assertions");
  const tier1El = document.getElementById("kpi-tier1");
  if (reductionEl) reductionEl.textContent = `${Number(mcp.overall_reduction_pct || 0).toFixed(1)}%`;
  if (spillsEl) spillsEl.textContent = `${formatInt(mcp.spills_eliminated)} / ${formatInt(mcp.spills_before)}`;
  if (assertionsEl) {
    assertionsEl.textContent = `${formatInt(mcp.semantic_assertions_passed)} / ${formatInt(mcp.semantic_assertions_total)}`;
  }
  if (tier1El && tier1) tier1El.textContent = formatLatency(tier1.p50_ms);
}

function renderPrunerToolTable(tools) {
  const tbody = document.getElementById("pruner-tool-tbody");
  if (!tbody) return;
  tbody.innerHTML = (tools || []).map((row) => {
    const isSelected = row.tool === state.prunerTool;
    const rowCls = isSelected ? ' class="is-active"' : "";
    return `<tr${rowCls}>`
      + `<td><code>${escapeHtml(row.tool)}</code></td>`
      + `<td class="tabular-num">${formatInt(row.calls)}</td>`
      + `<td class="tabular-num">-${Number(row.reduction_pct || 0).toFixed(1)}%</td>`
      + `<td class="tabular-num">${Number(row.inline_pct || 0).toFixed(1)}%</td>`
      + `<td class="tabular-num">${formatInt(row.spills_eliminated)}</td>`
      + `</tr>`;
  }).join("");
}

function renderPrunerLab() {
  if (!state.data) return;
  const mcp = state.data.mcp_pruning || {};
  const threshold = Number(mcp.spill_threshold_bytes || SPILL_THRESHOLD_FALLBACK);
  const samples = mcp.samples || {};
  const sample = samples[state.prunerTool] || samples.procedure_pseudo_code;
  if (!sample) return;

  const rawBytes = Number(sample.raw_bytes || 1);
  const activeBytes = state.prunerMode === "raw"
    ? rawBytes
    : state.prunerMode === "compact"
      ? Number(sample.compact_bytes || 0)
      : Number(sample.lossless_bytes || 0);
  const reductionPct = rawBytes > 0 ? ((rawBytes - activeBytes) / rawBytes) * 100 : 0;
  const scaleMax = Math.max(rawBytes, threshold * 1.35);
  const fillPct = Math.max(4, Math.min(100, (activeBytes / scaleMax) * 100));
  const thresholdPct = Math.max(8, Math.min(92, (threshold / scaleMax) * 100));
  const isSpill = activeBytes > threshold;

  const readoutEl = document.getElementById("pruner-size-readout");
  const badgeEl = document.getElementById("pruner-spill-badge");
  const fillEl = document.getElementById("pruner-meter-fill");
  const markerEl = document.getElementById("pruner-meter-threshold");
  const codeEl = document.getElementById("pruner-code-output");
  const caveatEl = document.getElementById("pruner-caveat-chip");
  const shieldEl = document.getElementById("pruner-shield-chip");

  if (readoutEl) {
    readoutEl.textContent = state.prunerMode === "raw"
      ? `${formatInt(activeBytes)} B (baseline)`
      : `${formatInt(activeBytes)} B (-${reductionPct.toFixed(1)}%)`;
  }
  if (badgeEl) {
    badgeEl.classList.toggle("is-spill", isSpill);
    badgeEl.classList.toggle("is-inline", !isSpill);
    badgeEl.textContent = isSpill ? "SPILL -> read_file loop" : "INLINE (<10 KiB)";
  }
  if (fillEl) {
    fillEl.style.width = `${fillPct.toFixed(1)}%`;
    fillEl.classList.toggle("is-spill", isSpill);
  }
  if (markerEl) markerEl.style.left = `${thresholdPct.toFixed(1)}%`;
  if (codeEl) {
    codeEl.textContent = state.prunerMode === "raw"
      ? String(sample.raw_excerpt || "")
      : state.prunerMode === "compact"
        ? String(sample.compact_excerpt || "")
        : String(sample.lossless_excerpt || "");
  }
  if (caveatEl) caveatEl.textContent = `Caveat preserved: ${String(sample.caveat || "Verified")}`;
  if (shieldEl) shieldEl.textContent = `Shield: ${String(sample.shield_note || "Advisory only")}`;

  document.querySelectorAll("[data-pruner-mode]").forEach((btn) => {
    const active = btn.getAttribute("data-pruner-mode") === state.prunerMode;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-pressed", String(active));
  });

  renderPrunerToolTable(mcp.tools || []);
}

function renderTiersLab() {
  if (!state.data) return;
  const re = state.data.re_tiers || {};
  const listEl = document.getElementById("tiers-latency-list");
  const errEl = document.getElementById("tiers-error-summary");
  const coldMs = Math.max(1000, Number(re.cold_baseline_ms || 180000));
  const logMax = Math.log10(coldMs);

  if (listEl) {
    const tierRows = (re.tiers || []).map((t) => {
      const pct = Math.max(6, Math.min(100, (Math.log10(Math.max(1, Number(t.p50_ms || 1))) / logMax) * 100));
      const mcpTag = t.mcp_required ? "MCP" : "Local";
      return `<div class="regent-tier-row">`
        + `<div><strong>${escapeHtml(t.name)}</strong><br><span class="mono-status">${escapeHtml(t.token_footprint)} &middot; ${mcpTag}</span></div>`
        + `<div class="regent-tier-bar-track"><div class="regent-tier-bar" style="width:${pct.toFixed(1)}%"></div></div>`
        + `<span class="tabular-num">${escapeHtml(formatLatency(t.p50_ms))}</span>`
        + `</div>`;
    });
    tierRows.push(
      `<div class="regent-tier-row">`
      + `<div><strong>Cold Headless Baseline</strong><br><span class="mono-status">Full Ghidra import &amp; analysis stall</span></div>`
      + `<div class="regent-tier-bar-track"><div class="regent-tier-bar regent-tier-bar--baseline" style="width:100%"></div></div>`
      + `<span class="tabular-num">${escapeHtml(formatLatency(coldMs))}</span>`
      + `</div>`,
    );
    listEl.innerHTML = tierRows.join("");
  }
  if (errEl) {
    errEl.textContent = `Error reductions: ${Number(re.cli_error_reduction_pct || 0).toFixed(1)}% CLI, ${Number(re.mcp_error_reduction_pct || 0).toFixed(1)}% MCP. Scale: logarithmic (1 ms to 180 s).`;
  }

  const gridEl = document.getElementById("membrane-vector-grid");
  const statusEl = document.getElementById("membrane-status-line");
  const checks = re.cleanroom_checks || [];
  const filtered = state.membraneMode === "spec"
    ? checks.filter((c) => c.vector.startsWith("V1") || c.vector.startsWith("V4"))
    : state.membraneMode === "ledger"
      ? checks.filter((c) => c.vector.startsWith("V2") || c.vector.startsWith("V3") || c.vector.startsWith("V4"))
      : checks;

  if (gridEl) {
    gridEl.innerHTML = filtered.map((c) => (
      `<article class="regent-vector-card">`
      + `<div class="regent-controls"><strong>${escapeHtml(c.vector)}</strong>`
      + `<span class="regent-status-pill is-pass">${escapeHtml(c.status)}</span></div>`
      + `<p>${escapeHtml(c.check)}</p>`
      + `</article>`
    )).join("");
  }
  if (statusEl) {
    statusEl.textContent = state.membraneMode === "spec"
      ? "agyis verify --spec: verified V1 static isolation and V4 18-key ledger sync."
      : state.membraneMode === "ledger"
        ? "agyis verify --sync: confirmed SHA-256 fixtures, PCAP parity, and obligation schema."
        : "Quarantine intact: .dirtyroom/ remains isolated outside git and harness/ imports.";
  }

  document.querySelectorAll("[data-membrane-mode]").forEach((btn) => {
    const active = btn.getAttribute("data-membrane-mode") === state.membraneMode;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
}

function renderProofGraph() {
  if (!state.data) return;
  const ov = state.data.overlay_and_hydration || {};
  const chain = ov.proof_chain || [];
  const nodesEl = document.getElementById("proof-chain-nodes");
  const detailEl = document.getElementById("proof-chain-detail");
  const taxEl = document.getElementById("proof-reanalysis-stat");
  const repEl = document.getElementById("proof-repeats-stat");

  if (taxEl) taxEl.textContent = `Re-analysis tax: ${Number(ov.reanalysis_tax_before_pct || 0).toFixed(1)}% -> ~0%`;
  if (repEl) repEl.textContent = `Post-compact repeats: ${Number(ov.post_compaction_repeats_before_pct || 0).toFixed(1)}% eliminated`;

  if (nodesEl) {
    nodesEl.innerHTML = chain.map((item) => {
      const active = Number(item.step) === state.proofStep;
      return `<button type="button" class="regent-proof-node${active ? " is-active" : ""}" role="tab" aria-selected="${active}" data-proof-step="${Number(item.step)}">`
        + `<span class="regent-eyebrow">Stage 0${Number(item.step)}</span>`
        + `<strong>${escapeHtml(item.stage)}</strong>`
        + `<span class="mono-status">${escapeHtml(item.artifact)}</span>`
        + `</button>`;
    }).join("");

    nodesEl.querySelectorAll("[data-proof-step]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.proofStep = Number(btn.getAttribute("data-proof-step")) || 1;
        renderProofGraph();
      });
    });
  }

  const current = chain.find((item) => Number(item.step) === state.proofStep) || chain[0];
  if (detailEl && current) {
    const contractJson = JSON.stringify(current.contract || { artifact: current.artifact }, null, 2);
    detailEl.innerHTML = `<div><h3>${escapeHtml(current.stage)}: <code>${escapeHtml(current.artifact)}</code></h3>`
      + `<p>${escapeHtml(current.detail)}</p></div>`
      + `<pre class="regent-code-panel"><code>${escapeHtml(contractJson)}</code></pre>`;
  }
}

function buildCockpitPaneMarkup(gov) {
  const maxRetries = state.deadlockCapped ? Number(gov.post_invocation_max_retries || 2) : 0;
  const endpoint = String(gov.watchtower_endpoint || "localhost:40624/watchtower").replace(/^https?:\/\//, "");
  const panes = {
    re: {
      title: "RE Overlay (dirtyroom.db v2)",
      body: "0x140042a10  AuthSession::VerifyFrame  [annotated]\nStruct: FrameHeader (4 fields, 12 B packed)\nOpen unknowns: 0 blocking  |  Actions: Attach to Context / Investigate Unknown",
    },
    mcp: {
      title: "MCP Pruning Observatory",
      body: "2,437 calls audited  |  22.5 MB raw -> 8.95 MB pruned (-60.2%)\nInline reduction: -80.1%  |  104 of 278 spills eliminated\nSurface: ui://agyis/hud.html & " + endpoint,
    },
    fleet: {
      title: "Fleet & Barrier DAG",
      body: "Manifest: .agents/teamwork/manifest.json\nLanes: w7-crimson-css-svg | w7-regent-data-page | w7-routes-ci-tests\nBarrier: Stage 7A disjoint merge -> Stage 7B release cut -> Gate 2 audit",
    },
    obligations: {
      title: "REA 6.9.0 Obligation Ledger",
      body: "Schema keys: 18/18 validated  |  Vectors: V1 PASS, V2 PASS, V3 PASS, V4 PASS\nBoundary: zero binary names, zero .dirtyroom imports in harness/",
    },
    policy: {
      title: ".agyis/policy.toml Snapshot",
      body: `[mcp_pruner]\nmode = "lossless"\nspill_threshold_bytes = 10240\n\n[post_invocation]\nenabled = ${state.deadlockCapped}\nmax_retries = ${maxRetries}\n\n[local_llm]\nscorer = "gemma-4-26b"`,
    },
  };
  const pane = panes[state.cockpitTab] || panes.re;
  return `<h3>${escapeHtml(pane.title)}</h3><pre class="regent-code-panel"><code>${escapeHtml(pane.body)}</code></pre>`;
}

function renderCockpitLab() {
  if (!state.data) return;
  const gov = state.data.cockpit_and_governance || {};
  const paneEl = document.getElementById("cockpit-pane-content");
  const toggleBtn = document.getElementById("policy-deadlock-toggle");
  const guardEl = document.getElementById("policy-guardrail-status");
  const llmEl = document.getElementById("local-llm-list");
  const routeTbody = document.getElementById("routing-table-tbody");

  if (paneEl) paneEl.innerHTML = buildCockpitPaneMarkup(gov);
  if (toggleBtn) {
    toggleBtn.classList.toggle("is-active", state.deadlockCapped);
    toggleBtn.setAttribute("aria-pressed", String(state.deadlockCapped));
    toggleBtn.textContent = state.deadlockCapped
      ? `PostInvocation Cap: ${Number(gov.post_invocation_max_retries || 2)} Retries`
      : "PostInvocation Cap: Unbounded (Risk)";
  }
  if (guardEl) {
    guardEl.textContent = state.deadlockCapped
      ? `Active anti-deadlock rule: PostInvocation retries capped at ${Number(gov.post_invocation_max_retries || 2)} attempts before failing open to the operator.`
      : "Warning: disabling the 2-attempt cap risks retry deadlocks on flaky hook checks. Restore cap before shipping.";
  }

  document.querySelectorAll("[data-cockpit-tab]").forEach((btn) => {
    const active = btn.getAttribute("data-cockpit-tab") === state.cockpitTab;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-selected", String(active));
  });

  if (llmEl) {
    llmEl.innerHTML = (gov.local_llm_roles || []).map((item) => (
      `<li><span class="hairline-title">${escapeHtml(item.role)}</span>`
      + `<span class="hairline-desc"><code>${escapeHtml(item.command)}</code> &middot; ${escapeHtml(item.cost)}</span></li>`
    )).join("");
  }

  if (routeTbody) {
    routeTbody.innerHTML = (gov.model_routing || []).map((row) => {
      const tier = String(row.tier || "");
      const cls = tier === "Avoid"
        ? "is-avoid"
        : tier.includes("Architect")
          ? "is-warn"
          : "";
      return `<tr class="${cls}">`
        + `<td><strong>${escapeHtml(row.model)}</strong></td>`
        + `<td>${escapeHtml(tier)}</td>`
        + `<td class="tabular-num">${escapeHtml(row.relative_cost)}</td>`
        + `<td>${escapeHtml(row.note)}</td>`
        + `</tr>`;
    }).join("");
  }
}

function bindControls() {
  const selectEl = document.getElementById("pruner-tool-select");
  if (selectEl) {
    selectEl.addEventListener("change", () => {
      state.prunerTool = selectEl.value;
      renderPrunerLab();
    });
  }

  document.querySelectorAll("[data-pruner-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.prunerMode = btn.getAttribute("data-pruner-mode") || "lossless";
      renderPrunerLab();
    });
  });

  document.querySelectorAll("[data-membrane-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.membraneMode = btn.getAttribute("data-membrane-mode") || "all";
      renderTiersLab();
    });
  });

  document.querySelectorAll("[data-cockpit-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.cockpitTab = btn.getAttribute("data-cockpit-tab") || "re";
      renderCockpitLab();
    });
  });

  const toggleBtn = document.getElementById("policy-deadlock-toggle");
  if (toggleBtn) {
    toggleBtn.addEventListener("click", () => {
      state.deadlockCapped = !state.deadlockCapped;
      renderCockpitLab();
    });
  }
}

async function initRegentPage() {
  bindControls();
  try {
    state.data = await fetchRegentBundle();
    renderKpis(state.data);
    renderPrunerLab();
    renderTiersLab();
    renderProofGraph();
    renderCockpitLab();
  } catch (err) {
    const codeEl = document.getElementById("pruner-code-output");
    if (codeEl) codeEl.textContent = `Unable to load regent.json: ${err ? err.message : "unknown error"}`;
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initRegentPage);
} else {
  initRegentPage();
}
