// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Arafat Zahan (@kuasha420)
// Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
// Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

const CLAUDE_TOOL_FLOOR_TOKENS = 8883;
const GEMINI_DELTA_FLOOR_TOKENS = 2050;
const TTL_HARD_CLIFF_SECONDS = 300;
const RAW_SAMPLE_BYTES = 23840;

const state = {
  turn0Arch: "desktop",
  turn0Consolidated: false,
  turn0Segment: "tools",
  ttlGapSeconds: 150,
  calcModel: "sonnet",
  calcContextTokens: 140000,
  batchDeltaTokens: 450,
  compMode: "l3",
  hashMode: "native",
  activeRing: "ring3",
  ring4Subtab: "surface4a",
  ringScenario: "fleet_of_swarms",
};

const SEGMENT_META = {
  tools: {
    label: "Built-in Tools",
    short: "Tools",
    cls: "xray-seg--tools",
    swatch: "#b91032",
    note: "Largest fixed prefix block on Desktop (29.7% / 11,263 median tok). On 3P Claude 5.5, Anthropic/Vertex Breakpoint #1 isolates the exact 8,883-token built-in tool floor, surviving warm spawns, forks, and >300s evictions.",
  },
  skills: {
    label: "Skills Catalog",
    short: "Skills",
    cls: "xray-seg--skills",
    swatch: "#e11d48",
    note: "28.0% of Desktop fixed Turn-0 (10,732 median tok). Live v2.1.6 workspaces double-registered 35x2 Agyis skills (~1.5k-4.5k wasted tok/turn). v2.2 X-Ray removes duplicates (0 duplicates) and consolidates 35 -> 31 skills by merging micro-skills into opt-in packs.",
  },
  rules: {
    label: "Workspace & Global Rules",
    short: "Rules",
    cls: "xray-seg--rules",
    swatch: "#c2410c",
    note: "14.9% of Desktop fixed Turn-0 (4,787 median tok). Keeping AGENTS.md a lean map rather than a long lecture directly reduces every Turn-0 cold start and post-/compact T+1 re-prefill.",
  },
  system: {
    label: "System Core",
    short: "System",
    cls: "xray-seg--system",
    swatch: "#7c2d12",
    note: "Platform instructions, artifact protocol, messaging guidelines, and role scaffolding (3,500 median tok on Desktop; 5,578 on native swarm workers).",
  },
  mcp: {
    label: "MCP Schemas",
    short: "MCP",
    cls: "xray-seg--mcp",
    swatch: "#0f766e",
    note: "2,602 median tok on Desktop. Empirical corpus audit confirmed MCP eager-fallback >5,000 tok is 0 / 2,633 (0.0%) all-time (max 2,790 tok).",
  },
  subagents: {
    label: "Subagent Registry",
    short: "Subagents",
    cls: "xray-seg--subagents",
    swatch: "#4338ca",
    note: "3,014 median tok on Desktop and 2,802 on self subagents. Eliminating legacy custom agent definitions (agents: 0) keeps this block bounded and deterministic.",
  },
  plugins: {
    label: "Plugin Metadata",
    short: "Plugins",
    cls: "xray-seg--plugins",
    swatch: "#6d28d9",
    note: "1,609 median tok on Desktop top-level conversations. Verified strictly via agy plugin validate . --strict --json (0 findings).",
  },
  cid: {
    label: "<user_information> CID",
    short: "CID Break",
    cls: "xray-seg--cid",
    swatch: "#b45309",
    note: "Contains the unique Conversation ID UUID ahead of copied history. Every new child or forked thread diverges at byte 0 of this section, breaking downstream KV-prefix matching on both Gemini and Claude.",
  },
  history: {
    label: "Copied Parent History",
    short: "History (0% hit)",
    cls: "xray-seg--history",
    swatch: "#475569",
    note: "Because <user_information> with the new Conversation ID sits ahead of copied history, fork inherits 0/9 (0%) history on Gemini (gem-fork: 23,855 in / 0 cache) and 0% history on Claude (claude-fork: 21,402 in / 8,883 tool floor only).",
  },
};

const TURN0_ARCHETYPES = {
  desktop: {
    title: "Top-Level Desktop Root (n=51)",
    geminiMedian: 38236,
    claudeMedian: 51680,
    claudeCacheT0: 8883,
    geminiCacheT0: 0,
    skillSavingsRatio: 0.34,
    segments: [
      { id: "tools", gemini: 11263, claude: 15220, shareLabel: "29.7%" },
      { id: "skills", gemini: 10732, claude: 14510, shareLabel: "28.0%" },
      { id: "rules", gemini: 4787, claude: 6470, shareLabel: "14.9%" },
      { id: "system", gemini: 3500, claude: 4730, shareLabel: "9.6%" },
      { id: "subagents", gemini: 3014, claude: 4075, shareLabel: "7.5%" },
      { id: "mcp", gemini: 2602, claude: 3515, shareLabel: "6.5%" },
      { id: "plugins", gemini: 1609, claude: 2175, shareLabel: "3.8%" },
      { id: "cid", gemini: 729, claude: 985, shareLabel: "CID" },
    ],
  },
  self: {
    title: "self Subagent (n=508, 26.7% ctx)",
    geminiMedian: 33204,
    claudeMedian: 44880,
    claudeCacheT0: 8883,
    geminiCacheT0: 0,
    skillSavingsRatio: 0.34,
    segments: [
      { id: "tools", gemini: 9636, claude: 13020, shareLabel: "27.6%" },
      { id: "skills", gemini: 9066, claude: 12255, shareLabel: "28.7%" },
      { id: "rules", gemini: 4787, claude: 6470, shareLabel: "17.0%" },
      { id: "system", gemini: 3240, claude: 4380, shareLabel: "10.6%" },
      { id: "subagents", gemini: 2802, claude: 3785, shareLabel: "8.4%" },
      { id: "mcp", gemini: 2404, claude: 3250, shareLabel: "7.2%" },
      { id: "cid", gemini: 1269, claude: 1720, shareLabel: "CID" },
    ],
  },
  swarm: {
    title: "Native Swarm Worker (n=490)",
    geminiMedian: 18478,
    claudeMedian: 24281,
    claudeCacheT0: 8883,
    geminiCacheT0: 0,
    skillSavingsRatio: 0.28,
    segments: [
      { id: "tools", gemini: 7693, claude: 8883, shareLabel: "41.0%" },
      { id: "system", gemini: 5578, claude: 7940, shareLabel: "29.6%" },
      { id: "skills", gemini: 2979, claude: 4450, shareLabel: "17.9%" },
      { id: "rules", gemini: 1376, claude: 1960, shareLabel: "11.0%" },
      { id: "cid", gemini: 852, claude: 1048, shareLabel: "CID" },
    ],
  },
  fork: {
    title: "Forked Child Session (n=22, 0% history hit)",
    geminiMedian: 37586,
    claudeMedian: 51190,
    claudeCacheT0: 8883,
    geminiCacheT0: 0,
    skillSavingsRatio: 0.34,
    segments: [
      { id: "tools", gemini: 11280, claude: 8883, shareLabel: "Floor" },
      { id: "skills", gemini: 10732, claude: 12910, shareLabel: "Skills" },
      { id: "rules", gemini: 4824, claude: 5890, shareLabel: "Rules" },
      { id: "system", gemini: 4523, claude: 5620, shareLabel: "System" },
      { id: "cid", gemini: 827, claude: 1087, shareLabel: "CID!" },
      { id: "history", gemini: 18400, claude: 16800, shareLabel: "0% Hit" },
    ],
  },
};

const TTL_GEMINI_POINTS = [
  { t: 0, hit: 95.8, cold: 0.4, label: "0-10s (n=29,132)" },
  { t: 20, hit: 96.0, cold: 0.8, label: "10-30s (n=29,447)" },
  { t: 45, hit: 95.1, cold: 1.5, label: "30-60s (n=5,120)" },
  { t: 90, hit: 92.3, cold: 3.9, label: "1-2m (n=2,156)" },
  { t: 180, hit: 79.9, cold: 14.8, label: "2-4m (n=2,053)" },
  { t: 270, hit: 74.4, cold: 22.5, label: "4-5m (n=338)" },
  { t: 300, hit: 68.5, cold: 29.0, label: "300s boundary" },
  { t: 420, hit: 63.3, cold: 36.1, label: "5-10m (n=773, 55.1% survive)" },
  { t: 600, hit: 55.1, cold: 44.9, label: "10m survival tail" },
];

const TTL_CLAUDE_POINTS = [
  { t: 0, hit: 96.1, cold: 0.0, label: "0-10s (0/254 cold)" },
  { t: 20, hit: 96.8, cold: 0.0, label: "10-30s (0/101 cold)" },
  { t: 45, hit: 92.4, cold: 0.0, label: "30-60s (0/19 cold)" },
  { t: 90, hit: 94.6, cold: 0.0, label: "1-2m (0/17 cold)" },
  { t: 180, hit: 97.7, cold: 0.0, label: "2-4m (0/39 cold)" },
  { t: 288.6, hit: 97.98, cold: 0.0, label: "288.6s last warm (0/435 cold)" },
  { t: 300, hit: 96.5, cold: 0.0, label: "300.0s hard TTL wall" },
  { t: 301, hit: 4.0, cold: 100.0, label: ">300s: 18/18 hard eviction" },
  { t: 600, hit: 4.0, cold: 100.0, label: "5-10m: 8,883 tool floor only" },
];

const LIVE_TTL_MARKERS = [
  { t: 288.6, hit: 97.98, pool: "claude", tag: "288.6s 3P warm (97.98%)" },
  { t: 379.6, hit: 91.3, pool: "gemini", tag: "379.6s gem-warm (91.3%)" },
  { t: 391.2, hit: 89.0, pool: "gemini", tag: "391.2s gem-follow (89.0%)" },
  { t: 431.9, hit: 95.9, pool: "gemini", tag: "431.9s live Gem (95.9%)" },
  { t: 386.9, hit: 24.6, pool: "claude", tag: "386.9s claude-warm -> 8,883 floor" },
];

const CLAUDE_PRICING = {
  sonnet: {
    name: "Claude Sonnet 5.5",
    uncached: 2.0,
    write: 2.5,
    read: 0.1,
  },
  opus: {
    name: "Claude Opus 5.5",
    uncached: 4.0,
    write: 5.0,
    read: 0.2,
  },
};

const COMPACTOR_MODES = {
  raw: {
    name: "Raw read_file",
    bytes: RAW_SAMPLE_BYTES,
    savedPct: 0.0,
    latencyMs: 0.0,
    badge: "UNCOMPACTED BASELINE",
    badgeTone: "is-warn",
    guardNote: "In v2.1.6, every read_file <= 32 KB passed raw and un-deduplicated (72.08% of all 14d tool output).",
    escapeNote: "32.61% of reads (11,996 calls / 66.97 MB) re-read unchanged files.",
    preview: [
      "Showing lines 1-678 of 678",
      "# SPDX-License-Identifier: Apache-2.0",
      "\"\"\"Zero-Token Per-CID Read Ledger & Bounded Zlib Snapshot Ring Buffer.\"\"\"",
      "from dataclasses import dataclass",
      "import difflib, hashlib, json, os, sqlite3, zlib",
      "",
      "@dataclass(frozen=True)",
      "class ReadRequest:",
      "    raw_path: str",
      "    canonical_path: str",
      "    display_path: str",
      "    start_line: Optional[int]",
      "    end_line: Optional[int]",
      "    ...",
      "def _store_snapshot_and_evict(ledger, snaps_dir, entry_key, ...):",
      "    # ... 612 lines of full implementation streamed every read ...",
      "    # Total raw payload: 23,840 bytes (~5,960 tokens per read)",
    ].join("\n"),
  },
  l3: {
    name: "L3 AST Fold (>16KB unsliced)",
    bytes: 5436,
    savedPct: 77.2,
    latencyMs: 11.16,
    badge: "PURE STDLIB · UNSLICED >16KB",
    badgeTone: "is-pass",
    guardNote: "Explicit StartLine/EndLine slices pass raw up to 32 KB untouched; fails open on non-code or syntax errors.",
    escapeNote: "Python ast.parse + TS/JS/Rust/Go/C/C++ deterministic brace scanner with exact [Lstart-Lend] spans.",
    preview: [
      "[AGYIS:AST_FOLD path=harness/hooks/read_ledger.py lang=python lines=678 orig_chars=23840 tip=\"use read_file with StartLine/EndLine to inspect full bodies\"]",
      "[L19-L36] imports: dataclasses, difflib, hashlib, json, os, pathlib, sqlite3, zlib",
      "[L64-L78] @dataclass(frozen=True)",
      "  class ReadRequest:  # Normalized read_file target and line-slice metadata.",
      "[L81-L91] @dataclass(frozen=True)",
      "  class ReadEvaluation:  # Outcome of Layers 1 & 2 read-ledger evaluation.",
      "[L112-L161] def _resolve_conversation_db(conv_id: str, ...) -> Optional[Path]:",
      "[L370-L437] def _store_snapshot_and_evict(ledger, snaps_dir, entry_key, ...):",
      "[L457-L483] def _build_diff_stub(prev_text, raw_output, raw_bytes_len, ...) -> Optional[Tuple[str, int]]:",
      "[L486-L670] def evaluate_read(payload, *, raw_output, conv_id, step_idx, ...) -> ReadEvaluation:",
    ].join("\n"),
  },
  l2: {
    name: "L2 Unified Diff (<40%)",
    bytes: 382,
    savedPct: 98.4,
    latencyMs: 3.08,
    badge: "BOUNDED ZLIB RING BUFFER",
    badgeTone: "is-pass",
    guardNote: "Emits unified diff only when strictly <40% of raw size; capped at <=32 files and <=2 MiB per CID.",
    escapeNote: "Automatically updates snapshot ring buffer on edit so subsequent reads stay accurate.",
    preview: [
      "[AGYIS:READ_DIFF path=harness/hooks/read_ledger.py saved_bytes=23458]",
      "--- a/read_ledger.py",
      "+++ b/read_ledger.py",
      "@@ -571,6 +571,8 @@ def evaluate_read(",
      "     if eff_policy.dedup_enabled and existing_sha == content_sha:",
      "-        unchanged_since = int(existing.get(\"hydrated_step\") or 0)",
      "+        unchanged_since = max(0, int(existing.get(\"hydrated_step\") or 0))",
      "+        _touch_lru(ledger, req.entry_key)",
      "         return ReadEvaluation(action=\"dedup\", output=stub, ...)",
    ].join("\n"),
  },
  l1: {
    name: "L1 Unchanged Dedup Stub",
    bytes: 191,
    savedPct: 99.2,
    latencyMs: 1.31,
    badge: "ZERO RE-READ TAX · ~110B STUB",
    badgeTone: "is-pass",
    guardNote: "Matches (mtime_ns, size_bytes, sha256) within the active compaction checkpoint (step_type=23 invalidation).",
    escapeNote: "Escape hatch: a consecutive back-to-back re-read immediately force-hydrates full raw content.",
    preview: [
      "[AGYIS:READ_DEDUP path=harness/hooks/read_ledger.py lines=1-678 unchanged_since_step=14 tip=\"re-read again to force full content\"]",
      "",
      "# Saved: 23,649 bytes (-99.2%) in 1.31 ms ($0 LLM tokens)",
      "# Invalidates automatically after /compact (step_type=23 delta) or file mtime/sha256 change.",
    ].join("\n"),
  },
};

const COMPACTOR_TABLE_ROWS = [
  { id: "raw", label: "Raw baseline", trigger: "No compaction", saved: "0.00%", latency: "0.00 ms" },
  {
    id: "l3",
    label: "L3 AST Fold",
    trigger: "Unsliced >16 KB code files",
    saved: "-83.19%",
    latency: "10.62 ms",
  },
  {
    id: "l2",
    label: "L2 Unified Diff",
    trigger: "Changed file (<40% raw size)",
    saved: "-97.79%",
    latency: "2.66 ms",
  },
  {
    id: "l1",
    label: "L1 Dedup Stub",
    trigger: "Unchanged file in active checkpoint",
    saved: "-99.52%",
    latency: "1.19 ms",
  },
];

const HASH_MODES = {
  native: {
    desc: "Per-line hashes add an 8%-38% token tax to every read. v2.2 keeps native reads clean, runs syntax checks silently on pass, and exposes line hashes only when you opt in.",
    code: [
      "# Native edit_file (0 hash tax on reads; 0 tokens emitted on valid edits)",
      "read_file(\"harness/hooks/edit_guard.py\", StartLine=40, EndLine=68)",
      "-> Clean source lines (explicit slice passes raw up to 32 KB)",
      "",
      "# On target mismatch failure ONLY (queued one-shot via pending_advisories):",
      "[AGYIS:EDIT_HINT path=harness/hooks/edit_guard.py lines=L49-L55]",
      "49:     suffix = Path(path).suffix.lower()",
      "50:     if suffix == \".py\":",
      "51:         ast.parse(source, filename=path)",
      "52:     return None",
    ].join("\n"),
  },
  optin: {
    desc: "When working with weaker models or dense boilerplate where line-anchor verification helps, opt in explicitly via agyis code slice --hashes + agyis code patch backed by the lazy 22.66 ms warm SQLite+FTS5 index (.agyis/code_index.db).",
    code: [
      "$ agyis code slice harness/hooks/edit_guard.py 50 55 --hashes",
      "L50:a4f2|     if suffix == \".py\":",
      "L51:8c19|         ast.parse(source, filename=path)",
      "L52:e03b|     return None",
      "",
      "$ agyis code patch harness/hooks/edit_guard.py --spec '{\"line\":51,\"hash\":\"8c19\",\"replacement\":\"...\"}'",
      "PATCHED harness/hooks/edit_guard.py: 1 edit(s), 485 -> 485 lines",
    ].join("\n"),
  },
};

const RINGS_DATA = {
  ring1: {
    kicker: "Ring 1 · Inward",
    title: "One repo, parallel workers, $0 hooks",
    color: "#0e7c74",
    radius: 68,
    summary: "Splits work across local subagents and /swarm while keeping the main session lean and fast.",
    cli: "agyis cockpit route B\nagyis code outline <file>\nagyis audit prefix",
    specs: [
      { label: "Local Workers", text: "Run /swarm, invoke_subagent, and run_workflow with strict author/verifier separation." },
      { label: "Auto Model Routing", text: "Stops omitted subagent calls from burning xhigh quota by accident (48.8% down to 0.0%)." },
      { label: "22.66 ms Code Index", text: "agyis code indexes symbols, refs, and slices locally in pure Python + SQLite (22.66 ms warm lookup)." },
      { label: "Silent Efficiency", text: "3-layer read compactor, edit_guard syntax checks, and 0 hook-caused cache busts." },
    ],
  },
  ring2: {
    kicker: "Ring 2 · Workstation (Zero-SSH)",
    title: "Clean handoffs between local threads",
    color: "#e11d48",
    radius: 112,
    summary: "Hands off work to sibling conversations on the same machine with zero network or SSH coupling.",
    cli: "agyis crosstalk list\nagyis crosstalk handoff --new\nagyis checkpoint prep --note \"handoff\"",
    specs: [
      { label: "Strictly Single-Host", text: "Uses local ConversationService and SQLite FTS5 with no SSH transport." },
      { label: "Redacted Batons", text: "Passes D6-sanitized objectives, diffs, and test receipts instead of raw transcripts." },
      { label: "Fast Checkpoints", text: "Writes atomic .wakeup_<cid>.json so threads survive /compact cleanly." },
      { label: "Cross-Project View", text: "Inspect sibling workspace threads without leaking local secrets." },
    ],
  },
  ring3: {
    kicker: "Ring 3 · Flagship /fleet (LAN)",
    title: "One team across every machine you own",
    color: "#f59e0b",
    radius: 158,
    summary: "Connects your desktop, laptop, and GPU box behind a native Fleet Board sidecar, 9 fleet_* MCP tools, and 40 ms peer wakeups at $0 idle tokens.",
    cli: "/fleet\nagyis fleet onboard\nagyis fleet status\nagyis fleet dispatch <node> --mode auto --prompt \"<task>\"\nagyis fleet land <worker>",
    specs: [
      { label: "Native Board & 9 Tools", text: "Live Topology and hardware bars in the Aux Pane sidecar, paired with 1:1 CLI twins (fleet_add, fleet_init_session, fleet_kill, fleet_land, fleet_model, fleet_plan, fleet_post, fleet_read, fleet_status)." },
      { label: "Standalone Fleet Onboard", text: "agyis fleet onboard supports Linux, macOS Apple Silicon, and Windows 11 with zero knot-mesh required (fail-open LAN mDNS/Bonjour + SSH diagnostics)." },
      { label: "40 ms Peer Wakeup Relay", text: "Workers park at $0 idle tokens and wake peers directly without bothering the coordinator." },
      { label: "Local Custody (fleet_land)", text: "Authors edit in isolated remote worktrees. Branches land home for Gate 2 and GPG merge." },
    ],
  },
  ring4: {
    kicker: "Ring 4 · Cloud Burst (4A + 4B)",
    title: "Sandboxed cloud runs, local Gate 2 harvest",
    color: "#0e754a",
    radius: 204,
    summary: "Burst overflow work into App/Web Remote Agents (4A) or gemini-api sandboxes (4B). Cleanroom gates keep sensitive repos strictly local.",
    cli: "agyis onboard --remote-agent\nagyis fleet cloud-status\nagyis fleet dispatch --cloud --prompt \"<task>\"\nagyis fleet harvest <pr|job-id>",
    subtabs: {
      surface4a: {
        label: "4A Native App/Web",
        bullets: [
          { label: "24 KiB Bootstrap", text: "onboard --remote-agent sets up toolchains and the zero-dep agyis CLI inside fresh cloud VMs." },
          { label: "Headless Status", text: "Check active sessions with agyis fleet cloud-status (read-only, zero TUI)." },
          { label: "Hard Boundary", text: "Fresh VM per chat with no local stdio MCPs or host plugins." },
        ],
      },
      surface4b: {
        label: "4B gemini-api Sandbox",
        bullets: [
          { label: "Async Burst", text: "fleet dispatch --cloud runs background sandboxes tracked in local WAL jobs.db." },
          { label: "Token & Warm Fences", text: "Enforces max_total_tokens caps and reuses 7-day warm environments." },
          { label: "Sandbox Hooks", text: "Supports snake_case .agents/hooks.json and allowlisted network egress." },
        ],
      },
      harvest: {
        label: "Local Gate 2 Harvest",
        bullets: [
          { label: "Cleanroom Block", text: "Refuses cloud bursts for repos with tracked .dirtyroom/, telemetry DBs, or keys." },
          { label: "Zero Cloud Keys", text: "Sandboxes never hold GPG or production credentials and never auto-merge." },
          { label: "Home Verification", text: "fleet harvest pulls Draft PRs into a local worktree for Gate 2 checks and GPG merge." },
        ],
      },
    },
  },
};

const RING_SCENARIOS = {
  inward: {
    ring: "ring1",
    status: "PASS · Ring 1 Inward",
    tone: "is-pass",
    command: "agyis cockpit route B && agyis code impacted",
    transport: "Native /swarm with auto-routed worker models",
    gate: "3-layer read compactor active · Author != Verifier check",
  },
  crosstalk: {
    ring: "ring2",
    status: "PASS · Ring 2 Zero-SSH",
    tone: "is-pass",
    command: "agyis checkpoint prep --note \"92%\" && agyis crosstalk handoff --new",
    transport: "Local ConversationService with redacted handoff baton",
    gate: "Atomic .wakeup_<cid>.json saved · zero SSH coupling",
  },
  fleet_visible: {
    ring: "ring3",
    status: "PASS · Ring 3 Visible Auto",
    tone: "is-pass",
    command: "agyis fleet dispatch node-gpu --mode auto --prompt \"Run CUDA suite\"",
    transport: "SSH ControlMaster to remote agentapi (shows up on Mobile)",
    gate: "Quota gate checked before launch (<5% hard-blocks)",
  },
  fleet_fanout: {
    ring: "ring3",
    status: "PASS · Ring 3 Test Barrier",
    tone: "is-pass",
    command: "agyis fleet fanout --nodes node-a,node-b,node-c --tasks \"./agyis test\"",
    transport: "Headless agy -p stream-json tracked in local jobs.db",
    gate: "Quota gate PASS · single consolidated alert when done",
  },
  fleet_of_swarms: {
    ring: "ring3",
    status: "PASS · Ring 3 Nested /swarm & 40 ms Peer Relay",
    tone: "is-pass",
    command: "fleet_add(name=\"w1\", node=\"auto\", nested_swarm=True, workspace=\"share\") && fleet_land(worker=\"w1\")",
    transport: "Nested /swarm + 40 ms PeerWakeupRelay at $0 idle wakeup tokens",
    gate: "Isolated remote worktree -> local Gate 2 + GPG-signed merge",
  },
  cloud_4b: {
    ring: "ring4",
    subtab: "surface4b",
    status: "PASS · Ring 4B Cloud Burst",
    tone: "is-pass",
    command: "agyis fleet dispatch --cloud --prompt \"Doc-gardening PR\" --max-tokens 150000",
    transport: "gemini-api managed sandbox with 7-day warm snapshot -> Draft PR",
    gate: "Cleanroom gate PASS -> local fleet harvest + GPG merge",
  },
  dirtyroom_block: {
    ring: "ring4",
    subtab: "harvest",
    status: "BLOCKED · Cleanroom Gate",
    tone: "is-fail",
    command: "agyis onboard --remote-agent  # EXIT 1: cleanroom violation",
    transport: "Cloud upload blocked; route stays on local LAN hardware",
    gate: "Tracked .dirtyroom/ detected. Sensitive repos never leave your desk.",
  },
};

function escapeHtml(raw) {
  if (window.AgyisSite && typeof window.AgyisSite.escapeHtml === "function") {
    return window.AgyisSite.escapeHtml(raw);
  }
  return String(raw ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function fmtInt(value) {
  return new Intl.NumberFormat("en-US").format(Math.round(Number(value) || 0));
}

function fmtSeconds(sec) {
  const s = Math.max(0, Number(sec) || 0);
  const mins = Math.floor(s / 60);
  const rem = s - mins * 60;
  const remLabel = Number.isInteger(rem) ? String(rem).padStart(2, "0") : rem.toFixed(1).padStart(4, "0");
  return `${s.toFixed(s % 1 === 0 ? 0 : 1)} s (${mins}m ${remLabel}s)`;
}

function interpolateSeries(points, x) {
  if (x <= points[0].t) return points[0];
  for (let i = 1; i < points.length; i += 1) {
    const prev = points[i - 1];
    const curr = points[i];
    if (x <= curr.t) {
      const span = Math.max(0.0001, curr.t - prev.t);
      const frac = (x - prev.t) / span;
      return {
        t: x,
        hit: prev.hit + (curr.hit - prev.hit) * frac,
        cold: prev.cold + (curr.cold - prev.cold) * frac,
        label: curr.label,
      };
    }
  }
  return points[points.length - 1];
}

/* ==========================================================================
   Panel 1 Renderer: Turn-0 Byte-Prefix Map
   ========================================================================== */
function computeTurn0Track(arch, pool) {
  const segs = arch.segments.map((seg) => {
    let val = pool === "claude" ? seg.claude : seg.gemini;
    if (seg.id === "skills" && state.turn0Consolidated) {
      val = Math.round(val * (1 - arch.skillSavingsRatio));
    }
    return { id: seg.id, value: val, shareLabel: seg.shareLabel };
  });
  const total = segs.reduce((acc, s) => acc + s.value, 0);
  return { segs, total };
}

function renderTurn0Panel() {
  const arch = TURN0_ARCHETYPES[state.turn0Arch] || TURN0_ARCHETYPES.desktop;
  const gemTrack = computeTurn0Track(arch, "gemini");
  const claudeTrack = computeTurn0Track(arch, "claude");
  const baseGem = arch.segments.reduce((acc, s) => acc + s.gemini, 0);
  const savedGem = Math.max(0, baseGem - gemTrack.total);

  const toggleBtn = document.getElementById("turn0-consolidate-toggle");
  const toggleState = document.getElementById("turn0-consolidate-state");
  if (toggleBtn) toggleBtn.setAttribute("aria-pressed", String(state.turn0Consolidated));
  if (toggleState) {
    toggleState.textContent = state.turn0Consolidated ? "ON (v2.2 · -34% skills)" : "OFF (v2.1.6 · 35x2 dups)";
  }

  document.querySelectorAll("[data-turn0-arch]").forEach((btn) => {
    const active = btn.getAttribute("data-turn0-arch") === state.turn0Arch;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-pressed", String(active));
  });

  const pillsEl = document.getElementById("turn0-summary-pills");
  if (pillsEl) {
    const pills = [
      `<span class="xray-pill is-accent">Gemini: ${fmtInt(gemTrack.total)} tok</span>`,
      `<span class="xray-pill is-warn">Claude 5.5: ${fmtInt(claudeTrack.total)} tok (1.35-1.48x)</span>`,
      `<span class="xray-pill is-pass">Claude Floor: ${fmtInt(CLAUDE_TOOL_FLOOR_TOKENS)} tok</span>`,
    ];
    if (state.turn0Consolidated && savedGem > 0) {
      pills.push(`<span class="xray-pill is-pass">Saved: -${fmtInt(savedGem)} cold tok/turn</span>`);
    }
    pillsEl.innerHTML = pills.join("");
  }

  const tracksEl = document.getElementById("turn0-tracks");
  if (tracksEl) {
    const floorPct = Math.min(92, Math.max(8, (CLAUDE_TOOL_FLOOR_TOKENS / Math.max(1, claudeTrack.total)) * 100));
    const renderTrackHtml = (title, meta, track, isClaude) => {
      const segHtml = track.segs.map((seg) => {
        const metaObj = SEGMENT_META[seg.id] || { short: seg.id, cls: "xray-seg--other", label: seg.id };
        const pct = (seg.value / Math.max(1, track.total)) * 100;
        const selected = state.turn0Segment === seg.id ? " is-selected" : "";
        const innerLabel = pct >= 9 ? `${metaObj.short} ${pct.toFixed(0)}%` : "";
        return `<button type="button" class="xray-bar-seg ${metaObj.cls}${selected}" style="flex: ${seg.value} 1 0%" data-turn0-seg="${escapeHtml(seg.id)}" aria-label="${escapeHtml(metaObj.label)}: ${fmtInt(seg.value)} tokens (${pct.toFixed(1)}%)">${escapeHtml(innerLabel)}</button>`;
      }).join("");

      const floorHtml = isClaude
        ? `<div class="xray-floor-marker" style="inset-inline-start: ${floorPct.toFixed(1)}%">`
          + `<span class="xray-floor-label">Breakpoint #1: 8,883 tok tool floor</span>`
          + `<span class="xray-floor-line" aria-hidden="true"></span>`
          + `</div>`
        : "";

      return `<div class="xray-track-card">`
        + `<div class="xray-track-head">`
        + `<span class="xray-track-title">${escapeHtml(title)}</span>`
        + `<span class="xray-track-meta">${escapeHtml(meta)}</span>`
        + `</div>`
        + `<div class="xray-bar-shell">${floorHtml}<div class="xray-bar-track">${segHtml}</div></div>`
        + `</div>`;
    };

    tracksEl.innerHTML = [
      renderTrackHtml(
        `Gemini 4 · ${arch.title}`,
        `Total: ${fmtInt(gemTrack.total)} tok · Turn-0 cache hit: ${arch.geminiCacheT0}% (cold unless pre-CID matches)`,
        gemTrack,
        false,
      ),
      renderTrackHtml(
        `3P Claude 5.5 · ${arch.title}`,
        `Total: ${fmtInt(claudeTrack.total)} tok · Breakpoint #1 floor: ${fmtInt(arch.claudeCacheT0)} tok (${((arch.claudeCacheT0 / Math.max(1, claudeTrack.total)) * 100).toFixed(1)}% hit)`,
        claudeTrack,
        true,
      ),
    ].join("");

    tracksEl.querySelectorAll("[data-turn0-seg]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.turn0Segment = btn.getAttribute("data-turn0-seg") || "tools";
        renderTurn0Panel();
      });
    });
  }

  const legendEl = document.getElementById("turn0-legend");
  if (legendEl) {
    legendEl.innerHTML = arch.segments.map((seg) => {
      const m = SEGMENT_META[seg.id];
      const active = state.turn0Segment === seg.id ? " is-selected" : "";
      return `<button type="button" class="xray-legend-item${active}" data-turn0-legend="${escapeHtml(seg.id)}">`
        + `<span class="xray-legend-swatch" style="background:${m.swatch}" aria-hidden="true"></span>`
        + `<span>${escapeHtml(m.label)}</span>`
        + `</button>`;
    }).join("");

    legendEl.querySelectorAll("[data-turn0-legend]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.turn0Segment = btn.getAttribute("data-turn0-legend") || "tools";
        renderTurn0Panel();
      });
    });
  }

  const detailEl = document.getElementById("turn0-segment-detail");
  if (detailEl) {
    const activeSeg = arch.segments.find((s) => s.id === state.turn0Segment) || arch.segments[0];
    const m = SEGMENT_META[activeSeg.id] || SEGMENT_META.tools;
    const gemItem = gemTrack.segs.find((s) => s.id === activeSeg.id) || gemTrack.segs[0];
    const clItem = claudeTrack.segs.find((s) => s.id === activeSeg.id) || claudeTrack.segs[0];
    const gemPct = ((gemItem.value / Math.max(1, gemTrack.total)) * 100).toFixed(1);
    const clPct = ((clItem.value / Math.max(1, claudeTrack.total)) * 100).toFixed(1);

    detailEl.innerHTML = `<div class="regent-controls">`
      + `<h3>${escapeHtml(m.label)}</h3>`
      + `<span class="xray-pill is-accent">Gemini: ${fmtInt(gemItem.value)} tok (${gemPct}%)</span>`
      + `<span class="xray-pill is-warn">Claude: ${fmtInt(clItem.value)} tok (${clPct}%)</span>`
      + `</div>`
      + `<p>${escapeHtml(m.note)}</p>`
      + `<p class="mono-status">Skill consolidation status: ${state.turn0Consolidated ? "35 -> 31 skills active (0 duplicates; micro-skills merged into opt-in packs)." : "v2.1.6 baseline active (35x2 workspace/plugin duplicate skills costing ~1.5k-4.5k tok/turn)."}</p>`;
  }
}

/* ==========================================================================
   Panel 2 Renderer: 300s TTL Cliff Curve, 3P $ Calculator & 2,050 Floor
   ========================================================================== */
function buildTtlSvg(gapSec) {
  const width = 860;
  const height = 320;
  const pad = { top: 26, right: 28, bottom: 44, left: 58 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  const xPos = (t) => pad.left + (Math.max(0, Math.min(600, t)) / 600) * plotW;
  const yPos = (pct) => pad.top + ((100 - Math.max(0, Math.min(100, pct))) / 100) * plotH;

  const toPath = (pts) => pts.map((p, idx) => `${idx === 0 ? "M" : "L"}${xPos(p.t).toFixed(1)},${yPos(p.hit).toFixed(1)}`).join(" ");

  const yTicks = [0, 25, 50, 75, 100];
  const xTicks = [0, 60, 120, 180, 240, 300, 360, 420, 480, 540, 600];

  const gridLines = yTicks.map((y) => {
    const py = yPos(y).toFixed(1);
    return `<line x1="${pad.left}" y1="${py}" x2="${width - pad.right}" y2="${py}" stroke="var(--chart-grid)" stroke-width="1"/>`
      + `<text x="${pad.left - 10}" y="${Number(py) + 4}" text-anchor="end" fill="var(--chart-axis)" font-family="var(--font-mono)" font-size="11">${y}%</text>`;
  }).join("");

  const xAxisTicks = xTicks.map((t) => {
    const px = xPos(t).toFixed(1);
    const label = t === 300 ? "300s (5m)" : `${t}s`;
    const weight = t === 300 ? "700" : "400";
    const fill = t === 300 ? "var(--semantic-fail)" : "var(--chart-axis)";
    return `<line x1="${px}" y1="${pad.top}" x2="${px}" y2="${height - pad.bottom}" stroke="var(--chart-grid)" stroke-width="${t === 300 ? "0" : "1"}" stroke-dasharray="3 6"/>`
      + `<text x="${px}" y="${height - pad.bottom + 20}" text-anchor="middle" fill="${fill}" font-family="var(--font-mono)" font-size="11" font-weight="${weight}">${label}</text>`;
  }).join("");

  const cliffX = xPos(TTL_HARD_CLIFF_SECONDS).toFixed(1);
  const gemVal = interpolateSeries(TTL_GEMINI_POINTS, gapSec);
  const claudeVal = gapSec <= TTL_HARD_CLIFF_SECONDS
    ? interpolateSeries(TTL_CLAUDE_POINTS.slice(0, 7), gapSec)
    : { t: gapSec, hit: 4.0, cold: 100.0 };

  const scrubX = xPos(gapSec).toFixed(1);

  const markersHtml = LIVE_TTL_MARKERS.map((m) => {
    const cx = xPos(m.t).toFixed(1);
    const cy = yPos(m.hit).toFixed(1);
    const stroke = m.pool === "gemini" ? "var(--semantic-pass)" : "var(--accent-solid)";
    return `<g><circle cx="${cx}" cy="${cy}" r="4.5" fill="var(--chart-dot-fill)" stroke="${stroke}" stroke-width="2"><title>${escapeHtml(m.tag)}</title></circle></g>`;
  }).join("");

  const postCliffZone = `<rect x="${cliffX}" y="${pad.top}" width="${(width - pad.right - Number(cliffX)).toFixed(1)}" height="${plotH}" fill="var(--semantic-fail)" opacity="0.06"/>`;

  return [
    postCliffZone,
    gridLines,
    xAxisTicks,
    `<line x1="${cliffX}" y1="${pad.top}" x2="${cliffX}" y2="${height - pad.bottom}" stroke="var(--semantic-fail)" stroke-width="2" stroke-dasharray="6 4"/>`,
    `<text x="${Number(cliffX) + 8}" y="${pad.top + 14}" fill="var(--semantic-fail)" font-family="var(--font-mono)" font-size="11" font-weight="700">300s 3P HARD CLIFF (18/18 EVICTED)</text>`,
    `<text x="${xPos(420).toFixed(1)}" y="${yPos(96).toFixed(1)}" fill="var(--semantic-pass)" font-family="var(--font-mono)" font-size="10.5" font-weight="600">Live Gem replication: 379.6s-431.9s (89.0%-95.9%)</text>`,
    `<path d="${toPath(TTL_GEMINI_POINTS)}" fill="none" stroke="var(--semantic-pass)" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>`,
    `<path d="${toPath(TTL_CLAUDE_POINTS)}" fill="none" stroke="var(--accent-solid)" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>`,
    markersHtml,
    `<line x1="${scrubX}" y1="${pad.top}" x2="${scrubX}" y2="${height - pad.bottom}" stroke="var(--chart-ink)" stroke-width="1.5" stroke-dasharray="2 3"/>`,
    `<circle cx="${scrubX}" cy="${yPos(gemVal.hit).toFixed(1)}" r="6" fill="var(--semantic-pass)" stroke="var(--bg)" stroke-width="2"/>`,
    `<circle cx="${scrubX}" cy="${yPos(claudeVal.hit).toFixed(1)}" r="6" fill="var(--accent-solid)" stroke="var(--bg)" stroke-width="2"/>`,
    `<text x="${width - pad.right}" y="${height - 8}" text-anchor="end" fill="var(--chart-axis)" font-family="var(--font-mono)" font-size="11">Idle Gap (seconds) · Crimson = 3P Claude 5.5 · Emerald = Gemini 4</text>`,
  ].join("");
}

function renderTtlPanel() {
  const gap = state.ttlGapSeconds;
  const readoutEl = document.getElementById("ttl-gap-readout");
  if (readoutEl) readoutEl.textContent = fmtSeconds(gap);

  const svgEl = document.getElementById("ttl-curve-svg");
  if (svgEl) svgEl.innerHTML = buildTtlSvg(gap);

  const gemVal = interpolateSeries(TTL_GEMINI_POINTS, gap);
  const isClaudeCold = gap > TTL_HARD_CLIFF_SECONDS;
  const claudeVal = isClaudeCold
    ? { hit: 4.0, cold: 100.0 }
    : interpolateSeries(TTL_CLAUDE_POINTS.slice(0, 7), gap);

  const claudeHitEl = document.getElementById("ttl-claude-hit");
  const claudeBadgeEl = document.getElementById("ttl-claude-badge");
  const claudeNoteEl = document.getElementById("ttl-claude-note");
  if (claudeHitEl) {
    claudeHitEl.textContent = isClaudeCold ? "0%-4.0% (Tool Floor Only)" : `${claudeVal.hit.toFixed(1)}% hit`;
  }
  if (claudeBadgeEl) {
    claudeBadgeEl.className = `xray-pill ${isClaudeCold ? "is-fail" : "is-pass"}`;
    claudeBadgeEl.textContent = isClaudeCold ? "COLD · 18/18 EVICTED" : "WARM · 0/435 COLD";
  }
  if (claudeNoteEl) {
    claudeNoteEl.textContent = isClaudeCold
      ? "Past 300s: 18/18 (100%) hard eviction down to the 8,883-token built-in tool floor (or 0 cache). Entire conversation history rewrites at 1.25x Vertex write rate."
      : `Under 300s: 0/435 (0.0%) cold misses verified out to 288.6s (97.98% hit). Remaining TTL runway: ${Math.max(0, Math.round(TTL_HARD_CLIFF_SECONDS - gap))}s.`;
  }

  const gemHitEl = document.getElementById("ttl-gemini-hit");
  const gemBadgeEl = document.getElementById("ttl-gemini-badge");
  const gemNoteEl = document.getElementById("ttl-gemini-note");
  if (gemHitEl) gemHitEl.textContent = `${gemVal.hit.toFixed(1)}% hit (${gemVal.cold.toFixed(1)}% early cold)`;
  if (gemBadgeEl) {
    const tone = gap < 120 ? "is-pass" : gap <= 300 ? "is-warn" : "is-accent";
    gemBadgeEl.className = `xray-pill ${tone}`;
    gemBadgeEl.textContent = gap > 300 ? "55.1% SURVIVE >300s" : `${gemVal.cold.toFixed(1)}% EARLY EVICT`;
  }
  if (gemNoteEl) {
    gemNoteEl.textContent = gap > 300
      ? "Past 300s: 617/1,120 (55.1%) Gemini 4 calls stay warm (live swarm replication confirmed 89.0%-95.9% hit at 379.6s-431.9s)."
      : gap >= 240
        ? "4-5m bucket: 22.5% probabilistic early evictions (74.4% aggregate token hit across 338 calls)."
        : gap >= 120
          ? "2-4m bucket: 14.8% probabilistic early evictions (79.9% aggregate token hit across 2,053 calls)."
          : "Under 2m: 92.3%-96.0% hit rate with low early eviction (0.4%-3.9% cold).";
  }

  document.querySelectorAll("[data-ttl-preset]").forEach((btn) => {
    const target = Number(btn.getAttribute("data-ttl-preset"));
    btn.classList.toggle("is-active", Math.abs(target - gap) < 1.5);
  });

  renderCalculatorAndHud();
}

function renderCalculatorAndHud() {
  const pricing = CLAUDE_PRICING[state.calcModel] || CLAUDE_PRICING.sonnet;
  const ctx = state.calcContextTokens;
  const rewritable = Math.max(0, ctx - CLAUDE_TOOL_FLOOR_TOKENS);

  const warmCost = (ctx / 1_000_000) * pricing.read;
  const floorReadCost = (Math.min(ctx, CLAUDE_TOOL_FLOOR_TOKENS) / 1_000_000) * pricing.read;
  const rewriteCost = (rewritable * 0.91 / 1_000_000) * pricing.write
    + (rewritable * 0.09 / 1_000_000) * pricing.uncached
    + floorReadCost;
  const penalty = Math.max(0, rewriteCost - warmCost);
  const ultraPct = (rewriteCost / 25.0) * 100;
  const proPct = (rewriteCost / 2.5) * 100;

  const ctxReadout = document.getElementById("calc-ctx-readout");
  const warmEl = document.getElementById("calc-warm-cost");
  const coldEl = document.getElementById("calc-cold-cost");
  const penEl = document.getElementById("calc-penalty-cost");
  const poolEl = document.getElementById("calc-pool-share");
  const noteEl = document.getElementById("calc-pricing-note");

  if (ctxReadout) ctxReadout.textContent = `${fmtInt(ctx)} tokens`;
  if (warmEl) warmEl.textContent = `$${warmCost.toFixed(3)}`;
  if (coldEl) coldEl.textContent = `$${rewriteCost.toFixed(3)}`;
  if (penEl) penEl.textContent = `+$${penalty.toFixed(3)}`;
  if (poolEl) poolEl.textContent = `${ultraPct.toFixed(2)}% Ultra / ${proPct.toFixed(1)}% Pro`;
  if (noteEl) {
    noteEl.textContent = `${pricing.name}: $${pricing.uncached.toFixed(2)} uncached / $${pricing.write.toFixed(2)} (1.25x) write / $${pricing.read.toFixed(2)} read per 1M tok (~91% write share).`;
  }

  document.querySelectorAll("[data-calc-model]").forEach((btn) => {
    const active = btn.getAttribute("data-calc-model") === state.calcModel;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-pressed", String(active));
  });

  const hudPill = document.getElementById("ttl-hud-pill");
  if (hudPill) {
    const rem = Math.max(0, Math.round(TTL_HARD_CLIFF_SECONDS - state.ttlGapSeconds));
    if (state.ttlGapSeconds > TTL_HARD_CLIFF_SECONDS) {
      hudPill.className = "xray-hud-pill is-cold";
      hudPill.textContent = `3P CACHE COLD (+$${penalty.toFixed(2)} rewrite)`;
    } else if (rem <= 60) {
      const mm = String(Math.floor(rem / 60)).padStart(2, "0");
      const ss = String(rem % 60).padStart(2, "0");
      hudPill.className = "xray-hud-pill is-warn";
      hudPill.textContent = `3P CACHE ${mm}:${ss} EXPIRING`;
    } else {
      const mm = String(Math.floor(rem / 60)).padStart(2, "0");
      const ss = String(rem % 60).padStart(2, "0");
      hudPill.className = "xray-hud-pill";
      hudPill.textContent = `3P CACHE ${mm}:${ss} WARM`;
    }
  }
}

function renderBatchFloorVisualizer() {
  const delta = state.batchDeltaTokens;
  const microTurns = 4;
  const effectivePerMicroTurn = Math.max(GEMINI_DELTA_FLOOR_TOKENS, delta);
  const sequentialUncached = effectivePerMicroTurn * microTurns;
  const batchedDelta = delta * microTurns;
  const batchedUncached = Math.max(GEMINI_DELTA_FLOOR_TOKENS, batchedDelta);
  const wasteSaved = Math.max(0, sequentialUncached - batchedUncached);
  const savedPct = sequentialUncached > 0 ? (wasteSaved / sequentialUncached) * 100 : 0;
  const belowFloor = delta < GEMINI_DELTA_FLOOR_TOKENS;

  const deltaReadout = document.getElementById("batch-delta-readout");
  const statusPill = document.getElementById("batch-status-pill");
  const seqTokEl = document.getElementById("batch-seq-tokens");
  const parTokEl = document.getElementById("batch-par-tokens");
  const seqFillEl = document.getElementById("batch-seq-fill");
  const parFillEl = document.getElementById("batch-par-fill");
  const verdictEl = document.getElementById("batch-verdict-line");

  const maxBar = Math.max(sequentialUncached, batchedUncached, 1);
  if (deltaReadout) deltaReadout.textContent = `${fmtInt(delta)} tokens`;
  if (statusPill) {
    statusPill.className = `xray-pill ${belowFloor ? "is-fail" : "is-pass"}`;
    statusPill.textContent = belowFloor ? "FLOOR PENALTY ACTIVE (<2,050)" : "FULL CACHE ELIGIBLE (>=2,050)";
  }
  if (seqTokEl) {
    seqTokEl.textContent = `${fmtInt(sequentialUncached)} uncached tok (${microTurns} x ${fmtInt(effectivePerMicroTurn)})`;
  }
  if (parTokEl) {
    parTokEl.textContent = `${fmtInt(batchedUncached)} uncached tok (${batchedDelta >= GEMINI_DELTA_FLOOR_TOKENS ? "0 floor waste" : "floor padded"})`;
  }
  if (seqFillEl) seqFillEl.style.inlineSize = `${Math.max(8, (sequentialUncached / maxBar) * 100).toFixed(1)}%`;
  if (parFillEl) parFillEl.style.inlineSize = `${Math.max(8, (batchedUncached / maxBar) * 100).toFixed(1)}%`;
  if (verdictEl) {
    verdictEl.textContent = wasteSaved > 0
      ? `Batching eliminates ${fmtInt(wasteSaved)} redundant uncached tail tokens (-${savedPct.toFixed(1)}%) and curbs short_gap_swarm_message busts (57.45M tok in 14d).`
      : "Turn delta already clears Gemini 4's 2,050-token floor; each turn caches the full prior prefix without tail re-processing.";
  }

  document.querySelectorAll("[data-batch-preset]").forEach((btn) => {
    const val = Number(btn.getAttribute("data-batch-preset"));
    btn.classList.toggle("is-active", val === delta);
  });
}

/* ==========================================================================
   Panel 3 Renderer: 3-Layer Read Compactor Comparator
   ========================================================================== */
function renderCompactorPanel() {
  const mode = COMPACTOR_MODES[state.compMode] || COMPACTOR_MODES.l3;
  const remainPct = Math.max(1.5, (mode.bytes / RAW_SAMPLE_BYTES) * 100);

  const sizeEl = document.getElementById("comp-size-val");
  const savedEl = document.getElementById("comp-saved-val");
  const latEl = document.getElementById("comp-latency-val");
  const meterLabel = document.getElementById("comp-meter-label");
  const badgeEl = document.getElementById("comp-mode-badge");
  const fillEl = document.getElementById("comp-meter-fill");
  const codeEl = document.getElementById("comp-code-preview");
  const guardEl = document.getElementById("comp-guard-chip");
  const escapeEl = document.getElementById("comp-escape-chip");

  if (sizeEl) sizeEl.textContent = `${fmtInt(mode.bytes)} B`;
  if (savedEl) {
    savedEl.textContent = mode.savedPct > 0 ? `${mode.savedPct.toFixed(1)}% saved` : "0.0% baseline";
    savedEl.className = `xray-comp-metric-val ${mode.savedPct > 0 ? "is-pass" : ""}`;
  }
  if (latEl) latEl.textContent = `${mode.latencyMs.toFixed(2)} ms`;
  if (meterLabel) {
    meterLabel.textContent = state.compMode === "raw"
      ? `Raw read_file: 100% full payload (${fmtInt(mode.bytes)} B)`
      : `${mode.name}: ${remainPct.toFixed(1)}% of raw size (${mode.savedPct.toFixed(1)}% saved in ${mode.latencyMs.toFixed(2)} ms)`;
  }
  if (badgeEl) {
    badgeEl.className = `xray-pill ${mode.badgeTone}`;
    badgeEl.textContent = mode.badge;
  }
  if (fillEl) {
    fillEl.style.inlineSize = `${remainPct.toFixed(1)}%`;
    fillEl.classList.toggle("is-spill", state.compMode === "raw");
  }
  if (codeEl) codeEl.textContent = mode.preview;
  if (guardEl) guardEl.textContent = mode.guardNote;
  if (escapeEl) escapeEl.textContent = mode.escapeNote;

  document.querySelectorAll("[data-comp-mode]").forEach((btn) => {
    const active = btn.getAttribute("data-comp-mode") === state.compMode;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-pressed", String(active));
  });

  const tbody = document.getElementById("comp-layers-tbody");
  if (tbody) {
    tbody.innerHTML = COMPACTOR_TABLE_ROWS.map((row) => {
      const cls = row.id === state.compMode ? ' class="is-active"' : "";
      return `<tr${cls}>`
        + `<td><strong>${escapeHtml(row.label)}</strong></td>`
        + `<td>${escapeHtml(row.trigger)}</td>`
        + `<td class="tabular-num">${escapeHtml(row.saved)}</td>`
        + `<td class="tabular-num">${escapeHtml(row.latency)}</td>`
        + `</tr>`;
    }).join("");
  }

  const hashInfo = HASH_MODES[state.hashMode] || HASH_MODES.native;
  const hashDesc = document.getElementById("hash-mode-desc");
  const hashCode = document.getElementById("hash-code-preview");
  if (hashDesc) hashDesc.textContent = hashInfo.desc;
  if (hashCode) hashCode.textContent = hashInfo.code;

  document.querySelectorAll("[data-hash-mode]").forEach((btn) => {
    const active = btn.getAttribute("data-hash-mode") === state.hashMode;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
}

/* ==========================================================================
   Panel 4 Renderer: 4-Ring cockpit-director Fleet & Cloud Topology Explorer
   ========================================================================== */
function buildRingsSvg() {
  const cx = 230;
  const cy = 230;
  const order = ["ring4", "ring3", "ring2", "ring1"];
  const labels = {
    ring4: { y: 42, text: "RING 4 · CLOUD BURST (4A + 4B)" },
    ring3: { y: 88, text: "RING 3 · MULTI-NODE FLEET" },
    ring2: { y: 134, text: "RING 2 · WORKSTATION (0-SSH)" },
    ring1: { y: 180, text: "RING 1 · INWARD" },
  };

  const circlesHtml = order.map((id) => {
    const ring = RINGS_DATA[id];
    const active = state.activeRing === id;
    const fillOpacity = active ? "0.22" : "0.06";
    const strokeOpacity = active ? "0.95" : "0.42";
    const dash = id === "ring4" ? ' stroke-dasharray="6 4"' : "";
    const lbl = labels[id];
    return `<g data-svg-ring="${id}" class="xray-ring-group">`
      + `<circle class="xray-ring-circle${active ? " is-active" : ""}" cx="${cx}" cy="${cy}" r="${ring.radius}" fill="${ring.color}" fill-opacity="${fillOpacity}" stroke="${ring.color}" stroke-opacity="${strokeOpacity}" stroke-width="${active ? "3.2" : "1.8"}"${dash} tabindex="0" role="button" aria-label="Select ${escapeHtml(ring.kicker)}"/>`
      + `<text x="${cx}" y="${lbl.y}" text-anchor="middle" fill="${active ? "var(--chart-ink)" : "var(--chart-axis)"}" font-family="var(--font-mono)" font-size="10.5" font-weight="${active ? "700" : "600"}" pointer-events="none">${escapeHtml(lbl.text)}</text>`
      + `</g>`;
  }).join("");

  const hubHtml = `<circle cx="${cx}" cy="${cy}" r="34" fill="var(--console-bg)" stroke="var(--accent-solid)" stroke-width="2.5" pointer-events="none"/>`
    + `<text x="${cx}" y="${cy - 4}" text-anchor="middle" fill="var(--console-ink)" font-family="var(--font-mono)" font-size="10.5" font-weight="700" pointer-events="none">ROOT ATC</text>`
    + `<text x="${cx}" y="${cy + 11}" text-anchor="middle" fill="var(--console-accent)" font-family="var(--font-mono)" font-size="9" pointer-events="none">cockpit</text>`;

  const nodesHtml = [
    `<circle cx="385" cy="128" r="5" fill="#0e754a" pointer-events="none"/>`,
    `<text x="385" y="116" text-anchor="middle" fill="var(--chart-axis)" font-family="var(--font-mono)" font-size="9" pointer-events="none">4A/4B</text>`,
    `<circle cx="94" cy="322" r="5" fill="#f59e0b" pointer-events="none"/>`,
    `<text x="94" y="340" text-anchor="middle" fill="var(--chart-axis)" font-family="var(--font-mono)" font-size="9" pointer-events="none">SSH Mux</text>`,
    `<circle cx="352" cy="316" r="5" fill="#e11d48" pointer-events="none"/>`,
    `<text x="352" y="334" text-anchor="middle" fill="var(--chart-axis)" font-family="var(--font-mono)" font-size="9" pointer-events="none">Baton</text>`,
  ].join("");

  return circlesHtml + nodesHtml + hubHtml;
}

function renderRingsPanel() {
  const svgEl = document.getElementById("rings-topology-svg");
  if (svgEl) {
    svgEl.innerHTML = buildRingsSvg();
    svgEl.querySelectorAll("[data-svg-ring]").forEach((group) => {
      const id = group.getAttribute("data-svg-ring");
      const activate = () => {
        if (!id) return;
        state.activeRing = id;
        renderRingsPanel();
      };
      group.addEventListener("click", activate);
      group.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          activate();
        }
      });
    });
  }

  document.querySelectorAll("[data-ring-id]").forEach((btn) => {
    const active = btn.getAttribute("data-ring-id") === state.activeRing;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-selected", String(active));
  });

  const inspector = document.getElementById("ring-inspector");
  const ring = RINGS_DATA[state.activeRing] || RINGS_DATA.ring1;
  if (inspector) {
    let bodyHtml = "";
    if (state.activeRing === "ring4" && ring.subtabs) {
      const activeSub = ring.subtabs[state.ring4Subtab] || ring.subtabs.surface4a;
      const subTabsHtml = Object.entries(ring.subtabs).map(([key, item]) => {
        const isAct = key === state.ring4Subtab;
        return `<button type="button" class="regent-seg-btn${isAct ? " is-active" : ""}" data-ring4-sub="${escapeHtml(key)}" aria-pressed="${isAct}">${escapeHtml(item.label)}</button>`;
      }).join("");
      const bulletsHtml = activeSub.bullets.map((b) => (
        `<li><strong>${escapeHtml(b.label)}</strong><span>${escapeHtml(b.text)}</span></li>`
      )).join("");
      bodyHtml = `<div class="regent-segmented" role="group" aria-label="Ring 4 Cloud Burst sub-surfaces">${subTabsHtml}</div>`
        + `<ul class="xray-ring-spec-list">${bulletsHtml}</ul>`;
    } else {
      const listHtml = (ring.specs || []).map((s) => (
        `<li><strong>${escapeHtml(s.label)}</strong><span>${escapeHtml(s.text)}</span></li>`
      )).join("");
      bodyHtml = `<ul class="xray-ring-spec-list">${listHtml}</ul>`;
    }

    inspector.innerHTML = `<div class="regent-controls">`
      + `<span class="regent-eyebrow">${escapeHtml(ring.kicker)}</span>`
      + `</div>`
      + `<h3>${escapeHtml(ring.title)}</h3>`
      + `<p class="xray-panel-lead">${escapeHtml(ring.summary)}</p>`
      + bodyHtml
      + `<pre class="regent-code-panel"><code>${escapeHtml(ring.cli)}</code></pre>`;

    inspector.querySelectorAll("[data-ring4-sub]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.ring4Subtab = btn.getAttribute("data-ring4-sub") || "surface4a";
        renderRingsPanel();
      });
    });
  }

  renderRingScenario();
}

function renderRingScenario() {
  const sc = RING_SCENARIOS[state.ringScenario] || RING_SCENARIOS.inward;
  const outEl = document.getElementById("ring-scenario-output");
  if (outEl) {
    outEl.innerHTML = `<div class="regent-controls">`
      + `<span class="xray-pill ${escapeHtml(sc.tone)}">${escapeHtml(sc.status)}</span>`
      + `<span>Transport: ${escapeHtml(sc.transport)}</span>`
      + `</div>`
      + `<div><code>$ ${escapeHtml(sc.command)}</code></div>`
      + `<div class="mono-status">Gate: ${escapeHtml(sc.gate)}</div>`;
  }

  document.querySelectorAll("[data-ring-scenario]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.getAttribute("data-ring-scenario") === state.ringScenario);
  });
}

/* ==========================================================================
   Event Binding & Initialization
   ========================================================================== */
function bindXrayControls() {
  document.querySelectorAll("[data-turn0-arch]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.turn0Arch = btn.getAttribute("data-turn0-arch") || "desktop";
      const arch = TURN0_ARCHETYPES[state.turn0Arch];
      if (arch && !arch.segments.some((s) => s.id === state.turn0Segment)) {
        state.turn0Segment = arch.segments[0].id;
      }
      renderTurn0Panel();
    });
  });

  const consolidateBtn = document.getElementById("turn0-consolidate-toggle");
  if (consolidateBtn) {
    consolidateBtn.addEventListener("click", () => {
      state.turn0Consolidated = !state.turn0Consolidated;
      renderTurn0Panel();
    });
  }

  const gapSlider = document.getElementById("ttl-gap-slider");
  if (gapSlider) {
    gapSlider.addEventListener("input", () => {
      state.ttlGapSeconds = Number(gapSlider.value) || 0;
      renderTtlPanel();
    });
  }

  document.querySelectorAll("[data-ttl-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const val = Number(btn.getAttribute("data-ttl-preset")) || 0;
      state.ttlGapSeconds = val;
      if (gapSlider) gapSlider.value = String(Math.round(val));
      renderTtlPanel();
    });
  });

  document.querySelectorAll("[data-calc-model]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.calcModel = btn.getAttribute("data-calc-model") || "sonnet";
      renderCalculatorAndHud();
    });
  });

  const ctxSlider = document.getElementById("calc-ctx-slider");
  if (ctxSlider) {
    ctxSlider.addEventListener("input", () => {
      state.calcContextTokens = Number(ctxSlider.value) || 140000;
      renderCalculatorAndHud();
    });
  }

  const batchSlider = document.getElementById("batch-delta-slider");
  if (batchSlider) {
    batchSlider.addEventListener("input", () => {
      state.batchDeltaTokens = Number(batchSlider.value) || 450;
      renderBatchFloorVisualizer();
    });
  }

  document.querySelectorAll("[data-batch-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const val = Number(btn.getAttribute("data-batch-preset")) || 450;
      state.batchDeltaTokens = val;
      if (batchSlider) batchSlider.value = String(val);
      renderBatchFloorVisualizer();
    });
  });

  document.querySelectorAll("[data-comp-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.compMode = btn.getAttribute("data-comp-mode") || "l3";
      renderCompactorPanel();
    });
  });

  document.querySelectorAll("[data-hash-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.hashMode = btn.getAttribute("data-hash-mode") || "native";
      renderCompactorPanel();
    });
  });

  document.querySelectorAll("[data-ring-id]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activeRing = btn.getAttribute("data-ring-id") || "ring1";
      renderRingsPanel();
    });
  });

  document.querySelectorAll("[data-ring-scenario]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.getAttribute("data-ring-scenario") || "inward";
      state.ringScenario = key;
      const sc = RING_SCENARIOS[key];
      if (sc) {
        state.activeRing = sc.ring;
        if (sc.subtab) state.ring4Subtab = sc.subtab;
      }
      renderRingsPanel();
    });
  });

  if (typeof IntersectionObserver === "function") {
    const sections = ["panel-rings", "panel-compactor", "panel-turn0", "panel-ttl"]
      .map((id) => document.getElementById(id))
      .filter(Boolean);
    const navLinks = Array.from(document.querySelectorAll("[data-xray-nav]"));
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            const activeId = entry.target.id;
            navLinks.forEach((a) => {
              a.classList.toggle("is-current", a.getAttribute("data-xray-nav") === activeId);
            });
          }
        }
      },
      { rootMargin: "-25% 0px -60% 0px", threshold: 0.05 },
    );
    sections.forEach((el) => observer.observe(el));
  }
}

function initXrayParallax() {
  const stage = document.querySelector("[data-xray-parallax]");
  if (!stage) return;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const coarse = window.matchMedia("(pointer: coarse)").matches;
  if (reduced || coarse) return;

  let rafId = 0;
  let targetX = 0;
  let targetY = 0;

  const commit = () => {
    rafId = 0;
    stage.style.setProperty("--xray-px", targetX.toFixed(3));
    stage.style.setProperty("--xray-py", targetY.toFixed(3));
  };

  stage.addEventListener("pointermove", (event) => {
    const rect = stage.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    targetX = ((event.clientX - rect.left) / rect.width - 0.5) * 2;
    targetY = ((event.clientY - rect.top) / rect.height - 0.5) * 2;
    if (!rafId) rafId = requestAnimationFrame(commit);
  });

  stage.addEventListener("pointerleave", () => {
    targetX = 0;
    targetY = 0;
    if (!rafId) rafId = requestAnimationFrame(commit);
  });
}

async function hydrateXrayFromBundles() {
  const dataRoot = (document.body?.dataset?.dataRoot || "../data").replace(/\/$/, "");
  const loadJson = async (name) => {
    const res = await fetch(`${dataRoot}/${name}`, { headers: { Accept: "application/json" } });
    if (!res.ok) throw new Error(`HTTP ${res.status} loading ${name}`);
    return res.json();
  };

  try {
    const [xrayRes] = await Promise.allSettled([
      loadJson("xray.json"),
      loadJson("overview.json"),
      loadJson("surfaces.json"),
    ]);
    if (xrayRes.status !== "fulfilled" || !xrayRes.value) return;
    const xray = xrayRes.value;

    if (xray.turn0_archetypes && typeof xray.turn0_archetypes === "object") {
      for (const [key, arch] of Object.entries(xray.turn0_archetypes)) {
        if (!TURN0_ARCHETYPES[key] || !arch) continue;
        TURN0_ARCHETYPES[key] = {
          title: arch.title || TURN0_ARCHETYPES[key].title,
          geminiMedian: Number(arch.gemini_median ?? TURN0_ARCHETYPES[key].geminiMedian),
          claudeMedian: Number(arch.claude_median ?? TURN0_ARCHETYPES[key].claudeMedian),
          claudeCacheT0: Number(arch.claude_cache_t0 ?? TURN0_ARCHETYPES[key].claudeCacheT0),
          geminiCacheT0: Number(arch.gemini_cache_t0 ?? TURN0_ARCHETYPES[key].geminiCacheT0),
          skillSavingsRatio: Number(arch.skill_savings_ratio ?? TURN0_ARCHETYPES[key].skillSavingsRatio),
          segments: Array.isArray(arch.segments)
            ? arch.segments.map((s) => ({
                id: s.id,
                gemini: Number(s.gemini),
                claude: Number(s.claude),
                shareLabel: s.share_label || s.shareLabel || "",
              }))
            : TURN0_ARCHETYPES[key].segments,
        };
      }
    }

    if (xray.ttl_curves) {
      if (Array.isArray(xray.ttl_curves.gemini)) {
        TTL_GEMINI_POINTS.splice(0, TTL_GEMINI_POINTS.length, ...xray.ttl_curves.gemini);
      }
      if (Array.isArray(xray.ttl_curves.claude)) {
        TTL_CLAUDE_POINTS.splice(0, TTL_CLAUDE_POINTS.length, ...xray.ttl_curves.claude);
      }
      if (Array.isArray(xray.ttl_curves.live_markers)) {
        LIVE_TTL_MARKERS.splice(0, LIVE_TTL_MARKERS.length, ...xray.ttl_curves.live_markers);
      }
    }

    if (xray.claude_pricing && typeof xray.claude_pricing === "object") {
      Object.assign(CLAUDE_PRICING, xray.claude_pricing);
    }

    if (Array.isArray(xray.compactor_benchmarks?.layers)) {
      const rows = xray.compactor_benchmarks.layers.map((layer) => ({
        id: layer.id,
        label: layer.label,
        trigger: layer.trigger,
        saved: layer.id === "raw" ? "0.00%" : `-${Number(layer.saved_pct).toFixed(2)}%`,
        latency: `${Number(layer.latency_ms).toFixed(2)} ms`,
      }));
      COMPACTOR_TABLE_ROWS.splice(0, COMPACTOR_TABLE_ROWS.length, ...rows);
      for (const layer of xray.compactor_benchmarks.layers) {
        if (COMPACTOR_MODES[layer.id] && layer.id !== "raw") {
          COMPACTOR_MODES[layer.id].savedPct = Number(layer.saved_pct);
          COMPACTOR_MODES[layer.id].latencyMs = Number(layer.latency_ms);
        }
      }
    }

    if (Array.isArray(xray.rings)) {
      for (const ring of xray.rings) {
        if (!RINGS_DATA[ring.id]) continue;
        RINGS_DATA[ring.id].kicker = ring.kicker || RINGS_DATA[ring.id].kicker;
        RINGS_DATA[ring.id].title = ring.title || RINGS_DATA[ring.id].title;
        RINGS_DATA[ring.id].summary = ring.summary || RINGS_DATA[ring.id].summary;
        if (ring.cli) RINGS_DATA[ring.id].cli = ring.cli;
      }
    }

    renderTurn0Panel();
    renderTtlPanel();
    renderBatchFloorVisualizer();
    renderCompactorPanel();
    renderRingsPanel();
  } catch {
    // Keep static fallback constants intact if fetch fails offline.
  }
}

function initXrayPage() {
  initXrayParallax();
  bindXrayControls();
  renderTurn0Panel();
  renderTtlPanel();
  renderBatchFloorVisualizer();
  renderCompactorPanel();
  renderRingsPanel();
  void hydrateXrayFromBundles();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initXrayPage);
} else {
  initXrayPage();
}
