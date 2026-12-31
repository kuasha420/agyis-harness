// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Arafat Zahan (@kuasha420)
// Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
// Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

const LOCAL_BUNDLE_CACHE = new Map();
const MAX_HUD_ROWS = 3;
const HUD_SLOT_COUNT = 6;
const AFF_GAUGE_RADIUS = 50;
const AFF_GAUGE_CIRCUMFERENCE = 2 * Math.PI * AFF_GAUGE_RADIUS;

const COPY_BTN_ICONS =
  '<span class="copy-icon-wrap" aria-hidden="true">' +
  '<svg class="icon-copy" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>' +
  '<svg class="icon-check" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>' +
  "</span>";

function getSiteHelper(name) {
  return window.AgyisSite && typeof window.AgyisSite[name] === "function"
    ? window.AgyisSite[name]
    : null;
}

async function fetchBundle(filename) {
  const sharedFetch = getSiteHelper("fetchBundle");
  if (sharedFetch) return sharedFetch(filename);
  if (LOCAL_BUNDLE_CACHE.has(filename)) return LOCAL_BUNDLE_CACHE.get(filename);
  const rawRoot = document.body?.dataset?.dataRoot || "../data/";
  const dataRoot = rawRoot.endsWith("/") ? rawRoot : `${rawRoot}/`;
  const url = new URL(`${dataRoot}${filename}`, document.baseURI);
  const resp = await fetch(url);
  if (!resp.ok) throw new Error(`HTTP ${resp.status} loading ${filename}`);
  const payload = await resp.json();
  LOCAL_BUNDLE_CACHE.set(filename, payload);
  return payload;
}

function formatInt(value) {
  const shared = getSiteHelper("formatInt");
  if (shared) return shared(value);
  return new Intl.NumberFormat("en-US").format(Math.round(Number(value) || 0));
}

function formatCompactTokens(tokens) {
  const n = Number(tokens) || 0;
  if (n >= 100000) return `${Math.round(n / 1000)}k`;
  if (n >= 1000) return `${(n / 1000).toFixed(1).replace(/\.0$/, "")}k`;
  return String(n);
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

function positionFloatingTooltip(el, x, y) {
  const shared = getSiteHelper("positionTooltip");
  if (shared) {
    shared(el, x, y);
    return;
  }
  const pad = 12;
  const rect = el.getBoundingClientRect();
  const width = rect.width || 220;
  const height = rect.height || 88;
  const left = Math.max(pad, Math.min(window.innerWidth - width - pad, x - width / 2));
  const preferTop = y - height - 14;
  const top = preferTop >= pad ? preferTop : Math.min(window.innerHeight - height - pad, y + 18);
  el.style.transform = `translate3d(${Math.round(left)}px, ${Math.round(top)}px, 0)`;
}

function prefersInstantMotion() {
  try {
    const params = new URLSearchParams(window.location.search);
    if (params.get("reducedMotion") === "1" || params.get("screenshot") === "1") return true;
  } catch {
    // Ignore malformed query strings
  }
  return Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
}

// Simulated multi-row context packing & SPA route profiles (PSL-INV-007)
const HUD_SCHEMATIC_PROFILES = {
  root: {
    meta: "Local :40624 \u00b7 agyis-harness \u00b7 512k",
    status: "Active: /c/9bbbcf1e \u00b7 Coordinator \u00b7 2 panes",
    capacity: 512000,
    checkpoints: {
      cp1: {
        rows: 3,
        inflationPct: 3.4,
        burnVelocity: "14.2k tok/min",
        segments: [
          { label: "System & Rules", short: "System", tokens: 24800, color: "var(--accent, #2dd4bf)", status: "Pinned" },
          { label: "Platform & MCP Tools", short: "Tools", tokens: 38200, color: "#FB7185", status: "Cached" },
          { label: "User & Assistant Turns", short: "Turns", tokens: 164000, color: "#FDA4AF", status: "Active" },
          { label: "Compacted Tool Outputs", short: "Outputs", tokens: 82600, color: "#2AD089", status: "Compacted" },
          { label: "Thinking & Reasoning", short: "Thinking", tokens: 32400, color: "#F5B74F", status: "Reasoning" },
          { label: "Hook Guardrail Checks", short: "Hooks", tokens: 400, color: "#C084FC", status: "Verified" },
        ],
      },
      cp2: {
        rows: 2,
        inflationPct: 2.1,
        burnVelocity: "6.8k tok/min",
        segments: [
          { label: "System & Rules", short: "System", tokens: 24800, color: "var(--accent, #2dd4bf)", status: "Pinned" },
          { label: "Platform & MCP Tools", short: "Tools", tokens: 38200, color: "#FB7185", status: "Cached" },
          { label: "Checkpoint Summary", short: "Summary", tokens: 18400, color: "#FDA4AF", status: "Sealed" },
          { label: "Post-Compaction Outputs", short: "Outputs", tokens: 43800, color: "#2AD089", status: "Active" },
          { label: "Thinking & Reasoning", short: "Thinking", tokens: 14900, color: "#F5B74F", status: "Reasoning" },
          { label: "Hook Guardrail Checks", short: "Hooks", tokens: 300, color: "#C084FC", status: "Verified" },
        ],
      },
      all: {
        rows: 3,
        inflationPct: 4.8,
        burnVelocity: "11.4k tok/min",
        segments: [
          { label: "System & Rules", short: "System", tokens: 49600, color: "var(--accent, #2dd4bf)", status: "Pinned" },
          { label: "Platform & MCP Tools", short: "Tools", tokens: 76400, color: "#FB7185", status: "Cached" },
          { label: "Dialogue & Checkpoint", short: "Dialogue", tokens: 182400, color: "#FDA4AF", status: "Combined" },
          { label: "Tool Outputs (Compacted)", short: "Outputs", tokens: 126400, color: "#2AD089", status: "Compacted" },
          { label: "Thinking & Reasoning", short: "Thinking", tokens: 47300, color: "#F5B74F", status: "Reasoning" },
          { label: "Hook Guardrail Checks", short: "Hooks", tokens: 700, color: "#C084FC", status: "Verified" },
        ],
      },
    },
  },
  child: {
    meta: "Local :40624 \u00b7 builder pane \u00b7 512k",
    status: "Active: /c/ffa96935 \u00b7 Builder \u00b7 parent jump",
    capacity: 512000,
    checkpoints: {
      cp1: {
        rows: 2,
        inflationPct: 1.9,
        burnVelocity: "9.6k tok/min",
        segments: [
          { label: "System & Role Spec", short: "System", tokens: 16200, color: "var(--accent, #2dd4bf)", status: "Pinned" },
          { label: "Scoped Tools (8/20)", short: "Tools", tokens: 14100, color: "#FB7185", status: "Cached" },
          { label: "Plan & File Reads", short: "Reads", tokens: 96000, color: "#FDA4AF", status: "Active" },
          { label: "Edit & Test Traces", short: "Traces", tokens: 41800, color: "#2AD089", status: "Compacted" },
          { label: "Thinking & Reasoning", short: "Thinking", tokens: 21500, color: "#F5B74F", status: "Reasoning" },
          { label: "Hook Guardrail Checks", short: "Hooks", tokens: 400, color: "#C084FC", status: "Verified" },
        ],
      },
      cp2: {
        rows: 1,
        inflationPct: 1.4,
        burnVelocity: "4.3k tok/min",
        segments: [
          { label: "System & Role Spec", short: "System", tokens: 16200, color: "var(--accent, #2dd4bf)", status: "Pinned" },
          { label: "Scoped Tools (8/20)", short: "Tools", tokens: 14100, color: "#FB7185", status: "Cached" },
          { label: "Checkpoint Summary", short: "Summary", tokens: 12100, color: "#FDA4AF", status: "Sealed" },
          { label: "Verification Output", short: "Outputs", tokens: 17900, color: "#2AD089", status: "Passed" },
          { label: "Thinking & Reasoning", short: "Thinking", tokens: 9400, color: "#F5B74F", status: "Reasoning" },
          { label: "Hook Guardrail Checks", short: "Hooks", tokens: 300, color: "#C084FC", status: "Verified" },
        ],
      },
      all: {
        rows: 2,
        inflationPct: 3.1,
        burnVelocity: "7.8k tok/min",
        segments: [
          { label: "System & Role Spec", short: "System", tokens: 32400, color: "var(--accent, #2dd4bf)", status: "Pinned" },
          { label: "Scoped Tools (8/20)", short: "Tools", tokens: 28200, color: "#FB7185", status: "Cached" },
          { label: "Plan & File Reads", short: "Reads", tokens: 108100, color: "#FDA4AF", status: "Combined" },
          { label: "Edit & Test Traces", short: "Traces", tokens: 59700, color: "#2AD089", status: "Compacted" },
          { label: "Thinking & Reasoning", short: "Thinking", tokens: 30900, color: "#F5B74F", status: "Reasoning" },
          { label: "Hook Guardrail Checks", short: "Hooks", tokens: 700, color: "#C084FC", status: "Verified" },
        ],
      },
    },
  },
  auditor: {
    meta: "Local :40624 \u00b7 auditor pane \u00b7 512k",
    status: "Active: /c/4285221e \u00b7 Auditor \u00b7 read-only",
    capacity: 512000,
    checkpoints: {
      cp1: {
        rows: 2,
        inflationPct: 1.6,
        burnVelocity: "7.1k tok/min",
        segments: [
          { label: "System & Role Spec", short: "System", tokens: 14800, color: "var(--accent, #2dd4bf)", status: "Pinned" },
          { label: "Verifier Tools (6/20)", short: "Tools", tokens: 11200, color: "#FB7185", status: "Cached" },
          { label: "Diff & Artifact Reads", short: "Reads", tokens: 58200, color: "#FDA4AF", status: "Active" },
          { label: "Test & AFF Logs", short: "Logs", tokens: 34200, color: "#2AD089", status: "Compacted" },
          { label: "Thinking & Reasoning", short: "Thinking", tokens: 17400, color: "#F5B74F", status: "Reasoning" },
          { label: "Hook Guardrail Checks", short: "Hooks", tokens: 400, color: "#C084FC", status: "Verified" },
        ],
      },
      cp2: {
        rows: 1,
        inflationPct: 1.2,
        burnVelocity: "3.2k tok/min",
        segments: [
          { label: "System & Role Spec", short: "System", tokens: 14800, color: "var(--accent, #2dd4bf)", status: "Pinned" },
          { label: "Verifier Tools (6/20)", short: "Tools", tokens: 11200, color: "#FB7185", status: "Cached" },
          { label: "Evidence Digest", short: "Digest", tokens: 9800, color: "#FDA4AF", status: "Sealed" },
          { label: "Signed Verdict Output", short: "Verdict", tokens: 6100, color: "#2AD089", status: "Signed" },
          { label: "Thinking & Reasoning", short: "Thinking", tokens: 7100, color: "#F5B74F", status: "Reasoning" },
          { label: "Hook Guardrail Checks", short: "Hooks", tokens: 300, color: "#C084FC", status: "Verified" },
        ],
      },
      all: {
        rows: 2,
        inflationPct: 2.5,
        burnVelocity: "5.5k tok/min",
        segments: [
          { label: "System & Role Spec", short: "System", tokens: 29600, color: "var(--accent, #2dd4bf)", status: "Pinned" },
          { label: "Verifier Tools (6/20)", short: "Tools", tokens: 22400, color: "#FB7185", status: "Cached" },
          { label: "Diff & Evidence Digest", short: "Digest", tokens: 68000, color: "#FDA4AF", status: "Combined" },
          { label: "Test & Verdict Logs", short: "Logs", tokens: 40300, color: "#2AD089", status: "Compacted" },
          { label: "Thinking & Reasoning", short: "Thinking", tokens: 24500, color: "#F5B74F", status: "Reasoning" },
          { label: "Hook Guardrail Checks", short: "Hooks", tokens: 700, color: "#C084FC", status: "Verified" },
        ],
      },
    },
  },
};

// All 26 logical agyis re subcommands
const RE_SUBCOMMANDS = [
  {
    name: "status",
    category: "workspace",
    flags: "--json",
    example: "agyis re status --json",
    purpose: "Inspect dirtyroom root, Ghidra projects, indexed SQLite symbol counts, and REA acceleration patch status.",
  },
  {
    name: "init",
    category: "workspace",
    flags: "[path] --project <name> --json",
    example: "agyis re init . --project TargetBinary",
    purpose: "Scaffold a quarantined .dirtyroom/ workspace with SQLite index, environment file, and Ghidra directory.",
  },
  {
    name: "patch-rea",
    category: "workspace",
    flags: "--apply | --revert | --check --json",
    example: "agyis re patch-rea --apply",
    purpose: "Check, apply, or revert the direct-mount Ghidra acceleration patch (-noanalysis -readOnly zero-copy bypass).",
  },
  {
    name: "pre-analyze",
    category: "workspace",
    flags: "<binary> --project <name> --overwrite --json",
    example: "agyis re pre-analyze .dirtyroom/binaries/target.bin --project TargetBinary",
    purpose: "Run one-time headless Ghidra pre-analysis on PE/ELF/Mach-O binaries and index functions, strings, and RTTI into SQLite.",
  },
  {
    name: "find",
    category: "query",
    flags: "<pattern> --type all|func|str|rtti --limit 50 --json",
    example: "agyis re find \"AuthSession\" --type all --limit 25",
    purpose: "Query indexed functions, strings, and RTTI vtable classes from the dirtyroom SQLite cache in under 2 ms.",
  },
  {
    name: "addr",
    category: "query",
    flags: "<address> --binary <bin> --json",
    example: "agyis re addr 0x140042a10 --json",
    purpose: "Inspect and translate Virtual Address (VA), Relative Virtual Address (RVA), and File Offset with symbol resolution.",
  },
  {
    name: "xrefs",
    category: "query",
    flags: "<target> --type all|code|data --binary <bin> --json",
    example: "agyis re xrefs 0x140042a10 --type code --json",
    purpose: "Run a dual-mode cross-reference scan combining the SQLite xref cache with direct binary scanning.",
  },
  {
    name: "disasm",
    category: "query",
    flags: "<target> --binary <bin> --bytes 128 --limit 50",
    example: "agyis re disasm 0x140042a10 --bytes 128",
    purpose: "Disassemble instructions at a symbol or virtual address via native Intel-syntax objdump.",
  },
  {
    name: "scan",
    category: "query",
    flags: "--bytes <hex> | --disp <off> | --vtable <va|cls> --section <sec> --limit 50 --json",
    example: "agyis re scan --bytes \"48 8B ?? 00\" --section .text --limit 25 --json",
    purpose: "Run bounded binary scans for wildcard hex byte patterns, ModRM displacement offsets, or RTTI vtable layouts.",
  },
  {
    name: "decompile",
    category: "decompile",
    flags: "<procedure|addr> --binary <bin> --timeout 180 --no-cache",
    example: "agyis re decompile 0x140042a10 --timeout 180",
    purpose: "Decompile a procedure or interior address via the active bridge daemon or CLI with cache acceleration.",
  },
  {
    name: "cache",
    category: "decompile",
    flags: "status|clear --type all|decompile --dry-run --json",
    example: "agyis re cache status --json",
    purpose: "Inspect hit statistics or safely clear the sub-5 ms SQLite decompiler query cache.",
  },
  {
    name: "daemon",
    category: "decompile",
    flags: "status|start|stop --foreground --json",
    example: "agyis re daemon start",
    purpose: "Manage the persistent background bridge supervisor daemon to avoid repeated JVM and Ghidra startup overhead.",
  },
  {
    name: "prime",
    category: "decompile",
    flags: "--top 20 --file <symbols> --binary <bin> --timeout 60 --dry-run --json",
    example: "agyis re prime --top 20 --dry-run",
    purpose: "Pre-warm the decompiler query cache across top-priority symbols or an explicit symbol list.",
  },
  {
    name: "pcap",
    category: "maintenance",
    flags: "<file> --limit 50 --filter <expr>",
    example: "agyis re pcap capture.pcapng --filter \"tls.handshake\" --limit 50",
    purpose: "Inspect packet capture frames via tshark with optional Wireshark display filters.",
  },
  {
    name: "seed",
    category: "maintenance",
    flags: "--pcap <file> --binary <bin> --limit <N> --json",
    example: "agyis re seed --pcap capture.pcapng --binary target.bin",
    purpose: "Ingest PCAP protocol frames into the dirtyroom SQLite database and link them to binary analysis runs.",
  },
  {
    name: "clean",
    category: "maintenance",
    flags: "--locks --logs --vacuum --force --dry-run --json",
    example: "agyis re clean --locks --logs --vacuum --dry-run",
    purpose: "Remove stale Ghidra lock files, prune old logs, and vacuum the SQLite symbol database.",
  },
  {
    name: "read",
    category: "query",
    flags: "<address> --type bytes|ptr|str|vtable --binary <bin> --json",
    example: "agyis re read 0x140042a10 --type bytes --json",
    purpose: "Read typed bytes, pointers, strings, or vtables at a virtual address or offset.",
  },
  {
    name: "vtable",
    category: "query",
    flags: "<va|class> --binary <bin> --json",
    example: "agyis re vtable AuthSession --json",
    purpose: "Inspect vtable slots by hex VA or RTTI class name.",
  },
  {
    name: "sync-db",
    category: "workspace",
    flags: "--project <name> --binary <bin> --json",
    example: "agyis re sync-db --project TargetBinary",
    purpose: "Export headless Ghidra symbols and cross-references into the dirtyroom SQLite database.",
  },
  {
    name: "capture",
    category: "maintenance",
    flags: "list|add|verify --json",
    example: "agyis re capture list --json",
    purpose: "Manage the immutable chmod 0444 PCAP capture vault.",
  },
  {
    name: "summarize",
    category: "decompile",
    flags: "<target> --binary <bin> --json",
    example: "agyis re summarize 0x140042a10 --json",
    purpose: "Summarize function(s) via local LLM into Wave 3 overlay annotations.",
  },
  {
    name: "name",
    category: "workspace",
    flags: "<address> <symbol> --json",
    example: "agyis re name 0x140042a10 AuthSession_Verify",
    purpose: "Annotate a virtual address with a symbol name in the dirtyroom index.",
  },
  {
    name: "note",
    category: "workspace",
    flags: "<address> <text> --json",
    example: "agyis re note 0x140042a10 \"Validates HMAC tag\"",
    purpose: "Attach a summary note to a virtual address without wiping its symbol name.",
  },
  {
    name: "struct",
    category: "workspace",
    flags: "<name> --json",
    example: "agyis re struct SessionCtx --json",
    purpose: "Define or inspect recovered struct layouts in the cleanroom schema.",
  },
  {
    name: "unknown",
    category: "workspace",
    flags: "list|add|resolve --json",
    example: "agyis re unknown list --json",
    purpose: "Track open and resolved RE/cleanroom unknowns.",
  },
  {
    name: "context",
    category: "workspace",
    flags: "--json",
    example: "agyis re context --json",
    purpose: "Display the current RE working-set manifest.",
  },
];

// All 18 ReviewedObligation strictObject keys
const OBLIGATION_SCHEMA_KEYS = [
  { key: "obligation_id", group: "identity", type: "string (stable ID)", constraint: "Regex ^[A-Za-z][A-Za-z0-9._:/-]*$; unique across reviewed_obligations.", desc: "Canonical stable identifier referencing the behavioral requirement in manifest bindings and dependencies." },
  { key: "obligation_version", group: "identity", type: "integer >= 1", constraint: "Non-boolean integer >= 1 (REA 6.9.0).", desc: "Monotonic specification revision number tracking schema updates to this obligation." },
  { key: "title", group: "identity", type: "string (non-empty)", constraint: "NUL-free non-empty text.", desc: "Concise human-readable title summarizing the cleanroom behavior under verification." },
  { key: "application_layer", group: "identity", type: "enum string", constraint: "One of: cli, protocol, electron, persistence, process, runtime, packaging, native-abi, application, other.", desc: "Architectural layer classifying where the reconstructed obligation executes." },
  { key: "family", group: "identity", type: "string (non-empty)", constraint: "NUL-free non-empty text (default: cleanroom).", desc: "Subsystem or capability family grouping related cleanroom obligations." },
  { key: "target", group: "authority", type: "strictObject (4 keys)", constraint: "Exact keys: artifact_sha256 (null or 64-hex), application_node_id (null or jag_node_<64-hex>), semantic_node_id (null or jsrg_node_<64-hex>), location (non-empty string).", desc: "Cryptographically anchored target locator binding the obligation to shipped artifact digests or graph nodes." },
  { key: "required", group: "authority", type: "boolean", constraint: "Strict JSON boolean.", desc: "Marks whether closure of this obligation is mandatory for cleanroom certification." },
  { key: "required_case_kinds", group: "authority", type: "array[enum] (non-empty)", constraint: "Values from: positive, negative, malformed, cancellation, teardown.", desc: "Test vector classes required in manifest.bindings[].fixtures before active required obligations pass." },
  { key: "required_original_authority", group: "authority", type: "enum string", constraint: "One of: static, runtime, process, external.", desc: "Minimum evidence authority required from analysis of the original reference target." },
  { key: "required_fixture_authority", group: "authority", type: "enum string", constraint: "One of: unit, integration, protocol, renderer, packaged-process, native-abi, live-observation, external.", desc: "Proof authority level required for cleanroom test fixtures reproducing the contract." },
  { key: "required_verifier_authority", group: "authority", type: "enum string", constraint: "One of: unit, integration, protocol, renderer, packaged-process, native-abi, live-observation, external.", desc: "Proof authority level required for the independent verifier command executing in manifest.bindings[].verifier." },
  { key: "requires_parser_type", group: "authority", type: "boolean", constraint: "When true on an active required obligation, manifest.bindings[].parser_type ({parser, schema, domain_type}) cannot be null.", desc: "Declares whether wire/binary input decoding requires a formal parser, schema, and domain type binding." },
  { key: "dependency_obligation_ids", group: "gaps", type: "array[stable ID]", constraint: "Must reference existing obligation_ids in reviewed_obligations; self-dependency forbidden.", desc: "Upstream obligations that must hold before this behavior can be certified." },
  { key: "residual_unknown_ids", group: "gaps", type: "array[unk_<64-hex>]", constraint: "Must exist in evidence_bundle.unknowns; must be empty on active required obligations.", desc: "Tracks unresolved questions linked to append-only revision-chained unknown records." },
  { key: "unavailable_authority", group: "gaps", type: "array[string]", constraint: "Non-empty strings; must be empty on active required obligations.", desc: "Lists verification authorities currently unavailable in the execution environment (e.g. hardware-gated paths)." },
  { key: "required_next_evidence", group: "gaps", type: "array[string]", constraint: "Non-empty strings; must be empty on active required obligations.", desc: "Concrete next empirical observations required to close a blocked obligation." },
  { key: "disposition", group: "proof", type: "enum string", constraint: "One of: active, blocked, out-of-scope.", desc: "Current governance state; active + required enforces full owner binding, fixture case kinds, and passing verifier." },
  { key: "review_evidence_ids", group: "proof", type: "array[ev_<64-hex>] (non-empty)", constraint: "At least 1 retained evidence_id present in evidence_bundle.records.", desc: "Cryptographic SHA-256 evidence records backing the analyst review of this obligation." },
];

function initHudSchematic() {
  const routeSelect = document.getElementById("hud-route-select");
  const cpControls = document.getElementById("hud-checkpoint-controls");
  const metaEl = document.getElementById("hud-ctx-workspace-meta");
  const statusEl = document.getElementById("hud-route-status");
  const capEl = document.getElementById("hud-ctx-capacity");
  const packEl = document.getElementById("hud-ctx-packing");
  const rowsEl = document.getElementById("hud-ctx-rows");
  const legendEl = document.getElementById("hud-ctx-legend");
  const tooltipEl = document.getElementById("hud-bar-tooltip");
  if (!routeSelect || !cpControls || !rowsEl) return;

  // Persistent 3x6 DOM slot pool so CSS inline-size/flex-basis/opacity transitions animate smoothly
  const rowNodes = [];
  const slotMeta = new WeakMap();
  const fragment = document.createDocumentFragment();
  for (let r = 0; r < MAX_HUD_ROWS; r += 1) {
    const rowDiv = document.createElement("div");
    rowDiv.className = "hud-ctx-row";
    rowDiv.dataset.rowIndex = String(r);
    const slots = [];
    for (let s = 0; s < HUD_SLOT_COUNT; s += 1) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "hud-ctx-seg";
      btn.dataset.rowIndex = String(r);
      btn.dataset.segIndex = String(s);
      btn.style.appearance = "none";
      btn.style.flexGrow = "0";
      btn.style.flexShrink = "1";
      btn.style.border = "0";
      btn.style.padding = "0";
      btn.tabIndex = -1;
      btn.setAttribute("aria-hidden", "true");
      rowDiv.appendChild(btn);
      slots.push(btn);
    }
    fragment.appendChild(rowDiv);
    rowNodes.push({ rowDiv, slots });
  }
  rowsEl.textContent = "";
  rowsEl.appendChild(fragment);

  let activeRoute = "root";
  let activeCp = "cp1";
  let pinnedBtn = null;

  function hideTooltip() {
    if (!tooltipEl) return;
    tooltipEl.classList.remove("is-visible");
    tooltipEl.setAttribute("aria-hidden", "true");
    tooltipEl.style.transform = "translate3d(-9999px, -9999px, 0)";
    tooltipEl.textContent = "";
  }

  function showTooltipFor(btn, clientX, clientY) {
    if (!tooltipEl) return;
    const info = slotMeta.get(btn);
    if (!info) return;
    const tokenLine = info.isSplit
      ? `${formatInt(info.sliceTokens)} tokens (of ${formatInt(info.totalTokens)})`
      : `${formatInt(info.sliceTokens)} tokens`;
    const statusText = info.isClamped ? `${info.status} \u00b7 2 px floor` : info.status;
    tooltipEl.innerHTML =
      `<strong>${escapeHtml(info.label)}</strong>` +
      `<div>${escapeHtml(tokenLine)}</div>` +
      `<div>${info.windowPct}% window \u00b7 ${info.usedPct}% used \u00b7 Row ${info.rowNum}</div>` +
      `<div>Status: ${escapeHtml(statusText)}</div>`;
    tooltipEl.setAttribute("aria-hidden", "false");
    tooltipEl.classList.add("is-visible");

    let x = clientX;
    let y = clientY;
    if (typeof x !== "number" || typeof y !== "number") {
      const rect = btn.getBoundingClientRect();
      x = rect.left + rect.width / 2;
      y = rect.top;
    }
    positionFloatingTooltip(tooltipEl, x, y);
  }

  function clearPinned() {
    if (pinnedBtn) {
      pinnedBtn.setAttribute("aria-pressed", "false");
      pinnedBtn.classList.remove("is-pinned");
      pinnedBtn = null;
    }
    hideTooltip();
  }

  function render() {
    clearPinned();
    const profile = HUD_SCHEMATIC_PROFILES[activeRoute] || HUD_SCHEMATIC_PROFILES.root;
    const cp = profile.checkpoints[activeCp] || profile.checkpoints.cp1;

    if (metaEl) metaEl.textContent = profile.meta;
    if (statusEl) statusEl.textContent = profile.status;

    const usedTokens = cp.segments.reduce((sum, seg) => sum + seg.tokens, 0);
    const pct = (usedTokens / profile.capacity) * 100;

    if (capEl) {
      capEl.textContent = `${formatInt(profile.capacity)} window \u00b7 ${formatInt(usedTokens)} used (${pct.toFixed(1)}%) \u00b7 ${cp.burnVelocity}`;
    }
    if (packEl) {
      packEl.textContent = `${cp.rows} row${cp.rows === 1 ? "" : "s"} \u00b7 ${cp.inflationPct.toFixed(1)}% overhead`;
    }

    const cpButtons = Array.from(cpControls.querySelectorAll("button[data-cp]"));
    for (const btn of cpButtons) {
      const selected = btn.dataset.cp === activeCp;
      btn.setAttribute("aria-checked", String(selected));
      btn.classList.toggle("is-active", selected);
      btn.tabIndex = selected ? 0 : -1;
    }
    const initSegmented = getSiteHelper("initSegmented");
    if (initSegmented) initSegmented(cpControls);

    // Distribute each canonical segment index proportionally across active allocation rows
    const rowCapacity = profile.capacity / cp.rows;
    const grid = Array.from({ length: MAX_HUD_ROWS }, () => new Array(HUD_SLOT_COUNT).fill(0));
    const spanCount = new Array(HUD_SLOT_COUNT).fill(0);
    let currentRow = 0;
    let currentFill = 0;

    for (let s = 0; s < cp.segments.length && s < HUD_SLOT_COUNT; s += 1) {
      let remaining = cp.segments[s].tokens;
      while (remaining > 0 && currentRow < cp.rows) {
        const space = rowCapacity - currentFill;
        const take = Math.min(remaining, space > 0 ? space : remaining);
        if (take > 0) {
          grid[currentRow][s] += take;
          spanCount[s] += 1;
          currentFill += take;
          remaining -= take;
        }
        if (currentFill >= rowCapacity - 1 && currentRow < cp.rows - 1) {
          currentRow += 1;
          currentFill = 0;
        }
      }
    }

    const measuredWidth = rowNodes[0]?.rowDiv.clientWidth || 860;
    for (let r = 0; r < MAX_HUD_ROWS; r += 1) {
      const { rowDiv, slots } = rowNodes[r];
      const rowActive = r < cp.rows;
      rowDiv.dataset.empty = rowActive ? "false" : "true";
      rowDiv.style.opacity = rowActive ? "1" : "0.32";
      rowDiv.setAttribute("aria-hidden", rowActive ? "false" : "true");

      for (let s = 0; s < HUD_SLOT_COUNT; s += 1) {
        const btn = slots[s];
        const seg = cp.segments[s];
        const sliceTokens = rowActive ? grid[r][s] : 0;

        if (seg && sliceTokens > 0) {
          const rawPct = (sliceTokens / rowCapacity) * 100;
          const isClamped = (rawPct / 100) * measuredWidth < 2.2;
          const windowPct = ((sliceTokens / profile.capacity) * 100).toFixed(1);
          const usedPct = ((sliceTokens / usedTokens) * 100).toFixed(1);

          btn.style.backgroundColor = seg.color;
          btn.style.inlineSize = `${rawPct.toFixed(3)}%`;
          btn.style.flexBasis = `${rawPct.toFixed(3)}%`;
          btn.style.minInlineSize = "2px";
          btn.style.opacity = "1";
          btn.style.pointerEvents = "auto";
          btn.style.cursor = "pointer";
          btn.tabIndex = 0;
          btn.dataset.active = "true";
          btn.setAttribute("aria-hidden", "false");
          btn.setAttribute("aria-pressed", "false");
          btn.setAttribute(
            "aria-label",
            `${seg.label}, row ${r + 1}, ${formatInt(sliceTokens)} tokens, ${windowPct}% of window, ${seg.status}${isClamped ? ", clamped to 2 px floor" : ""}`
          );
          slotMeta.set(btn, {
            label: seg.label,
            sliceTokens,
            totalTokens: seg.tokens,
            isSplit: spanCount[s] > 1,
            windowPct,
            usedPct,
            rowNum: r + 1,
            status: seg.status,
            isClamped,
          });
        } else {
          btn.style.inlineSize = "0%";
          btn.style.flexBasis = "0%";
          btn.style.minInlineSize = "0px";
          btn.style.opacity = "0";
          btn.style.pointerEvents = "none";
          btn.style.cursor = "default";
          btn.tabIndex = -1;
          delete btn.dataset.active;
          btn.setAttribute("aria-hidden", "true");
          btn.removeAttribute("aria-pressed");
          btn.removeAttribute("aria-label");
          slotMeta.delete(btn);
        }
      }
    }

    if (legendEl) {
      legendEl.innerHTML = cp.segments
        .map(
          (seg, idx) =>
            `<button type="button" class="hud-ctx-legend-item" data-legend-seg="${idx}" aria-label="Inspect ${escapeHtml(seg.label)}: ${formatInt(seg.tokens)} tokens" title="${escapeHtml(seg.label)}: ${formatInt(seg.tokens)} tokens" style="border:0;background:transparent;padding:0;color:inherit;font:inherit;cursor:pointer;white-space:nowrap;">` +
            `<span class="hud-swatch" style="background-color:${seg.color};" aria-hidden="true"></span>` +
            `<span>${escapeHtml(seg.short || seg.label)} ${escapeHtml(formatCompactTokens(seg.tokens))}</span>` +
            `</button>`
        )
        .join("");
    }
  }

  rowsEl.addEventListener("pointerover", (ev) => {
    const btn = ev.target.closest("button.hud-ctx-seg[data-active='true']");
    if (!btn) return;
    showTooltipFor(btn, ev.clientX, ev.clientY);
  });

  rowsEl.addEventListener("pointermove", (ev) => {
    const btn = ev.target.closest("button.hud-ctx-seg[data-active='true']");
    if (!btn || !tooltipEl?.classList.contains("is-visible")) return;
    positionFloatingTooltip(tooltipEl, ev.clientX, ev.clientY);
  });

  rowsEl.addEventListener("pointerout", (ev) => {
    const btn = ev.target.closest("button.hud-ctx-seg");
    if (!btn) return;
    const related = ev.relatedTarget?.closest?.("button.hud-ctx-seg[data-active='true']");
    if (related) return;
    if (pinnedBtn) {
      showTooltipFor(pinnedBtn);
    } else {
      hideTooltip();
    }
  });

  rowsEl.addEventListener("focusin", (ev) => {
    const btn = ev.target.closest("button.hud-ctx-seg[data-active='true']");
    if (!btn) return;
    showTooltipFor(btn);
  });

  rowsEl.addEventListener("focusout", () => {
    if (pinnedBtn) {
      showTooltipFor(pinnedBtn);
    } else {
      hideTooltip();
    }
  });

  rowsEl.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button.hud-ctx-seg[data-active='true']");
    if (!btn) return;
    if (pinnedBtn === btn) {
      clearPinned();
      return;
    }
    if (pinnedBtn) {
      pinnedBtn.setAttribute("aria-pressed", "false");
      pinnedBtn.classList.remove("is-pinned");
    }
    pinnedBtn = btn;
    pinnedBtn.setAttribute("aria-pressed", "true");
    pinnedBtn.classList.add("is-pinned");
    showTooltipFor(pinnedBtn);
  });

  if (legendEl) {
    legendEl.addEventListener("click", (ev) => {
      const item = ev.target.closest("button[data-legend-seg]");
      if (!item) return;
      const targetSeg = rowsEl.querySelector(
        `button.hud-ctx-seg[data-seg-index="${item.dataset.legendSeg}"][data-active="true"]`
      );
      if (targetSeg) targetSeg.click();
    });
  }

  document.addEventListener("click", (ev) => {
    if (!pinnedBtn) return;
    if (ev.target.closest("#hud-ctx-rows") || ev.target.closest("#hud-ctx-legend")) return;
    clearPinned();
  });

  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && (pinnedBtn || tooltipEl?.classList.contains("is-visible"))) {
      clearPinned();
    }
  });

  routeSelect.addEventListener("change", () => {
    activeRoute = routeSelect.value;
    render();
  });

  cpControls.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-cp]");
    if (!btn) return;
    activeCp = btn.dataset.cp;
    render();
  });

  cpControls.addEventListener("keydown", (ev) => {
    const buttons = Array.from(cpControls.querySelectorAll("button[data-cp]"));
    const idx = buttons.indexOf(document.activeElement);
    if (idx < 0) return;
    let next = -1;
    if (ev.key === "ArrowRight" || ev.key === "ArrowDown") next = (idx + 1) % buttons.length;
    else if (ev.key === "ArrowLeft" || ev.key === "ArrowUp") next = (idx - 1 + buttons.length) % buttons.length;
    else if (ev.key === "Home") next = 0;
    else if (ev.key === "End") next = buttons.length - 1;
    if (next >= 0) {
      ev.preventDefault();
      activeCp = buttons[next].dataset.cp;
      render();
      buttons[next].focus();
    }
  });

  render();

  return {
    dismissTooltip: clearPinned,
    syncControls() {
      const initSegmented = getSiteHelper("initSegmented");
      if (initSegmented) initSegmented(cpControls);
    },
  };
}

function initHudViewSwitcher(hudController) {
  const controls = document.getElementById("hud-view-controls");
  const stackEl = document.getElementById("hud-view-stack");
  if (!controls || !stackEl) return;

  const tabs = Array.from(controls.querySelectorAll('[role="tab"]'));
  const panels = Array.from(stackEl.children).filter((el) => el.getAttribute("role") === "tabpanel");
  if (tabs.length === 0 || panels.length === 0) return;

  function applyPane(activePanel) {
    const sharedCrossfade = getSiteHelper("setCrossfadePane");
    if (sharedCrossfade) {
      sharedCrossfade(stackEl, activePanel);
    } else {
      for (const panel of panels) {
        const isTarget = panel === activePanel;
        panel.classList.toggle("is-active", isTarget);
        panel.dataset.paneActive = String(isTarget);
        panel.toggleAttribute("inert", !isTarget);
        if (isTarget) {
          panel.removeAttribute("aria-hidden");
        } else {
          panel.setAttribute("aria-hidden", "true");
        }
      }
    }
  }

  function selectTab(nextTab, { focus = false } = {}) {
    const targetId = nextTab.getAttribute("aria-controls");
    const activePanel = panels.find((panel) => panel.id === targetId);
    if (!activePanel) return;

    for (const tab of tabs) {
      const isSelected = tab === nextTab;
      tab.setAttribute("aria-selected", String(isSelected));
      tab.classList.toggle("is-active", isSelected);
      tab.tabIndex = isSelected ? 0 : -1;
    }

    applyPane(activePanel);
    if (hudController) {
      if (activePanel.id !== "hud-panel-inspector") {
        hudController.dismissTooltip();
      } else {
        hudController.syncControls();
      }
    }

    const initSegmented = getSiteHelper("initSegmented");
    if (initSegmented) initSegmented(controls);
    if (focus) nextTab.focus();
  }

  for (const tab of tabs) {
    tab.addEventListener("click", () => selectTab(tab));
    tab.addEventListener("keydown", (ev) => {
      const idx = tabs.indexOf(tab);
      let next = -1;
      if (ev.key === "ArrowRight") next = (idx + 1) % tabs.length;
      else if (ev.key === "ArrowLeft") next = (idx - 1 + tabs.length) % tabs.length;
      else if (ev.key === "Home") next = 0;
      else if (ev.key === "End") next = tabs.length - 1;
      if (next >= 0) {
        ev.preventDefault();
        selectTab(tabs[next], { focus: true });
      }
    });
  }

  const initialTab = tabs.find((t) => t.getAttribute("aria-selected") === "true") || tabs[0];
  selectTab(initialTab);
}

function initHudLightbox() {
  const dialog = document.getElementById("hud-lightbox");
  const imgEl = document.getElementById("hud-lightbox-img");
  const closeBtn = document.getElementById("hud-lightbox-close");
  const triggers = Array.from(document.querySelectorAll(".hud-capture-btn[data-lightbox-src]"));
  if (!dialog || !imgEl || triggers.length === 0) return;

  let lastTrigger = null;

  function closeLightbox() {
    if (typeof dialog.close === "function" && dialog.open) {
      dialog.close();
    } else if (dialog.hasAttribute("open")) {
      dialog.removeAttribute("open");
      if (lastTrigger && typeof lastTrigger.focus === "function") {
        lastTrigger.focus();
      }
    }
  }

  function openLightbox(trigger) {
    const src = trigger.getAttribute("data-lightbox-src");
    if (!src) return;
    lastTrigger = trigger;
    const thumbImg = trigger.querySelector("img");
    const w = thumbImg?.getAttribute("width");
    const h = thumbImg?.getAttribute("height");
    if (w && h) {
      imgEl.setAttribute("width", w);
      imgEl.setAttribute("height", h);
    } else {
      imgEl.removeAttribute("width");
      imgEl.removeAttribute("height");
    }
    imgEl.src = src;
    imgEl.alt = trigger.getAttribute("data-lightbox-alt") || "";
    if (typeof dialog.showModal === "function") {
      if (!dialog.open) dialog.showModal();
    } else {
      dialog.setAttribute("open", "");
    }
    if (closeBtn) closeBtn.focus();
  }

  for (const trigger of triggers) {
    trigger.addEventListener("click", () => openLightbox(trigger));
  }

  if (closeBtn) {
    closeBtn.addEventListener("click", closeLightbox);
  }

  dialog.addEventListener("click", (ev) => {
    if (ev.target === dialog) {
      closeLightbox();
    }
  });

  dialog.addEventListener("close", () => {
    if (lastTrigger && typeof lastTrigger.focus === "function") {
      lastTrigger.focus();
    }
  });
}

function initReCommandPalette() {
  const searchInput = document.getElementById("re-search-input");
  const catGroup = document.getElementById("re-category-group");
  const listEl = document.getElementById("re-palette-list");
  const cardEl = document.getElementById("re-selected-card");
  const tbodyEl = document.getElementById("re-commands-tbody");
  if (!tbodyEl || !cardEl) return;

  let activeCat = "all";
  let selectedName = "scan";

  function bindLocalCopy(container) {
    const bindCopy = getSiteHelper("bindCopyButtons");
    if (bindCopy) {
      bindCopy(container);
      return;
    }
    const btn = container.querySelector("[data-copy]");
    if (btn && navigator.clipboard) {
      btn.addEventListener("click", () => {
        const text = btn.getAttribute("data-copy") || "";
        const label = btn.querySelector("[data-copy-status]") || btn;
        navigator.clipboard
          .writeText(text)
          .then(() => {
            label.textContent = "Copied";
            btn.classList.add("is-copied");
            setTimeout(() => {
              label.textContent = "Copy";
              btn.classList.remove("is-copied");
            }, 1800);
          })
          .catch(() => {});
      });
    }
  }

  function renderSelected(cmd) {
    if (!cmd) {
      cardEl.innerHTML = "<p>No <code>agyis re</code> command matches your filter.</p>";
      return;
    }

    cardEl.innerHTML = `
      <div class="flex-row-between">
        <h3><code>agyis re ${escapeHtml(cmd.name)}</code></h3>
        <button type="button" class="copy-btn copy-btn-morph" data-copy="${escapeHtml(cmd.example)}" aria-label="Copy agyis re ${escapeHtml(cmd.name)} example">${COPY_BTN_ICONS}<span data-copy-status>Copy</span></button>
      </div>
      <p>${escapeHtml(cmd.purpose)}</p>
      <pre class="code-panel re-cmd-well"><code>$ ${escapeHtml(cmd.example)}
# ${escapeHtml(cmd.flags)}</code></pre>
    `;
    bindLocalCopy(cardEl);
  }

  function syncSelectionUi(name) {
    selectedName = name;
    if (listEl) {
      for (const btn of listEl.querySelectorAll("button[data-re-pick]")) {
        const isSel = btn.dataset.rePick === selectedName;
        btn.classList.toggle("is-active", isSel);
        btn.setAttribute("aria-pressed", String(isSel));
      }
    }
    for (const tr of tbodyEl.querySelectorAll("tr[data-re-row]")) {
      const isSel = tr.dataset.reRow === selectedName;
      tr.classList.toggle("is-selected", isSel);
      const selectBtn = tr.querySelector("button[data-re-select]");
      if (selectBtn) selectBtn.setAttribute("aria-pressed", String(isSel));
    }
    const match = RE_SUBCOMMANDS.find((c) => c.name === selectedName);
    if (match) renderSelected(match);
  }

  function render() {
    const q = (searchInput?.value || "").trim().toLowerCase();
    const filtered = RE_SUBCOMMANDS.filter((c) => {
      if (activeCat !== "all" && c.category !== activeCat) return false;
      if (!q) return true;
      return `${c.name} ${c.category} ${c.flags} ${c.purpose}`.toLowerCase().includes(q);
    });

    if (filtered.length > 0 && !filtered.some((c) => c.name === selectedName)) {
      selectedName = filtered[0].name;
    }

    const active = filtered.find((c) => c.name === selectedName) || filtered[0] || null;
    renderSelected(active);

    if (catGroup) {
      for (const btn of catGroup.querySelectorAll("button[data-re-cat]")) {
        const selected = btn.dataset.reCat === activeCat;
        btn.setAttribute("aria-pressed", String(selected));
        btn.classList.toggle("is-active", selected);
      }
    }

    if (listEl) {
      if (filtered.length === 0) {
        listEl.innerHTML = "";
      } else {
        listEl.innerHTML = filtered
          .map((c) => {
            const isSel = active ? c.name === active.name : false;
            return `<button type="button" class="re-cmd-select-btn${isSel ? " is-active" : ""}" data-re-pick="${escapeHtml(c.name)}" aria-pressed="${isSel ? "true" : "false"}" aria-label="Inspect agyis re ${escapeHtml(c.name)}">${escapeHtml(c.name)}</button>`;
          })
          .join("");
      }
    }

    if (filtered.length === 0) {
      tbodyEl.innerHTML = '<tr><td data-label="Subcommand" colspan="4">No matching commands.</td></tr>';
      return;
    }

    tbodyEl.innerHTML = filtered
      .map((c) => {
        const isSel = active ? c.name === active.name : false;
        return `
        <tr data-re-row="${escapeHtml(c.name)}" class="${isSel ? "is-selected" : ""}">
          <td data-label="Subcommand"><button type="button" class="re-cmd-select-btn" data-re-select="${escapeHtml(c.name)}" aria-pressed="${isSel ? "true" : "false"}"><code>agyis re ${escapeHtml(c.name)}</code></button></td>
          <td data-label="Category">${escapeHtml(c.category)}</td>
          <td data-label="Key flags"><code>${escapeHtml(c.flags)}</code></td>
          <td data-label="Purpose">${escapeHtml(c.purpose)}</td>
        </tr>`;
      })
      .join("");
  }

  if (listEl) {
    listEl.addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-re-pick]");
      if (!btn) return;
      syncSelectionUi(btn.dataset.rePick);
    });
  }

  tbodyEl.addEventListener("click", (ev) => {
    const row = ev.target.closest("tr[data-re-row]");
    if (!row) return;
    syncSelectionUi(row.dataset.reRow);
  });

  if (catGroup) {
    catGroup.addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-re-cat]");
      if (!btn) return;
      activeCat = btn.dataset.reCat;
      render();
    });
  }

  if (searchInput) searchInput.addEventListener("input", render);
  render();
}

function initObligationLedgerExplorer() {
  const detailsEl = document.getElementById("ledger-details");
  const groupControls = document.getElementById("ledger-group-controls");
  const buttonsEl = document.getElementById("ledger-key-buttons");
  const detailEl = document.getElementById("ledger-key-detail");
  if (!buttonsEl || !detailEl) return;

  let activeGroup = "all";
  let activeKey = OBLIGATION_SCHEMA_KEYS[0].key;

  function render() {
    const filtered =
      activeGroup === "all"
        ? OBLIGATION_SCHEMA_KEYS
        : OBLIGATION_SCHEMA_KEYS.filter((k) => k.group === activeGroup);

    if (filtered.length > 0 && !filtered.some((k) => k.key === activeKey)) {
      activeKey = filtered[0].key;
    }

    if (groupControls) {
      for (const btn of groupControls.querySelectorAll("button[data-ledger-cat]")) {
        const selected = btn.dataset.ledgerCat === activeGroup;
        btn.setAttribute("aria-pressed", String(selected));
        btn.classList.toggle("is-active", selected);
      }
    }

    buttonsEl.innerHTML = filtered
      .map((item) => {
        const isSelected = item.key === activeKey;
        return `<button type="button" class="key-selector-btn${isSelected ? " is-active" : ""}" aria-pressed="${isSelected ? "true" : "false"}" data-ledger-key="${escapeHtml(item.key)}">${escapeHtml(item.key)}</button>`;
      })
      .join("");

    const selected = filtered.find((k) => k.key === activeKey) || filtered[0];
    if (selected) {
      const indexNum = OBLIGATION_SCHEMA_KEYS.findIndex((k) => k.key === selected.key) + 1;
      detailEl.innerHTML = `
        <h3><code>${escapeHtml(selected.key)}</code> (${indexNum} of 18)</h3>
        <p>${escapeHtml(selected.desc)}</p>
        <pre class="code-panel"><code>Type:       ${escapeHtml(selected.type)}
Group:      ${escapeHtml(selected.group)}
Validation: ${escapeHtml(selected.constraint)}</code></pre>
      `;
    }
  }

  buttonsEl.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-ledger-key]");
    if (!btn) return;
    activeKey = btn.dataset.ledgerKey;
    render();
  });

  if (groupControls) {
    groupControls.addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-ledger-cat]");
      if (!btn) return;
      activeGroup = btn.dataset.ledgerCat;
      render();
    });
  }

  if (detailsEl) {
    detailsEl.addEventListener("toggle", () => {
      if (detailsEl.open) {
        const initSegmented = getSiteHelper("initSegmented");
        if (initSegmented) initSegmented(detailsEl);
      }
    });
  }

  render();
}

function initMiniCliTabs() {
  const root = document.getElementById("ops-mini-cli");
  const stackEl = document.getElementById("ops-mini-cli-body");
  const copyBtn = document.getElementById("ops-mini-cli-copy");
  if (!root || !stackEl || !copyBtn) return;

  const tabs = Array.from(root.querySelectorAll('[role="tab"]'));
  const panels = Array.from(stackEl.querySelectorAll('[role="tabpanel"]'));
  const tablist = root.querySelector('[role="tablist"]');
  if (tabs.length === 0 || panels.length === 0) return;

  function syncCopyFromPanel(panel) {
    const code = panel?.querySelector("code");
    if (code) {
      copyBtn.setAttribute("data-copy", (code.textContent || "").trim());
    }
  }

  function setActivePane(activePanel) {
    const sharedCrossfade = getSiteHelper("setCrossfadePane");
    if (sharedCrossfade) {
      sharedCrossfade(stackEl, activePanel);
    } else {
      for (const panel of panels) {
        const isTarget = panel === activePanel;
        panel.classList.toggle("is-active", isTarget);
        panel.setAttribute("aria-hidden", String(!isTarget));
        if (isTarget) {
          panel.removeAttribute("inert");
        } else {
          panel.setAttribute("inert", "");
        }
      }
    }
    for (const panel of panels) {
      if (panel === activePanel) {
        panel.tabIndex = 0;
      } else {
        panel.removeAttribute("tabindex");
      }
    }
  }

  function selectTab(nextTab, { focus = false } = {}) {
    const targetId = nextTab.getAttribute("aria-controls");
    const activePanel = panels.find((panel) => panel.id === targetId);
    if (!activePanel) return;

    for (const tab of tabs) {
      const isSelected = tab === nextTab;
      tab.setAttribute("aria-selected", String(isSelected));
      tab.tabIndex = isSelected ? 0 : -1;
    }
    setActivePane(activePanel);
    syncCopyFromPanel(activePanel);

    if (tablist) {
      const initSegmented = getSiteHelper("initSegmented");
      if (initSegmented) initSegmented(tablist);
    }
    if (focus) nextTab.focus();
  }

  for (const tab of tabs) {
    tab.addEventListener("click", () => selectTab(tab));
    tab.addEventListener("keydown", (ev) => {
      const idx = tabs.indexOf(tab);
      let next = -1;
      if (ev.key === "ArrowRight") next = (idx + 1) % tabs.length;
      else if (ev.key === "ArrowLeft") next = (idx - 1 + tabs.length) % tabs.length;
      else if (ev.key === "Home") next = 0;
      else if (ev.key === "End") next = tabs.length - 1;
      if (next >= 0) {
        ev.preventDefault();
        selectTab(tabs[next], { focus: true });
      }
    });
  }

  const initialTab = tabs.find((t) => t.getAttribute("aria-selected") === "true") || tabs[0];
  selectTab(initialTab);
}

function createAffGaugeController() {
  const gaugeEl = document.getElementById("aff-gauge");
  const arcEl = document.getElementById("aff-gauge-arc");
  let targetScore = 100;
  let drawn = false;

  if (arcEl) {
    arcEl.style.setProperty("--gauge-circ", AFF_GAUGE_CIRCUMFERENCE.toFixed(2));
  }

  function applyOffset(score) {
    if (!arcEl) return;
    const clamped = Math.max(0, Math.min(100, Number(score) || 0));
    if (clamped >= 99.95) {
      arcEl.style.removeProperty("stroke-dashoffset");
      return;
    }
    const offset = AFF_GAUGE_CIRCUMFERENCE * (1 - clamped / 100);
    arcEl.style.strokeDashoffset = offset.toFixed(2);
  }

  function draw() {
    if (!arcEl) return;
    drawn = true;
    arcEl.classList.add("is-drawn");
    applyOffset(targetScore);
  }

  if (gaugeEl && arcEl) {
    if (prefersInstantMotion() || typeof IntersectionObserver !== "function") {
      draw();
    } else {
      const observer = new IntersectionObserver(
        (entries) => {
          for (const entry of entries) {
            if (entry.isIntersecting) {
              draw();
              observer.disconnect();
              break;
            }
          }
        },
        { threshold: 0.25 }
      );
      observer.observe(gaugeEl);
    }
  }

  return {
    setScore(score) {
      targetScore = Number(score);
      if (drawn || arcEl?.classList.contains("is-drawn")) applyOffset(targetScore);
    },
  };
}

async function hydrateAffMetrics(gaugeController) {
  try {
    const overview = await fetchBundle("overview.json");
    const aff = overview?.workspace_inventory?.aff;
    if (!aff) return;

    const setText = (id, text) => {
      const el = document.getElementById(id);
      if (el) el.textContent = text;
    };
    const numericScore = Number(aff.score);
    const formattedScore = `${numericScore.toFixed(1)}/100`;
    const statusText = String(aff.status || "PASS");
    setText("hud-kpi-aff", formattedScore);
    setText("aff-score", formattedScore);
    setText("aff-status", statusText);
    setText("aff-files", formatInt(aff.scanned_files));
    setText("aff-assets", formatInt(aff.scanned_assets));
    setText("aff-defects", formatInt(aff.defects_count));

    const gaugeEl = document.getElementById("aff-gauge");
    if (gaugeEl) {
      gaugeEl.setAttribute(
        "aria-label",
        `Architectural fitness score ${numericScore.toFixed(1)} out of 100, ${statusText}`
      );
    }
    if (gaugeController) gaugeController.setScore(numericScore);
  } catch {
    // Verified static defaults remain intact
  }
}

async function hydrateReSubcommandsFromSurfaces() {
  try {
    const surfaces = await fetchBundle("surfaces.json");
    const remote = surfaces?.re_commands;
    if (!Array.isArray(remote) || remote.length === 0) return;

    const existingByName = new Map(RE_SUBCOMMANDS.map((c) => [c.name, c]));
    const hydrated = remote.map((entry) => {
      const fallback = existingByName.get(entry.name);
      return {
        name: entry.name,
        category: fallback?.category || entry.group || "analysis",
        flags: fallback?.flags || "--json",
        example: fallback?.example || `agyis re ${entry.name} --json`,
        purpose: entry.summary || fallback?.purpose || "",
      };
    });
    RE_SUBCOMMANDS.splice(0, RE_SUBCOMMANDS.length, ...hydrated);
    const kpiRe = document.getElementById("hud-kpi-re");
    if (kpiRe) kpiRe.textContent = String(hydrated.length);
  } catch {
    // Keep static fallback array intact if fetch fails offline.
  }
}

async function bootHudRePage() {
  const hudController = initHudSchematic();
  initHudViewSwitcher(hudController);
  initHudLightbox();
  await hydrateReSubcommandsFromSurfaces();
  initReCommandPalette();
  initObligationLedgerExplorer();
  initMiniCliTabs();
  const gaugeController = createAffGaugeController();
  hydrateAffMetrics(gaugeController);
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", bootHudRePage, { once: true });
} else {
  bootHudRePage();
}
