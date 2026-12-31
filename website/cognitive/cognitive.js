// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Arafat Zahan (@kuasha420)
// Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
// Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

const LOCAL_CACHE = new Map();

function siteHelper(name) {
  return window.AgyisSite && typeof window.AgyisSite[name] === "function"
    ? window.AgyisSite[name]
    : null;
}

async function fetchBundle(filename) {
  const shared = siteHelper("fetchBundle");
  if (shared) return shared(filename);
  if (LOCAL_CACHE.has(filename)) return LOCAL_CACHE.get(filename);
  const rawRoot = document.body?.dataset?.dataRoot || "../data";
  const dataRoot = rawRoot.endsWith("/") ? rawRoot : `${rawRoot}/`;
  const url = new URL(filename, new URL(dataRoot, document.baseURI));
  const resp = await fetch(url, { headers: { Accept: "application/json" } });
  if (!resp.ok) throw new Error(`HTTP ${resp.status} loading ${filename}`);
  const payload = await resp.json();
  LOCAL_CACHE.set(filename, payload);
  return payload;
}

function escapeHtml(raw) {
  const shared = siteHelper("escapeHtml");
  if (shared) return shared(raw);
  return String(raw ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[ch]));
}

function copyButtonHtml(text, label = "Copy", idAttr = "") {
  const idPart = idAttr ? ` id="${escapeHtml(idAttr)}"` : "";
  return `<button type="button"${idPart} class="copy-btn copy-btn-morph" data-copy-text="${escapeHtml(text)}">
    <span class="copy-icon-wrap" aria-hidden="true">
      <svg class="icon-copy" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
      <svg class="icon-check" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg>
    </span>
    <span data-copy-status>${escapeHtml(label)}</span>
  </button>`;
}

function bindCopies(root) {
  const shared = siteHelper("bindCopyButtons");
  if (shared) {
    shared(root);
    return;
  }
  for (const btn of root.querySelectorAll("[data-copy-text]")) {
    if (btn.dataset.copyBound === "1") continue;
    btn.dataset.copyBound = "1";
    btn.addEventListener("click", async () => {
      const text = (btn.getAttribute("data-copy-text") || "").trim();
      const target = btn.querySelector("[data-copy-status]") || btn;
      const orig = target.textContent;
      if (!text || !navigator.clipboard) return;
      try {
        await navigator.clipboard.writeText(text);
        target.textContent = "Copied";
        btn.classList.add("is-copied");
        setTimeout(() => {
          target.textContent = orig;
          btn.classList.remove("is-copied");
        }, 1800);
      } catch {
        target.textContent = "Failed";
      }
    });
  }
}

function refreshSegmented(root) {
  const shared = siteHelper("initSegmented");
  if (shared && root) shared(root);
}

function activatePane(stackEl, activeEl) {
  if (!stackEl || !activeEl) return;
  const shared = siteHelper("setCrossfadePane");
  if (shared) {
    shared(stackEl, activeEl);
    return;
  }
  for (const pane of stackEl.querySelectorAll(":scope > .crossfade-pane")) {
    const isTarget = pane === activeEl;
    pane.classList.toggle("is-active", isTarget);
    pane.setAttribute("data-pane-active", String(isTarget));
    pane.setAttribute("aria-hidden", String(!isTarget));
    pane.inert = !isTarget;
  }
}

function bindArrowNav(container, selector, vertical = false) {
  container.addEventListener("keydown", (ev) => {
    const prevKey = vertical ? "ArrowUp" : "ArrowLeft";
    const nextKey = vertical ? "ArrowDown" : "ArrowRight";
    if (![prevKey, nextKey, "Home", "End"].includes(ev.key)) return;
    const items = Array.from(container.querySelectorAll(selector));
    const idx = items.indexOf(document.activeElement);
    if (idx < 0 || items.length === 0) return;
    ev.preventDefault();
    let next = idx;
    if (ev.key === nextKey) next = (idx + 1) % items.length;
    else if (ev.key === prevKey) next = (idx - 1 + items.length) % items.length;
    else if (ev.key === "Home") next = 0;
    else if (ev.key === "End") next = items.length - 1;
    items[next].focus();
    items[next].click();
  });
}

const OFFLINE_NOTICE =
  "Live catalog unavailable offline. Serve website/ over HTTP to inspect routes, roles, and skills.";

const EXECUTION_MODES = {
  LADDER: {
    summary: "Sequential specialist gates separate authoring from independent review and audit.",
    nodes: [
      { text: "Plan", sep: "->" },
      { text: "Build", sep: "->" },
      { text: "Review", sep: "->" },
      { text: "Custody", sep: "->" },
      { text: "Audit", sep: "" },
    ],
  },
  PARALLEL_FANOUT: {
    summary: "Isolated research tracks explore options concurrently before one clean synthesis.",
    nodes: [
      { text: "Coordinator", sep: "=>" },
      { text: "Track A", sep: "||" },
      { text: "Track B", sep: "||" },
      { text: "Track C", sep: "=>" },
      { text: "Synthesis", sep: "" },
    ],
  },
  TEAMWORK_DAG: {
    summary: "Coordinated swarm workers execute parallel task graphs in separate worktrees.",
    nodes: [
      { text: "Board", sep: "=>" },
      { text: "Worker 1", sep: "||" },
      { text: "Worker 2", sep: "->" },
      { text: "Verifier", sep: "->" },
      { text: "Merge", sep: "" },
    ],
  },
  BOOST_TOURNAMENT: {
    summary: "Competing specialist passes race before reviewers pick the best patch.",
    nodes: [
      { text: "Prompt", sep: "=>" },
      { text: "Pass A", sep: "vs" },
      { text: "Pass B", sep: "->" },
      { text: "Review", sep: "->" },
      { text: "Winner", sep: "" },
    ],
  },
};

const PIPELINE_STAGES = [
  { key: "INVESTIGATION", label: "Investigator", role: "investigator", short: "RCA", note: "Reproduces failures in scratch before any code edit." },
  { key: "PLANNING", label: "Planner", role: "planner", short: "Plan", note: "Maps boundaries, files, and checks without editing source." },
  { key: "EXECUTION", label: "Builder", role: "builder", short: "Build", note: "Applies focused diffs and runs local tests to plan." },
  { key: "CODE_REVIEW", label: "Reviewer", role: "reviewer", short: "Review", note: "Audits the exact diff read-only for regressions." },
  { key: "GIT_CUSTODY", label: "Custodian", role: "custodian", short: "Custody", note: "Checks hygiene, fitness score, and atomic git commits." },
  { key: "QA_AUDIT", label: "Auditor", role: "auditor", short: "Audit", note: "Certifies committed HEAD with tests and signed verdict." },
];

const CORE_TOOLS = ["read_file", "run_command", "manage_task", "send_message"];
const WRITE_TOOLS = ["write_file", "edit_file"];
const ORCH_TOOLS = ["invoke_subagent", "define_subagent", "ask_question"];

const ROLE_META = {
  architect: {
    posture: "Read + write (full)",
    subagents: true,
    tools: [...CORE_TOOLS, ...WRITE_TOOLS, ...ORCH_TOOLS, "schedule", "generate_image", "search_web", "finish", "run_workflow", "search_marketplace"],
  },
  auditor: {
    posture: "Read-only (fenced)",
    subagents: false,
    tools: [...CORE_TOOLS, "schedule", "search_web"],
  },
  builder: {
    posture: "Read + write (scoped)",
    subagents: false,
    tools: [...CORE_TOOLS, ...WRITE_TOOLS, "search_web", "finish"],
  },
  coordinator: {
    posture: "Artifact-only",
    subagents: true,
    tools: [...CORE_TOOLS, ...WRITE_TOOLS, ...ORCH_TOOLS, "schedule", "run_workflow"],
  },
  custodian: {
    posture: "Read-only (git custody)",
    subagents: false,
    tools: [...CORE_TOOLS],
  },
  investigator: {
    posture: "Scratch + RCA only",
    subagents: false,
    tools: [...CORE_TOOLS, ...WRITE_TOOLS, "search_web"],
  },
  planner: {
    posture: "Artifact-only",
    subagents: true,
    tools: [...CORE_TOOLS, ...WRITE_TOOLS, ...ORCH_TOOLS, "search_web"],
  },
  reviewer: {
    posture: "Read-only (diff)",
    subagents: false,
    tools: [...CORE_TOOLS, "search_web"],
  },
  swarm_orchestrator: {
    posture: "Orchestrator + ledger",
    subagents: true,
    tools: [...CORE_TOOLS, ...WRITE_TOOLS, ...ORCH_TOOLS, "schedule", "run_workflow"],
  },
};

const CODEX_RULES = {
  "PSL-INV-001": {
    title: "Empirical verification",
    meta: "Stop hook",
    rule: "Run the native test suite and observe exit 0 before declaring work complete. Keep tests fast, hermetic, and free of stale build caches.",
  },
  "PSL-INV-002": {
    title: "Observed evidence",
    meta: "Ledger gate",
    rule: "State only paths, symbols, and outputs directly observed in the active session. Mark inferences clearly and report exact test scopes.",
  },
  "PSL-INV-003": {
    title: "Tool determinism",
    meta: "Safety hook",
    rule: "Never swallow errors or mask exit codes on failing probes. Apply contiguous surgical edits and verify binaries before running them.",
  },
  "PSL-INV-004": {
    title: "Context hygiene",
    meta: "Token gauge",
    rule: "Scale checkpoints across 256k, 512k, and 1M windows at 70% amber and 90% red. Avoid polling loops and keep single-source skill links.",
  },
  "PSL-INV-005": {
    title: "Risk-scaled planning",
    meta: "Anti-drift hook",
    rule: "Write a plan for high-blast-radius changes and skip ceremony for tiny fixes. Confirm destructive actions and escalate after two failures.",
  },
  "PSL-INV-006": {
    title: "Independent verification",
    meta: "Gate 2",
    rule: "Keep Author != Verifier through independent review and clean-HEAD audits. Keep the coordinator out of edits and use built-in role markers.",
  },
  "PSL-INV-007": {
    title: "Live reality",
    meta: "HUD contract",
    rule: "Bind diagnostic views to live runtime streams instead of static fakes. Track active routes cleanly and purge stale nodes on re-injection.",
  },
  "PSL-INV-008": {
    title: "Architectural fitness",
    meta: "AFF 100.0/100",
    rule: "Keep strict layer boundaries, an acyclic import graph, and externalized assets. Bound in-memory caches with explicit LRU or TTL limits.",
  },
  "PSL-RE-001": {
    title: "Cleanroom reverse engineering",
    meta: "On-demand pack",
    rule: "Quarantine binary disassembly inside .dirtyroom/ and mount cached analysis read-only. Validate outputs against typed obligation ledgers.",
  },
};

const RUNWAY_TIERS = {
  "256k": { total: 256, label: "256k", amber: "179k", red: "230k", horizon: 80 },
  "512k": { total: 512, label: "512k", amber: "358k", red: "461k", horizon: 160 },
  "1M": { total: 1000, label: "1M", amber: "700k", red: "900k", horizon: 320 },
};

const CREW_PROFILES = [
  {
    role: "investigator",
    nickname: "Bug Detective",
    superpower: "Reproduces tricky bugs in scratch before anyone guesses at a fix.",
    guardrail: "Strictly read-only on your product code.",
  },
  {
    role: "planner",
    nickname: "Blueprint Mapper",
    superpower: "Maps affected files, risks, and checks into a clear plan first.",
    guardrail: "Writes plans only, never touches source files.",
  },
  {
    role: "architect",
    nickname: "Systems Designer",
    superpower: "Leads cross-module refactors while keeping imports clean and acyclic.",
    guardrail: "Delegates surprises to investigator and never self-certifies.",
  },
  {
    role: "builder",
    nickname: "Focused Coder",
    superpower: "Writes surgical diffs and runs targeted tests on your exact task.",
    guardrail: "Zero scope creep; hands off to an independent reviewer.",
  },
  {
    role: "reviewer",
    nickname: "Second Pair of Eyes",
    superpower: "Reads your exact diff to catch regressions and subtle logic bugs.",
    guardrail: "Write-blocked by runtime hooks so review stays independent.",
  },
  {
    role: "custodian",
    nickname: "Repo & Git Keeper",
    superpower: "Keeps git commits atomic, scratch files out of git, and fitness at 100/100.",
    guardrail: "Read-only on source code; never runs destructive git resets.",
  },
  {
    role: "auditor",
    nickname: "Final Test Certifier",
    superpower: "Runs the full test suite and health checks on clean HEAD before sign-off.",
    guardrail: "Never patches code in-band; signs a verified verdict.",
  },
  {
    role: "coordinator",
    nickname: "Flight Director",
    superpower: "Splits milestones into safe lanes, dispatches playbooks, and tracks checkpoints.",
    guardrail: "Zero direct code edits; keeps you in the pilot's seat.",
  },
  {
    role: "swarm_orchestrator",
    nickname: "Fleet Conductor",
    superpower: "Coordinates multi-machine workers, worktrees, and staggered PR merges.",
    guardrail: "Pauses for your call whenever fleet capacity runs dry.",
  },
];

const CREW_SCENARIOS = {
  default: {
    roles: [],
    formations: [],
    summary: "Pick a scenario to highlight the crew roles and flight formation that fit your job.",
  },
  vibe: {
    roles: ["coordinator", "builder", "reviewer"],
    formations: ["solo-ladder"],
    summary: "Solo Ladder pairs you with Builder and Reviewer so weekend shipping stays fast and safe.",
  },
  rescue: {
    roles: ["investigator", "planner", "builder", "reviewer", "auditor"],
    formations: ["parallel-wingmen"],
    summary: "Parallel Wingmen scouts failing paths side by side while Investigator, Builder, and Auditor lock down the fix.",
  },
  ship: {
    roles: ["coordinator", "architect", "builder", "reviewer", "custodian", "auditor", "swarm_orchestrator"],
    formations: ["native-swarm-fleet"],
    summary: "Native /swarm runs specialists across isolated worktrees and verifies every diff through Gate 2.",
  },
};

function initCrewSection() {
  const podsEl = document.getElementById("crew-pods");
  const inspectorEl = document.getElementById("crew-inspector");
  const scenariosEl = document.getElementById("crew-scenarios");
  const statusEl = document.getElementById("crew-scenario-status");
  const formationsEl = document.getElementById("crew-formations");
  if (!podsEl || !inspectorEl || !scenariosEl || !statusEl || !formationsEl) return;

  let selectedRole = "investigator";
  let activeScenario = "default";

  inspectorEl.innerHTML = CREW_PROFILES.map((p) => {
    const isInitial = p.role === selectedRole;
    return `<div class="crossfade-pane${isInitial ? " is-active" : ""}" data-crew-pane="${escapeHtml(p.role)}" data-pane-active="${String(isInitial)}" aria-hidden="${String(!isInitial)}"${isInitial ? "" : " inert"}>
      <div class="flex-row-between">
        <span><strong>${escapeHtml(p.nickname)}</strong> (<code>${escapeHtml(p.role)}</code>): ${escapeHtml(p.superpower)} <strong>Guardrail:</strong> ${escapeHtml(p.guardrail)}</span>
        <button type="button" class="text-btn" data-jump-role="${escapeHtml(p.role)}">Full role</button>
      </div>
    </div>`;
  }).join("");

  const crewPanes = new Map(
    Array.from(inspectorEl.querySelectorAll(":scope > [data-crew-pane]"), (el) => [el.dataset.crewPane, el])
  );

  statusEl.innerHTML = Object.entries(CREW_SCENARIOS).map(([key, sc]) => {
    const isInitial = key === activeScenario;
    return `<p class="methodology-note crossfade-pane${isInitial ? " is-active" : ""}" data-scenario-pane="${escapeHtml(key)}" data-pane-active="${String(isInitial)}" aria-hidden="${String(!isInitial)}"${isInitial ? "" : " inert"}>${escapeHtml(sc.summary)}</p>`;
  }).join("");

  const scenarioPanes = new Map(
    Array.from(statusEl.querySelectorAll(":scope > [data-scenario-pane]"), (el) => [el.dataset.scenarioPane, el])
  );

  const memberButtons = Array.from(podsEl.querySelectorAll("button[data-crew-role]"));
  const scenarioButtons = Array.from(scenariosEl.querySelectorAll("button[data-crew-scenario]"));
  const formationCards = Array.from(formationsEl.querySelectorAll("[data-formation]"));

  function renderCrew() {
    for (const btn of memberButtons) {
      const isSelected = btn.dataset.crewRole === selectedRole;
      btn.classList.toggle("is-active", isSelected);
      btn.setAttribute("aria-pressed", String(isSelected));
    }
    activatePane(inspectorEl, crewPanes.get(selectedRole) || crewPanes.get("investigator"));
  }

  function renderScenario() {
    const sc = CREW_SCENARIOS[activeScenario] || CREW_SCENARIOS.default;
    const roleSet = new Set(sc.roles);
    const formSet = new Set(sc.formations);

    for (const btn of scenarioButtons) {
      const isActive = btn.dataset.crewScenario === activeScenario;
      btn.classList.toggle("is-active", isActive);
      btn.classList.toggle("is-highlighted", isActive);
      btn.setAttribute("aria-pressed", String(isActive));
    }
    for (const btn of memberButtons) {
      btn.classList.toggle("is-highlighted", roleSet.has(btn.dataset.crewRole));
    }
    for (const card of formationCards) {
      card.classList.toggle("is-highlighted", formSet.has(card.dataset.formation));
    }
    activatePane(statusEl, scenarioPanes.get(activeScenario) || scenarioPanes.get("default"));
  }

  podsEl.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-crew-role]");
    if (!btn) return;
    selectedRole = btn.dataset.crewRole;
    renderCrew();
  });

  inspectorEl.addEventListener("click", (ev) => {
    const jump = ev.target.closest("[data-jump-role]");
    if (jump) jumpToRole(jump.dataset.jumpRole);
  });

  scenariosEl.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-crew-scenario]");
    if (!btn) return;
    const next = btn.dataset.crewScenario;
    activeScenario = activeScenario === next ? "default" : next;
    renderScenario();
  });

  bindArrowNav(scenariosEl, "button[data-crew-scenario]");
  renderCrew();
  renderScenario();
}

let selectRoleExternal = null;

function jumpToRole(roleName) {
  if (typeof selectRoleExternal === "function") {
    selectRoleExternal(roleName);
  }
  const section = document.getElementById("personas");
  if (section) {
    section.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

function initModeBar() {
  const group = document.getElementById("mode-segmented");
  const summaryEl = document.getElementById("mode-summary");
  const stageEl = document.getElementById("mode-diagram-stage");
  if (!group || !summaryEl || !stageEl) return;

  const modeKeys = Object.keys(EXECUTION_MODES);
  let activeMode = "LADDER";

  summaryEl.innerHTML = modeKeys.map((key) => {
    const isInitial = key === activeMode;
    return `<p class="methodology-note crossfade-pane${isInitial ? " is-active" : ""}" data-mode-pane="${escapeHtml(key)}" aria-hidden="${String(!isInitial)}"${isInitial ? "" : " inert"}>${escapeHtml(EXECUTION_MODES[key].summary)}</p>`;
  }).join("");

  stageEl.innerHTML = modeKeys.map((key) => {
    const isInitial = key === activeMode;
    const nodesHtml = EXECUTION_MODES[key].nodes
      .map((n, idx) => {
        const node = `<span class="mode-node" style="--stagger: ${idx}">${escapeHtml(n.text)}</span>`;
        const link = n.sep
          ? `<span class="mode-link" aria-hidden="true">${escapeHtml(n.sep)}</span>`
          : "";
        return node + link;
      })
      .join("");
    return `<div class="mode-diagram crossfade-pane${isInitial ? " is-active" : ""}" data-mode="${escapeHtml(key)}" data-mode-pane="${escapeHtml(key)}" aria-hidden="${String(!isInitial)}"${isInitial ? "" : " inert"}>${nodesHtml}</div>`;
  }).join("");

  const summaryPanes = new Map(
    Array.from(summaryEl.querySelectorAll(":scope > [data-mode-pane]"), (el) => [el.dataset.modePane, el])
  );
  const diagramPanes = new Map(
    Array.from(stageEl.querySelectorAll(":scope > [data-mode-pane]"), (el) => [el.dataset.modePane, el])
  );

  function render() {
    stageEl.dataset.mode = activeMode;
    activatePane(summaryEl, summaryPanes.get(activeMode) || summaryPanes.get("LADDER"));
    activatePane(stageEl, diagramPanes.get(activeMode) || diagramPanes.get("LADDER"));

    for (const btn of group.querySelectorAll("button[data-mode]")) {
      const selected = btn.dataset.mode === activeMode;
      btn.classList.toggle("is-active", selected);
      btn.setAttribute("aria-checked", String(selected));
    }
    refreshSegmented(group);
  }

  group.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-mode]");
    if (!btn) return;
    activeMode = btn.dataset.mode;
    render();
  });

  bindArrowNav(group, "button[data-mode]");
  render();
}

function initWorkflowRouter(routes) {
  const stripEl = document.getElementById("route-selector-strip");
  const searchInput = document.getElementById("route-search-input");
  const modeSelect = document.getElementById("route-mode-select");
  const panelEl = document.getElementById("route-detail-panel");
  const jsonCodeEl = document.getElementById("route-json-code");
  const jsonCopyBtn = document.getElementById("route-json-copy");
  const jsonLabelEl = document.getElementById("route-json-label");
  const theadEl = document.getElementById("routes-table-thead");
  const tbodyEl = document.getElementById("routes-table-tbody");
  if (!stripEl || !panelEl) return;

  if (!Array.isArray(routes) || routes.length === 0) {
    panelEl.innerHTML = `<p class="methodology-note">${escapeHtml(OFFLINE_NOTICE)}</p>`;
    return;
  }

  if (theadEl) {
    theadEl.innerHTML = `<tr>
      <th scope="col">Route</th>
      <th scope="col">Alias</th>
      <th scope="col">Entry</th>
      <th scope="col">Mode</th>
      <th scope="col">Pipeline</th>
      <th scope="col">Deliverable</th>
    </tr>`;
  }

  const SVG_NS = "http://www.w3.org/2000/svg";
  const STAGE_XS = [50, 150, 250, 350, 450, 550];
  let activeLetter = routes[0].letter;
  let inspectedStageKey = null;
  let lastFilteredKey = "";

  const headersHtml = routes.map((r, idx) => {
    const isInitial = idx === 0;
    const cmd = `agyis cockpit route ${r.letter}`;
    return `<div class="crossfade-pane${isInitial ? " is-active" : ""}" data-route-pane="${escapeHtml(r.letter)}" aria-hidden="${String(!isInitial)}"${isInitial ? "" : " inert"}>
      <div class="flex-row-between">
        <h3>Route ${escapeHtml(r.letter)}: ${escapeHtml(r.title)}</h3>
        <div class="flex-row-between">
          <code>${escapeHtml(cmd)}</code>
          ${copyButtonHtml(cmd, "Copy")}
        </div>
      </div>
    </div>`;
  }).join("");

  const nodesHtml = PIPELINE_STAGES.map((stage, idx) => {
    const barrier = idx === 2
      ? `<div class="stage-barrier" aria-label="Independent verification boundary"><span>Author != Verifier</span></div>`
      : "";
    return `<button type="button" class="stage-node is-inactive" data-stage-key="${escapeHtml(stage.key)}" aria-pressed="false">
      <span class="stage-node-dot" aria-hidden="true"></span>
      <span class="stage-node-label">${escapeHtml(stage.label)}</span>
      <span class="stage-node-role">${escapeHtml(stage.short)}</span>
    </button>${barrier}`;
  }).join("");

  const readoutsHtml = PIPELINE_STAGES.map((stage, idx) => {
    const isInitial = idx === 0;
    return `<div class="crossfade-pane${isInitial ? " is-active" : ""}" data-stage-pane="${escapeHtml(stage.key)}" aria-hidden="${String(!isInitial)}"${isInitial ? "" : " inert"}>
      <div class="flex-row-between methodology-note">
        <span><strong>${escapeHtml(stage.label)}</strong> (<span data-stage-status>Active</span>) &middot; ${escapeHtml(stage.note)}</span>
        <button type="button" class="text-btn" data-jump-role="${escapeHtml(stage.role)}">Inspect role</button>
      </div>
    </div>`;
  }).join("");

  const fieldsHtml = routes.map((r, idx) => {
    const isInitial = idx === 0;
    return `<div class="crossfade-pane${isInitial ? " is-active" : ""}" data-route-pane="${escapeHtml(r.letter)}" aria-hidden="${String(!isInitial)}"${isInitial ? "" : " inert"}>
      <dl class="stage-fields">
        <div class="stage-field">
          <dt class="stage-field-key">Entry role</dt>
          <dd class="stage-field-val"><code>${escapeHtml(r.starting_specialist)}</code> &middot; ${escapeHtml(r.mode === "PARALLEL_FANOUT" ? "Parallel" : "Ladder")}</dd>
        </div>
        <div class="stage-field">
          <dt class="stage-field-key">Deliverable</dt>
          <dd class="stage-field-val">${escapeHtml(r.primary_deliverable)}</dd>
        </div>
        <div class="stage-field">
          <dt class="stage-field-key">Guardrail</dt>
          <dd class="stage-field-val">${escapeHtml(r.critical_invariants)}</dd>
        </div>
      </dl>
    </div>`;
  }).join("");

  panelEl.innerHTML = `
    <p id="route-empty-msg" class="methodology-note" hidden>No route matches the active filter.</p>
    <div id="route-stage-shell" class="stack-md">
      <div id="route-header-stack" class="crossfade-stack crossfade-stack--center">${headersHtml}</div>
      <div class="stage-graph" role="group" aria-label="6-stage pipeline graph">
        <svg class="stage-graph-svg" viewBox="0 0 600 40" preserveAspectRatio="none" aria-hidden="true">
          <line x1="50" y1="20" x2="550" y2="20" stroke="var(--border-strong)" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linecap="round"/>
          <g id="stage-active-spans"></g>
        </svg>
        ${nodesHtml}
      </div>
      <div id="stage-readout-stack" class="crossfade-stack crossfade-stack--center" aria-live="polite">${readoutsHtml}</div>
      <div id="route-fields-stack" class="crossfade-stack">${fieldsHtml}</div>
    </div>
  `;
  bindCopies(panelEl);

  const emptyMsgEl = panelEl.querySelector("#route-empty-msg");
  const shellEl = panelEl.querySelector("#route-stage-shell");
  const headerStack = panelEl.querySelector("#route-header-stack");
  const fieldsStack = panelEl.querySelector("#route-fields-stack");
  const readoutStack = panelEl.querySelector("#stage-readout-stack");
  const spansGroup = panelEl.querySelector("#stage-active-spans");
  const stageButtons = Array.from(panelEl.querySelectorAll("button[data-stage-key]"));
  const headerPanes = new Map(
    Array.from(headerStack.querySelectorAll(":scope > [data-route-pane]"), (el) => [el.dataset.routePane, el])
  );
  const fieldPanes = new Map(
    Array.from(fieldsStack.querySelectorAll(":scope > [data-route-pane]"), (el) => [el.dataset.routePane, el])
  );
  const readoutPanes = new Map(
    Array.from(readoutStack.querySelectorAll(":scope > [data-stage-pane]"), (el) => [el.dataset.stagePane, el])
  );

  function getFiltered() {
    const q = (searchInput?.value || "").trim().toLowerCase();
    const mode = modeSelect?.value || "all";
    return routes.filter((r) => {
      if (mode !== "all" && r.mode !== mode) return false;
      if (!q) return true;
      const aliases = Array.isArray(r.mnemonic_aliases) ? r.mnemonic_aliases.join(" ") : "";
      const hay = `${r.letter} ${r.alias} ${aliases} ${r.title} ${r.starting_specialist}`.toLowerCase();
      return hay.includes(q);
    });
  }

  function syncStageReadout(activeSet) {
    const stageKey = readoutPanes.has(inspectedStageKey) ? inspectedStageKey : PIPELINE_STAGES[0].key;
    for (const [key, pane] of readoutPanes) {
      const statusSpan = pane.querySelector("[data-stage-status]");
      if (statusSpan) statusSpan.textContent = activeSet.has(key) ? "Active" : "Skipped";
    }
    activatePane(readoutStack, readoutPanes.get(stageKey));
  }

  function buildPayload(route) {
    const seq = Array.isArray(route.stage_sequence) && route.stage_sequence.length > 0
      ? route.stage_sequence
      : ["PLANNING"];
    return JSON.stringify({
      protocol_version: "2026.1",
      task_id: `ROUTE-${route.letter}-001`,
      stage: seq[0],
      status: "PASS",
      sender_role: "cockpit_director",
      next_recommended_stage: seq[1] || seq[0],
      git_commit_hash: "HEAD",
      diff_summary: { modified_files: [], added_lines: 0, deleted_lines: 0 },
      verification: { command: "./agyis test", exit_code: 0, passed_tests: 0, failed_tests: 0 },
      artifacts: route.default_artifacts || {},
      defect_ledger: [],
    }, null, 2);
  }

  function syncPipelineSpans(activeSet) {
    if (!spansGroup) return;
    spansGroup.replaceChildren();
    const activeIndices = PIPELINE_STAGES
      .map((s, i) => (activeSet.has(s.key) ? i : -1))
      .filter((i) => i >= 0);

    for (let k = 0; k < activeIndices.length - 1; k += 1) {
      const line = document.createElementNS(SVG_NS, "line");
      line.setAttribute("x1", String(STAGE_XS[activeIndices[k]]));
      line.setAttribute("y1", "20");
      line.setAttribute("x2", String(STAGE_XS[activeIndices[k + 1]]));
      line.setAttribute("y2", "20");
      line.setAttribute("stroke", "var(--cyan)");
      line.setAttribute("stroke-width", "2.5");
      line.setAttribute("vector-effect", "non-scaling-stroke");
      line.setAttribute("stroke-linecap", "round");
      line.setAttribute("opacity", "0.9");
      spansGroup.appendChild(line);
    }
  }

  function renderDetail(route) {
    if (!route) {
      emptyMsgEl.hidden = false;
      shellEl.hidden = true;
      return;
    }

    emptyMsgEl.hidden = true;
    shellEl.hidden = false;

    const activeSet = new Set(Array.isArray(route.stage_sequence) ? route.stage_sequence : []);
    if (!inspectedStageKey || !PIPELINE_STAGES.some((s) => s.key === inspectedStageKey)) {
      const firstActive = PIPELINE_STAGES.find((s) => activeSet.has(s.key));
      inspectedStageKey = firstActive ? firstActive.key : PIPELINE_STAGES[0].key;
    }

    activatePane(headerStack, headerPanes.get(route.letter));
    activatePane(fieldsStack, fieldPanes.get(route.letter));
    syncPipelineSpans(activeSet);

    for (const btn of stageButtons) {
      const key = btn.dataset.stageKey;
      const isActive = activeSet.has(key);
      const isCurrent = key === inspectedStageKey;
      btn.classList.toggle("is-active", isActive);
      btn.classList.toggle("is-inactive", !isActive);
      btn.classList.toggle("is-current", isCurrent);
      btn.setAttribute("aria-pressed", String(isCurrent));
      if (isCurrent) btn.setAttribute("aria-current", "step");
      else btn.removeAttribute("aria-current");
    }

    syncStageReadout(activeSet);

    const payload = buildPayload(route);
    if (jsonCodeEl) jsonCodeEl.textContent = payload;
    if (jsonCopyBtn) jsonCopyBtn.setAttribute("data-copy-text", payload);
    if (jsonLabelEl) jsonLabelEl.textContent = `agyis_stage_transition_payload.json (Route ${route.letter})`;
  }

  function render() {
    const filtered = getFiltered();
    if (filtered.length > 0 && !filtered.some((r) => r.letter === activeLetter)) {
      activeLetter = filtered[0].letter;
      inspectedStageKey = null;
    }

    const filteredKey = filtered.map((r) => r.letter).join(",");
    const setChanged = filteredKey !== lastFilteredKey;
    lastFilteredKey = filteredKey;

    stripEl.hidden = filtered.length === 0;
    if (setChanged) {
      const buttonsHtml = filtered.map((r) => {
        const selected = r.letter === activeLetter;
        return `<button type="button" class="segmented-opt${selected ? " is-active" : ""}" data-route-letter="${escapeHtml(r.letter)}" aria-pressed="${selected ? "true" : "false"}" aria-label="Route ${escapeHtml(r.letter)}: ${escapeHtml(r.alias)}" title="${escapeHtml(r.letter)}: ${escapeHtml(r.alias)}">${escapeHtml(r.letter)}</button>`;
      }).join("");
      stripEl.innerHTML = `<span class="segmented-indicator" aria-hidden="true"></span>${buttonsHtml}`;
    } else {
      for (const btn of stripEl.querySelectorAll("button[data-route-letter]")) {
        const selected = btn.dataset.routeLetter === activeLetter;
        btn.classList.toggle("is-active", selected);
        btn.setAttribute("aria-pressed", String(selected));
      }
    }
    refreshSegmented(stripEl);

    const selected = filtered.find((r) => r.letter === activeLetter) || filtered[0] || null;
    renderDetail(selected);

    if (tbodyEl) {
      if (setChanged) {
        tbodyEl.innerHTML = filtered.map((r) => `
          <tr class="${r.letter === activeLetter ? "is-selected" : ""}" data-route-row="${escapeHtml(r.letter)}">
            <td data-label="Route"><button type="button" class="text-btn" data-route-letter="${escapeHtml(r.letter)}">${escapeHtml(r.letter)}</button></td>
            <td data-label="Alias"><code>${escapeHtml(r.alias)}</code></td>
            <td data-label="Entry"><code>${escapeHtml(r.starting_specialist)}</code></td>
            <td data-label="Mode"><code>${escapeHtml(r.mode)}</code></td>
            <td data-label="Pipeline">${escapeHtml(r.pipeline_route)}</td>
            <td data-label="Deliverable">${escapeHtml(r.primary_deliverable)}</td>
          </tr>
        `).join("");
      } else {
        for (const row of tbodyEl.querySelectorAll("tr[data-route-row]")) {
          row.classList.toggle("is-selected", row.dataset.routeRow === activeLetter);
        }
      }
    }
  }

  stripEl.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-route-letter]");
    if (!btn) return;
    activeLetter = btn.dataset.routeLetter;
    inspectedStageKey = null;
    render();
  });

  panelEl.addEventListener("click", (ev) => {
    const node = ev.target.closest("button[data-stage-key]");
    if (node) {
      inspectedStageKey = node.dataset.stageKey;
      const route = routes.find((r) => r.letter === activeLetter);
      if (route) {
        const activeSet = new Set(Array.isArray(route.stage_sequence) ? route.stage_sequence : []);
        for (const btn of stageButtons) {
          const isCurrent = btn.dataset.stageKey === inspectedStageKey;
          btn.classList.toggle("is-current", isCurrent);
          btn.setAttribute("aria-pressed", String(isCurrent));
          if (isCurrent) btn.setAttribute("aria-current", "step");
          else btn.removeAttribute("aria-current");
        }
        syncStageReadout(activeSet);
      }
      return;
    }
    const jump = ev.target.closest("[data-jump-role]");
    if (jump) jumpToRole(jump.dataset.jumpRole);
  });

  bindArrowNav(panelEl, "button[data-stage-key]");

  if (tbodyEl) {
    tbodyEl.addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-route-letter]");
      const row = ev.target.closest("tr[data-route-row]");
      const letter = btn?.dataset.routeLetter || row?.dataset.routeRow;
      if (!letter) return;
      activeLetter = letter;
      inspectedStageKey = null;
      render();
      panelEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  }

  bindArrowNav(stripEl, "button[data-route-letter]");
  if (searchInput) searchInput.addEventListener("input", render);
  if (modeSelect) modeSelect.addEventListener("change", render);
  render();
}

function initPersonas(roles, maxTools = 20) {
  const listEl = document.getElementById("persona-selector-list");
  const panelEl = document.getElementById("persona-detail-panel");
  const theadEl = document.getElementById("persona-table-thead");
  const tbodyEl = document.getElementById("persona-summary-tbody");
  if (!listEl || !panelEl) return;

  if (!Array.isArray(roles) || roles.length === 0) {
    panelEl.innerHTML = `<p class="methodology-note">${escapeHtml(OFFLINE_NOTICE)}</p>`;
    return;
  }

  if (theadEl) {
    theadEl.innerHTML = `<tr>
      <th scope="col">Role</th>
      <th scope="col">Dispatch</th>
      <th scope="col">Tools</th>
      <th scope="col">Write posture</th>
      <th scope="col">Subagents</th>
    </tr>`;
  }

  let selectedRole = roles[0].role;

  panelEl.innerHTML = `<div id="persona-detail-stack" class="crossfade-stack">${roles.map((spec, idx) => {
    const isInitial = idx === 0;
    const meta = ROLE_META[spec.role] || { posture: "Scoped", subagents: false, tools: [] };
    const cmd = `agyis agents prompt ${spec.role}`;
    const typename = spec.default_typename || "self";
    return `<div class="crossfade-pane${isInitial ? " is-active" : ""}" data-persona-pane="${escapeHtml(spec.role)}" aria-hidden="${String(!isInitial)}"${isInitial ? "" : " inert"}>
      <div class="stack-md">
        <div class="stack-sm">
          <div class="flex-row-between">
            <h3>${escapeHtml(spec.title)}</h3>
            <code>[AGYIS-ROLE: ${escapeHtml(spec.role)}]</code>
          </div>
          <p class="methodology-note">${escapeHtml(spec.summary)}</p>
        </div>

        <dl class="stage-fields">
          <div class="stage-field">
            <dt class="stage-field-key">Built-in dispatch</dt>
            <dd class="stage-field-val"><code>${escapeHtml(typename)}</code></dd>
          </div>
          <div class="stage-field">
            <dt class="stage-field-key">Write posture</dt>
            <dd class="stage-field-val">${escapeHtml(meta.posture)}</dd>
          </div>
          <div class="stage-field">
            <dt class="stage-field-key">Prompt CLI</dt>
            <dd class="stage-field-val flex-row-between">
              <code>${escapeHtml(cmd)}</code>
              ${copyButtonHtml(cmd, "Copy")}
            </dd>
          </div>
        </dl>

        <div class="stack-sm">
          <span class="mono-status">Scoped tools (${meta.tools.length} / ${maxTools})</span>
          <div class="inline-mono-list">${meta.tools.map((t) => escapeHtml(t)).join(", ")}</div>
        </div>
      </div>
    </div>`;
  }).join("")}</div>`;
  bindCopies(panelEl);

  const detailStack = panelEl.querySelector("#persona-detail-stack");
  const detailPanes = new Map(
    Array.from(detailStack.querySelectorAll(":scope > [data-persona-pane]"), (el) => [el.dataset.personaPane, el])
  );

  function renderDetail() {
    const spec = roles.find((r) => r.role === selectedRole) || roles[0];

    for (const btn of listEl.querySelectorAll("button[data-persona]")) {
      const isSelected = btn.dataset.persona === spec.role;
      btn.classList.toggle("is-active", isSelected);
      btn.setAttribute("aria-selected", String(isSelected));
    }

    activatePane(detailStack, detailPanes.get(spec.role) || detailPanes.get(roles[0].role));
  }

  listEl.innerHTML = roles.map((r) => `
    <button type="button" class="selector-item" role="option" aria-selected="false" data-persona="${escapeHtml(r.role)}">
      <code>${escapeHtml(r.role)}</code>
    </button>
  `).join("");

  listEl.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-persona]");
    if (!btn) return;
    selectedRole = btn.dataset.persona;
    renderDetail();
  });

  bindArrowNav(listEl, "button[data-persona]", true);

  if (tbodyEl) {
    tbodyEl.innerHTML = roles.map((r) => {
      const meta = ROLE_META[r.role] || { posture: "Scoped", subagents: false, tools: [] };
      return `<tr>
        <td data-label="Role"><code>${escapeHtml(r.role)}</code></td>
        <td data-label="Dispatch"><code>${escapeHtml(r.default_typename || "self")}</code></td>
        <td data-label="Tools">${meta.tools.length} / ${maxTools}</td>
        <td data-label="Write posture">${escapeHtml(meta.posture)}</td>
        <td data-label="Subagents">${meta.subagents ? "Allowed" : "Disabled"}</td>
      </tr>`;
    }).join("");
  }

  selectRoleExternal = (roleName) => {
    if (roles.some((r) => r.role === roleName)) {
      selectedRole = roleName;
      renderDetail();
    }
  };

  renderDetail();
}

function initToolTaxonomy(tax) {
  const controls = document.getElementById("tool-group-controls");
  const stackEl = document.getElementById("tool-group-stack");
  if (!controls || !stackEl || !tax) return;

  const groups = {
    canonical: {
      label: "Canonical",
      desc: `Standard built-in platform tools (ceiling: ${tax.max_agent_tools || 20}).`,
      items: Array.isArray(tax.canonical_platform_tools) ? tax.canonical_platform_tools : [],
    },
    swarm: {
      label: "Swarm",
      desc: "Injected dynamically during active swarm sessions.",
      items: Array.isArray(tax.swarm_runtime_tools) ? tax.swarm_runtime_tools : [],
    },
    plan: {
      label: "Plan",
      desc: "Root-session plan mode controls.",
      items: Array.isArray(tax.root_plan_mode_tools) ? tax.root_plan_mode_tools : [],
    },
    legacy: {
      label: "Legacy aliases",
      desc: "Automatically normalized to canonical equivalents.",
      items: tax.legacy_platform_tool_aliases && typeof tax.legacy_platform_tool_aliases === "object"
        ? Object.entries(tax.legacy_platform_tool_aliases).map(([k, v]) => `${k} -> ${v}`)
        : [],
    },
  };

  let activeGroup = "canonical";
  const entries = Object.entries(groups);

  controls.innerHTML = `<span class="segmented-indicator" aria-hidden="true"></span>` +
    entries.map(([key, g]) => `
      <button type="button" class="segmented-opt${key === activeGroup ? " is-active" : ""}" role="radio" aria-checked="${key === activeGroup ? "true" : "false"}" data-tool-group="${key}">${escapeHtml(g.label)} (${g.items.length})</button>
    `).join("");

  stackEl.innerHTML = entries.map(([key, g]) => {
    const isInitial = key === activeGroup;
    return `<div class="crossfade-pane${isInitial ? " is-active" : ""}" data-tool-pane="${key}" aria-hidden="${String(!isInitial)}"${isInitial ? "" : " inert"}>
      <div class="stack-sm">
        <p class="methodology-note">${escapeHtml(g.desc)}</p>
        <div class="inline-mono-list">${escapeHtml(g.items.join(", "))}</div>
      </div>
    </div>`;
  }).join("");

  const toolPanes = new Map(
    Array.from(stackEl.querySelectorAll(":scope > [data-tool-pane]"), (el) => [el.dataset.toolPane, el])
  );

  function render() {
    activatePane(stackEl, toolPanes.get(activeGroup) || toolPanes.get("canonical"));
    for (const btn of controls.querySelectorAll("button[data-tool-group]")) {
      const selected = btn.dataset.toolGroup === activeGroup;
      btn.classList.toggle("is-active", selected);
      btn.setAttribute("aria-checked", String(selected));
    }
    refreshSegmented(controls);
  }

  controls.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-tool-group]");
    if (!btn) return;
    activeGroup = btn.dataset.toolGroup;
    render();
  });

  bindArrowNav(controls, "button[data-tool-group]");
  render();
}

function initCodex(liveIds) {
  const container = document.getElementById("codex-accordion");
  if (!container) return;

  const orderedIds = Array.isArray(liveIds) && liveIds.length > 0
    ? liveIds.map((item) => item.id).filter(Boolean)
    : Object.keys(CODEX_RULES);

  const liveTitleById = new Map(
    (Array.isArray(liveIds) ? liveIds : []).map((item) => [item.id, item.title])
  );

  container.innerHTML = orderedIds.map((id) => {
    const entry = CODEX_RULES[id] || {
      title: liveTitleById.get(id) || id,
      meta: "Invariant",
      rule: liveTitleById.get(id) || "",
    };
    return `<details>
      <summary>
        <span class="acc-id">${escapeHtml(id)}</span>
        <span class="acc-title">${escapeHtml(entry.title)}</span>
        <span class="acc-meta">${escapeHtml(entry.meta)}</span>
      </summary>
      <div class="drawer-body">
        <p>${escapeHtml(entry.rule)}</p>
      </div>
    </details>`;
  }).join("");
}

function initRunwayLab() {
  const lab = document.getElementById("runway-lab");
  const toggle = document.getElementById("runway-window-toggle");
  const slider = document.getElementById("runway-slider");
  const pctEl = document.getElementById("runway-pct");
  const tokensEl = document.getElementById("runway-tokens");
  const stepsEl = document.getElementById("runway-steps");
  const feedbackEl = document.getElementById("runway-feedback");
  const statusEl = document.getElementById("runway-status");
  const alertEl = document.getElementById("runway-alert");
  if (!lab || !toggle || !slider || !pctEl || !tokensEl || !stepsEl || !feedbackEl || !statusEl || !alertEl) return;

  alertEl.innerHTML = `<div class="flex-row-between">
    <span>Checkpoint now: <code>agyis checkpoint prep (~45 ms)</code></span>
    ${copyButtonHtml("agyis checkpoint prep", "Copy")}
  </div>`;
  bindCopies(alertEl);

  let tierKey = "512k";
  let lastAlertKey = "";

  function update() {
    const pct = Math.max(0, Math.min(100, Number(slider.value) || 0));
    const tier = RUNWAY_TIERS[tierKey] || RUNWAY_TIERS["512k"];
    const usedK = Math.round((tier.total * pct) / 100);
    const usedSteps = Math.round((tier.horizon * pct) / 100);
    const usedLabel = usedK >= 1000 ? `${(usedK / 1000).toFixed(2).replace(/\.00$/, "")}M` : `${usedK}k`;

    const zone = pct >= 90 ? "danger" : pct >= 70 ? "warn" : "safe";
    lab.classList.toggle("is-safe", zone === "safe");
    lab.classList.toggle("is-warn", zone === "warn");
    lab.classList.toggle("is-danger", zone === "danger");
    lab.style.setProperty("--runway-pct", `${pct}%`);

    pctEl.textContent = `${pct}%`;
    tokensEl.textContent = `${usedLabel} / ${tier.label} tokens`;
    stepsEl.textContent = `${usedSteps} / ${tier.horizon} steps`;
    slider.setAttribute(
      "aria-valuetext",
      `${pct} percent context pressure, ${usedLabel} of ${tier.label} tokens, ${zone === "danger" ? "red checkpoint zone" : zone === "warn" ? "amber convergence zone" : "safe runway"}`
    );

    const alertKey = `${zone}:${tierKey}`;
    if (alertKey !== lastAlertKey) {
      lastAlertKey = alertKey;
      if (zone !== "danger") {
        statusEl.textContent = zone === "warn"
          ? `Converge deliverables \u00b7 80/160/320 horizon (${tier.horizon} steps, red at ${tier.red})`
          : `Safe cruise runway \u00b7 amber at ${tier.amber}, red at ${tier.red}.`;
      }
      activatePane(feedbackEl, zone === "danger" ? alertEl : statusEl);
    }

    for (const btn of toggle.querySelectorAll("button[data-window]")) {
      const selected = btn.dataset.window === tierKey;
      btn.classList.toggle("is-active", selected);
      btn.setAttribute("aria-checked", String(selected));
    }
    refreshSegmented(toggle);
  }

  slider.addEventListener("input", update);
  toggle.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-window]");
    if (!btn) return;
    tierKey = btn.dataset.window;
    update();
  });

  for (const gateBtn of document.querySelectorAll(".gate-chain [data-jump-role]")) {
    gateBtn.addEventListener("click", () => jumpToRole(gateBtn.dataset.jumpRole));
  }

  bindArrowNav(toggle, "button[data-window]");
  update();
}

function initSkillsAndPresets(presets, skills) {
  const langSelect = document.getElementById("preset-lang-select");
  const roleSelect = document.getElementById("preset-role-select");
  const cmdEl = document.getElementById("preset-command");
  const copyBtn = document.getElementById("preset-copy-btn");
  const resolvedEl = document.getElementById("preset-resolved");

  const langMap = presets?.language_runtime || {};
  const roleMap = presets?.architectural_role || {};

  if (langSelect && Object.keys(langMap).length > 0) {
    langSelect.innerHTML = Object.keys(langMap)
      .map((k) => `<option value="${escapeHtml(k)}"${k === "python" ? " selected" : ""}>${escapeHtml(k)}</option>`)
      .join("");
  }
  if (roleSelect && Object.keys(roleMap).length > 0) {
    roleSelect.innerHTML = Object.keys(roleMap)
      .map((k) => `<option value="${escapeHtml(k)}"${k === "backend" ? " selected" : ""}>${escapeHtml(k)}</option>`)
      .join("");
  }

  function renderPreset() {
    if (!langSelect || !roleSelect || !cmdEl) return;
    const lang = langSelect.value;
    const role = roleSelect.value;
    const cmd = `agyis init . -s ${lang} -r ${role}`;
    cmdEl.textContent = cmd;
    if (copyBtn) copyBtn.setAttribute("data-copy-text", cmd);
    if (resolvedEl) {
      const combined = Array.from(new Set([...(langMap[lang] || []), ...(roleMap[role] || [])]));
      resolvedEl.textContent = combined.length > 0 ? combined.join(", ") : "base core skills";
    }
  }

  if (langSelect) langSelect.addEventListener("change", renderPreset);
  if (roleSelect) roleSelect.addEventListener("change", renderPreset);
  renderPreset();

  const catGroup = document.getElementById("skill-category-group");
  const searchInput = document.getElementById("skill-search-input");
  const showAllBtn = document.getElementById("skills-show-all-btn");
  const statusEl = document.getElementById("skills-count-status");
  const gridEl = document.getElementById("skills-grid");
  if (!gridEl) return;

  if (!Array.isArray(skills) || skills.length === 0) {
    gridEl.innerHTML = `<p class="methodology-note">${escapeHtml(OFFLINE_NOTICE)}</p>`;
    return;
  }

  let activeCat = "stack";
  let showAll = false;
  const total = skills.length;

  const searchLabelEl = document.getElementById("skill-search-label");
  if (searchLabelEl) {
    searchLabelEl.textContent = `Search all ${total} skills`;
  }
  if (searchInput) {
    searchInput.placeholder = `Search all ${total} skills`;
  }

  function renderSkills() {
    const q = (searchInput?.value || "").trim().toLowerCase();
    const filtered = skills.filter((s) => {
      if (q) {
        return `${s.name} ${s.category} ${s.description || ""}`.toLowerCase().includes(q);
      }
      if (showAll) return true;
      return s.category === activeCat;
    });

    if (statusEl) {
      statusEl.textContent = q
        ? `${filtered.length} of ${total} matching skills`
        : showAll
          ? `Showing all ${total} skills`
          : `Showing ${filtered.length} of ${total} skills`;
    }

    if (showAllBtn) {
      showAllBtn.textContent = showAll && !q ? "Show Stack only" : `Show all ${total}`;
      showAllBtn.setAttribute("aria-pressed", String(showAll && !q));
    }

    if (catGroup) {
      for (const btn of catGroup.querySelectorAll("button[data-skill-cat]")) {
        const selected = !q && !showAll && btn.dataset.skillCat === activeCat;
        btn.classList.toggle("is-active", selected);
        btn.setAttribute("aria-pressed", String(selected));
      }
      refreshSegmented(catGroup);
    }

    if (filtered.length === 0) {
      gridEl.innerHTML = `<p class="methodology-note">No skills match the active search.</p>`;
      return;
    }

    gridEl.innerHTML = filtered.map((s) => `
      <article class="skill-card tilt-card" data-tilt="2.5">
        <code>${escapeHtml(s.name)}</code>
        <p>${escapeHtml(s.description || "")}</p>
        <span class="skill-meta">${escapeHtml(s.category || "workflow")}</span>
      </article>
    `).join("");

    siteHelper("initTilt")?.(gridEl);
  }

  if (catGroup) {
    catGroup.addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-skill-cat]");
      if (!btn) return;
      activeCat = btn.dataset.skillCat;
      showAll = false;
      if (searchInput && searchInput.value) searchInput.value = "";
      renderSkills();
    });
    bindArrowNav(catGroup, "button[data-skill-cat]");
  }

  if (showAllBtn) {
    showAllBtn.addEventListener("click", () => {
      showAll = !showAll;
      if (showAll && searchInput && searchInput.value) searchInput.value = "";
      if (!showAll) activeCat = "stack";
      renderSkills();
    });
  }

  if (searchInput) {
    searchInput.addEventListener("input", () => {
      if (searchInput.value.trim()) showAll = false;
      renderSkills();
    });
  }

  renderSkills();
}

async function bootCognitivePage() {
  initCrewSection();
  initModeBar();
  initRunwayLab();

  let surfaces = null;
  let overview = null;

  try {
    const [surfacesRes, overviewRes] = await Promise.allSettled([
      fetchBundle("surfaces.json"),
      fetchBundle("overview.json"),
    ]);
    if (surfacesRes.status === "fulfilled") surfaces = surfacesRes.value;
    if (overviewRes.status === "fulfilled") overview = overviewRes.value;
  } catch {
    surfaces = null;
  }

  if (overview?.workspace_inventory) {
    const inv = overview.workspace_inventory;
    const rolesEl = document.getElementById("cog-kpi-roles");
    const skillsEl = document.getElementById("cog-kpi-skills");
    if (rolesEl && typeof inv.agents?.roles_count === "number") {
      rolesEl.textContent = String(inv.agents.roles_count);
    }
    if (skillsEl && typeof inv.skills?.count === "number") {
      skillsEl.textContent = String(inv.skills.count);
    }
  }

  initCodex(surfaces?.codex_invariant_ids);
  initWorkflowRouter(surfaces?.canonical_routes);
  initPersonas(surfaces?.roles, surfaces?.tool_taxonomy?.max_agent_tools || 20);
  initToolTaxonomy(surfaces?.tool_taxonomy);
  initSkillsAndPresets(surfaces?.presets, surfaces?.skills);
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", bootCognitivePage, { once: true });
} else {
  bootCognitivePage();
}
