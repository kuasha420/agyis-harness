#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Focused hermetic JS/DOM unit tests for Fleet Board Live Soak UI Bugs #1-#4."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from tests.fleet.test_fleet_board_assets import BOARD_DIR, _MOCK_DOM_FACTORY_JS

_SOAK_UI_JS = r"""
const { createFleetBoardApp, fmtGpuShort, stripMdInline, fmtMemberTok } = require("./app.js");
const { createFleetBridge } = require("./bridge.js");
const { createShimmerText, updateShimmerText, LIVE_TOK_TIP } = require("./dom.js");
const { createHiveController, computeTelemetryBars } = require("./hive.js");

(async () => {
  const { byId, doc, win } = createBoardDom("?token=tok_soak_1");
  const bridge = createFleetBridge(win, doc, async () => ({ ok: true, status: 200, async json(){ return { unchanged: true }; } }));
  const app = createFleetBoardApp({ doc, win, bridge, autoPoll: false });

  // 1) Soak Bug #1: Single-element stationary shimmer (zero mask/track/::before, preserves API + attrs)
  const sh = createShimmerText(doc, "working", "task-desc");
  if (sh.children.length !== 0) throw new Error("Shimmer must be single-element with 0 children, got: " + sh.children.length);
  if (!sh.classList.contains("fb-shimmer") || !sh.classList.contains("task-desc")) throw new Error("Shimmer missing classes: " + sh.className);
  if (sh.getAttribute("data-shimmer") !== "0" || sh.classList.contains("is-active")) throw new Error("Initial shimmer must be inactive");
  if (sh.textContent !== "working") throw new Error("Initial shimmer text mismatch: " + sh.textContent);
  if (updateShimmerText(sh, "working", true) !== true) throw new Error("Activating shimmer must return true");
  if (sh.getAttribute("data-shimmer") !== "1" || !sh.classList.contains("is-active")) throw new Error("Active shimmer missing attrs");
  if (updateShimmerText(sh, "working", true) !== false) throw new Error("Unchanged shimmer update must short-circuit");
  updateShimmerText(sh, "Auditing yx leaf modules...", true);
  if (sh.textContent !== "Auditing yx leaf modules...") throw new Error("Updated shimmer text mismatch");
  updateShimmerText(sh, "", true);
  if (sh.getAttribute("data-shimmer") !== "0" || sh.classList.contains("is-active")) throw new Error("Empty shimmer must deactivate");

  // 2) Soak Bug #3: fmtGpuShort() condenses lspci dual-GPU strings to <=40 chars while keeping crisp names
  const laptopDual = "NVIDIA GA107M [GeForce RTX 3050 Mobile] + AMD Cezanne [Radeon Vega Series / Radeon Vega Mobile Series]";
  const shortDual = fmtGpuShort(laptopDual);
  if (shortDual !== "RTX 3050 Mobile + Radeon Vega" || shortDual.length > 40) {
    throw new Error("Dual-GPU fmtGpuShort mismatch: " + JSON.stringify(shortDual));
  }
  const amdDoubleBracket = "Advanced Micro Devices, Inc. [AMD/ATI] Navi 23 [Radeon RX 6600/6600 XT/6600M]";
  if (fmtGpuShort(amdDoubleBracket) !== "Radeon RX 6600/6600 XT/6600M") {
    throw new Error("AMD double-bracket fmtGpuShort mismatch: " + fmtGpuShort(amdDoubleBracket));
  }
  const deckGpu = "AMD VanGogh [AMD Custom GPU 0405]";
  if (fmtGpuShort(deckGpu) !== "AMD Custom GPU 0405") {
    throw new Error("Deck fmtGpuShort mismatch: " + fmtGpuShort(deckGpu));
  }
  if (fmtGpuShort("AMD Radeon 780M") !== "AMD Radeon 780M") {
    throw new Error("Plain GPU name unexpectedly modified");
  }
  const bars = computeTelemetryBars({ gpu: laptopDual, ram_used_mb: 6554, ram_total_mb: 15360, cpu_load: "0.72" });
  if (!bars[2].text.startsWith("RTX 3050")) throw new Error("Hive GPU bar did not condense dual-GPU: " + bars[2].text);

  // 3) Soak Bug #4: stripMdInline() removes headings, bold, inline code, links, strikethrough, preserves #seq & __init__
  const stripped = stripMdInline("### Gate 2\n@coordinator **Passed** `crates/yx/src/lib.rs` (#41) and ~~old~~ `__init__.py` [log](https://x.test)");
  if (stripped.includes("**") || stripped.includes("`") || stripped.includes("###") || stripped.includes("~~")) {
    throw new Error("stripMdInline left raw markdown: " + stripped);
  }
  if (!stripped.includes("Gate 2") || !stripped.includes("#41") || !stripped.includes("__init__.py") || !stripped.includes("crates/yx/src/lib.rs")) {
    throw new Error("stripMdInline lost essential tokens: " + stripped);
  }
  // ReDoS regression guard: 50KB adversarial bracket/link/star payloads must complete in <100ms
  for (const [label, evil] of [
    ["50k-[", "[".repeat(50000)],
    ["50k-[a](", "[a](".repeat(12500)],
    ["50k-stars", "**a*".repeat(12500)],
    ["50k-tilde", "~~a~".repeat(12500)],
  ]) {
    const t0 = Date.now();
    stripMdInline(evil);
    const dt = Date.now() - t0;
    if (dt >= 100) throw new Error(`stripMdInline ReDoS regression on ${label}: ${dt}ms`);
  }

  // 4) Soak Bug #2 UI companion: fmtMemberTok() returns live… only when working + steps > 0 + tokens == 0
  const liveTok = fmtMemberTok({ state: "working", steps: 7, tokens_used: 0 }, false);
  if (!liveTok.live || liveTok.text !== "live…" || liveTok.title !== LIVE_TOK_TIP) {
    throw new Error("Expected live… token info for active streaming worker: " + JSON.stringify(liveTok));
  }
  const countedTok = fmtMemberTok({ state: "working", steps: 7, tokens_used: 14500 }, false);
  if (countedTok.live || countedTok.text !== "14.5k tok" || countedTok.title !== "") {
    throw new Error("Non-zero working tokens must render normally: " + JSON.stringify(countedTok));
  }
  const zeroStepTok = fmtMemberTok({ state: "working", steps: 0, tokens_used: 0 }, false);
  if (zeroStepTok.live || zeroStepTok.text !== "0 tok") throw new Error("0-step worker must show 0 tok");
  const idleTok = fmtMemberTok({ state: "waiting", steps: 5, tokens_used: 0 }, false);
  if (idleTok.live || idleTok.text !== "0 tok") throw new Error("Waiting worker must show 0 tok");

  // Full integrated snapshot testing all 4 fixes across Members, Board (collapsed & expanded), and Hive
  const soakSnap = {
    etag: "etag-soak-1",
    fleet: { fleet_id: "flt-soak", title: "Live Soak UI", status: "active" },
    fleets: [{ fleet_id: "flt-soak", title: "Live Soak UI", status: "active" }],
    nodes: [
      { alias: "desktop", is_local: true, role: "anchor", ring: "ring1", reachable: true, gpu: amdDoubleBracket, ram_used_mb: 16384, ram_total_mb: 65536, cpu_load: "1.05" },
      { alias: "laptop", is_local: false, role: "worker", ring: "ring3", reachable: true, gpu: laptopDual, ram_used_mb: 6554, ram_total_mb: 15360, cpu_load: "0.72" },
      { alias: "steamdeck", is_local: false, role: "handheld", ring: "ring3", reachable: true, gpu: deckGpu, ram_used_mb: 4096, ram_total_mb: 16384, cpu_load: "0.45" },
    ],
    members: [
      { name: "pod-desktop-a", node_alias: "desktop", local: 1, role: "worker", ring: "ring1", state: "working", activity: "working", steps: 11, tokens_used: 0 },
      { name: "pod-desktop-imani", node_alias: "desktop", local: 1, role: "worker", ring: "ring1", state: "working", activity: "Auditing yx leaf modules in crates/yx/src/ast.rs", steps: 8, tokens_used: 18400 },
      { name: "pod-laptop-b", node_alias: "laptop", local: 0, role: "worker", ring: "ring3", state: "working", activity: "working", steps: 5, tokens_used: 0 },
      { name: "pod-deck-c", node_alias: "steamdeck", local: 0, role: "worker", ring: "ring3", state: "waiting", activity: "Idle", steps: 3, tokens_used: 0 },
    ],
    messages: [
      { seq: 41, agent: "pod-desktop-a", node_alias: "desktop", channel: "main", text: "### Leaf Audit\n**Summary**: fixed `crates/yx/src/lib.rs` with **@pod-laptop-b** and see #42 <img src=x onerror=alert(1)>" },
      { seq: 42, agent: "pod-laptop-b", node_alias: "laptop", channel: "main", text: "@pod-desktop-a **Verified** `cargo test` — all **42 checks** green (#41)" },
    ],
  };

  app.applySnapshot(soakSnap);

  // Verify Members tab: dual-GPU split into .host-hw (with full raw title) + .host-hw-meta, live… pill & tooltip, non-zero tok pill
  app.switchTab("members");
  const hostGroups = byId["members-list"].children;
  const lapGroup = hostGroups.find((g) => g.getAttribute("data-key") === "laptop");
  if (!lapGroup) throw new Error("Missing laptop host group");
  const lapHw = walk(lapGroup).find((n) => n.classList?.contains("host-hw"));
  const lapMeta = walk(lapGroup).find((n) => n.classList?.contains("host-hw-meta"));
  if (!lapHw || lapHw.textContent !== "RTX 3050 Mobile + Radeon Vega") throw new Error("Laptop host-hw text mismatch: " + lapHw?.textContent);
  if (lapHw.getAttribute("title") !== laptopDual) throw new Error("Laptop host-hw missing full raw GPU tooltip: " + lapHw.getAttribute("title"));
  if (!lapMeta || !lapMeta.textContent.includes("6.4/15G") || !lapMeta.textContent.includes("load 0.72")) {
    throw new Error("Laptop host-hw-meta missing RAM/load: " + lapMeta?.textContent);
  }
  const liveTokPills = walk(byId["members-list"]).filter((n) => n.getAttribute?.("data-tok-live") === "1");
  if (liveTokPills.length !== 2) throw new Error("Expected 2 live… token pills in Members, got: " + liveTokPills.length);
  for (const p of liveTokPills) {
    if (p.textContent !== "live…" || p.getAttribute("title") !== LIVE_TOK_TIP) throw new Error("Bad live… pill: " + p.textContent);
  }
  const allMemberPillsText = walk(byId["members-list"]).filter((n) => n.classList?.contains("pill")).map((n) => n.textContent);
  if (!allMemberPillsText.includes("18.4k tok") || !allMemberPillsText.includes("0 tok")) {
    throw new Error("Expected 18.4k tok (counted) and 0 tok (waiting) pills: " + JSON.stringify(allMemberPillsText));
  }

  // Verify Board tab: BOTH collapsed and expanded cards render <strong>, <code class="md-code">, @mention, #seq, zero raw ** or `, zero XSS
  app.switchTab("board");
  const card41 = byId["feed"].querySelector('[data-seq="41"]');
  const assertCard41Markdown = (phase) => {
    const body = walk(card41).find((n) => n.classList?.contains("msg-body"));
    const nodes = walk(body);
    if (!nodes.some((n) => n.tagName === "STRONG" && n.classList.contains("md-heading") && collectText(n).includes("Leaf Audit"))) {
      throw new Error(`[${phase}] Missing md-heading <strong> in #41`);
    }
    if (!nodes.some((n) => n.tagName === "STRONG" && collectText(n).includes("Summary"))) {
      throw new Error(`[${phase}] Missing bold <strong>Summary</strong> in #41`);
    }
    if (!nodes.some((n) => n.tagName === "CODE" && n.classList.contains("md-code") && n.textContent === "crates/yx/src/lib.rs")) {
      throw new Error(`[${phase}] Missing <code class="md-code"> in #41`);
    }
    if (!nodes.some((n) => n.classList?.contains("mention-chip") && n.textContent === "@pod-laptop-b")) {
      throw new Error(`[${phase}] Missing @pod-laptop-b mention inside bold in #41`);
    }
    if (!nodes.some((n) => n.classList?.contains("seq-pill") && n.getAttribute("data-seq-ref") === "42")) {
      throw new Error(`[${phase}] Missing #42 seq-pill in #41`);
    }
    if (nodes.some((n) => n.tagName === "IMG")) throw new Error(`[${phase}] XSS <img> injected in #41`);
    const txt = collectText(body);
    if (txt.includes("**") || txt.includes("`") || txt.includes("###")) {
      throw new Error(`[${phase}] Raw markdown leaked in #41 body: ${txt}`);
    }
  };
  assertCard41Markdown("collapsed");
  card41.dispatch("click");
  if (card41.classList.contains("is-collapsed")) throw new Error("Clicking #41 did not expand it");
  assertCard41Markdown("expanded");

  // Verify Hive tab: status pills omit redundant generic "working", show meaningful activity, lead cards show live… + <title>, bottom ticker strips markdown
  app.switchTab("graph");
  const stripChips = byId["hive-shimmer-strip"].children;
  const chipA = stripChips.find((c) => c.getAttribute("data-key") === "lead:pod-desktop-a");
  const chipImani = stripChips.find((c) => c.getAttribute("data-key") === "lead:pod-desktop-imani");
  if (!chipA || !chipImani) throw new Error("Missing Hive shimmer chips for working leads");
  const shimA = walk(chipA).find((n) => n.classList?.contains("fb-shimmer"));
  const shimImani = walk(chipImani).find((n) => n.classList?.contains("fb-shimmer"));
  if (!shimA || !shimA.classList.contains("hidden") || shimA.getAttribute("data-shimmer") !== "0") {
    throw new Error("Generic 'working' activity chip should hide redundant shimmer span");
  }
  if (!shimImani || shimImani.classList.contains("hidden") || shimImani.getAttribute("data-shimmer") !== "1" || !shimImani.textContent.includes("Auditing yx leaf modules")) {
    throw new Error("Meaningful activity chip did not render active shimmer text: " + shimImani?.textContent);
  }
  const hiveNodes = walk(byId["hive-svg"]);
  const liveLeadMetas = hiveNodes.filter((n) => n.classList?.contains("hive-lead-meta") && n.getAttribute("data-tok-live") === "1");
  if (liveLeadMetas.length !== 2) throw new Error("Expected 2 live… Hive lead metas, got: " + liveLeadMetas.length);
  if (!liveLeadMetas.every((n) => n.textContent.includes("live…"))) throw new Error("Hive live lead meta missing live…");
  const liveTitles = hiveNodes.filter((n) => n.tagName === "TITLE" && n.textContent === LIVE_TOK_TIP);
  if (liveTitles.length !== 2) throw new Error("Expected 2 SVG <title> tooltips on live Hive leads, got: " + liveTitles.length);
  const imaniLead = hiveNodes.find((n) => n.getAttribute?.("data-member") === "pod-desktop-imani");
  if (!collectText(imaniLead).includes("18.4k")) throw new Error("Counted Hive lead missing 18.4k tokens");
  const capText = collectText(byId["g-caption"]);
  if (capText.includes("**") || capText.includes("`")) throw new Error("Hive bottom ticker leaked raw markdown: " + capText);
  if (!capText.includes("Verified") || !capText.includes("cargo test")) throw new Error("Hive bottom ticker missing cleaned content: " + capText);

  // Also test Graph view bottom ticker uses stripMdInline
  app.setTopologyView("graph");
  const gCapText = collectText(byId["g-caption"]);
  if (gCapText.includes("**") || gCapText.includes("`") || !gCapText.includes("cargo test")) {
    throw new Error("Graph bottom ticker leaked raw markdown: " + gCapText);
  }

  app.destroy();
  bridge.destroy();
  console.log("SOAK_UI_OK");
})().catch((err) => { console.error(err); process.exit(1); });
"""


class TestFleetBoardSoakUi(unittest.TestCase):
    """Hermetic Node DOM tests for Live Soak Bugs #1-#4."""

    def test_soak_bugs_1_to_4_dom_contracts(self) -> None:
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required for Fleet Board JS unit tests")
        assert node_bin is not None
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "package.json").write_text('{"type":"commonjs"}\n', encoding="utf-8")
            for js_name in ("bridge.js", "dom.js", "hive.js", "graph.js", "raw.js", "app.js"):
                shutil.copy2(BOARD_DIR / js_name, td_path / js_name)
            script = td_path / "run_soak_ui.cjs"
            script.write_text(_MOCK_DOM_FACTORY_JS + "\n" + _SOAK_UI_JS, encoding="utf-8")
            proc = subprocess.run([node_bin, str(script)], capture_output=True, text=True, timeout=6.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("SOAK_UI_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
