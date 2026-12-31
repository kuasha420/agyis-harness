#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Hermetic asset, syntax, CSP, XSS, Hive, SSE, and keyed DOM tests for Fleet Board UI."""

from __future__ import annotations

import importlib.resources
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BOARD_DIR = REPO_ROOT / "harness" / "fleet" / "assets" / "board"
GUI_ASSETS_DIR = REPO_ROOT / "harness" / "gui" / "assets"

_EXTERNAL_URL_RE = re.compile(r"https?://", re.IGNORECASE)
_PERSONAL_PATH_RE = re.compile(r"/(?:home|Users)/[A-Za-z0-9_.-]+/")
_BANNED_HEX_RE = re.compile(
    r"#(?:18181b|121214|141416|202023|27272a|3f3f46|71717a|a1a1aa|f4f4f5|fbbf24|eab308|f59e0b|ef4444|38bdf8|22c55e)\b",
    re.IGNORECASE,
)
_TYPE_MODULE_RE = re.compile(r'type\s*=\s*["\']module["\']', re.IGNORECASE)
_CSP_META_RE = re.compile(
    r"""<meta\s+http-equiv=(["'])Content-Security-Policy\1\s+content=(["'])(.*?)\2""",
    re.IGNORECASE,
)
_ESM_LINE_RE = re.compile(r"^\s*(?:import|export)\b", re.MULTILINE)
_ESM_INLINE_RE = re.compile(
    r"(?:^|[;\n])\s*(?:import\s+(?:[\w*{}\s,]+\s+from\s+)?['\"]|export\s+(?:default\b|function\b|async\s+function\b|const\b|let\b|var\b|class\b|\{|\*))",
    re.MULTILINE,
)

_MOCK_DOM_FACTORY_JS = r"""
const SVG_NS = "http://www.w3.org/2000/svg";
function mkClassList(init = "", onChange = null) {
  const s = new Set(String(init).split(/\s+/).filter(Boolean));
  const sync = () => { if (onChange) onChange([...s].join(" ")); };
  return {
    add(...cs){ cs.forEach((c) => { if (c) s.add(c); }); sync(); },
    remove(...cs){ cs.forEach((c) => s.delete(c)); sync(); },
    contains(c){ return s.has(c); },
    toggle(c, f){ if (f === undefined) { s.has(c) ? s.delete(c) : s.add(c); } else if (f) s.add(c); else s.delete(c); sync(); },
    _replace(str){ s.clear(); String(str || "").split(/\s+/).filter(Boolean).forEach((c) => s.add(c)); },
    toString(){ return [...s].join(" "); },
  };
}
function mkNode(tag, id = "", ns = null) {
  const isSvg = ns === SVG_NS || String(tag).toLowerCase() === "svg";
  const attrs = {}, listeners = {}, styleProps = {};
  const classList = mkClassList("", (str) => { attrs["class"] = str; });
  const node = {
    nodeType: 1, tagName: String(tag).toUpperCase(), namespaceURI: isSvg ? SVG_NS : "http://www.w3.org/1999/xhtml",
    id, textContent: "", value: "", checked: false,
    disabled: false, src: "", alt: "", selected: false, max: "0", scrollTop: 0, scrollHeight: 100, clientHeight: 100,
    dataset: {}, children: [], _beginCalls: 0,
    style: {
      position: "", opacity: "", transform: "", clipPath: "", left: "", colorScheme: "",
      setProperty(k, v){ styleProps[k] = v; },
      getPropertyValue(k){ return styleProps[k] || ""; },
      _props: styleProps,
    },
    classList,
    get firstChild(){ return this.children[0] || null; },
    appendChild(c){
      const idx = this.children.indexOf(c);
      if (idx >= 0) this.children.splice(idx, 1);
      this.children.push(c); c.parentNode = this; return c;
    },
    insertBefore(c, ref){
      const idx = this.children.indexOf(c);
      if (idx >= 0) this.children.splice(idx, 1);
      const rIdx = ref ? this.children.indexOf(ref) : -1;
      if (rIdx >= 0) this.children.splice(rIdx, 0, c);
      else this.children.push(c);
      c.parentNode = this; return c;
    },
    removeChild(c){ const i = this.children.indexOf(c); if (i >= 0) { this.children.splice(i, 1); c.parentNode = null; } return c; },
    setAttribute(k, v){
      const s = String(v);
      attrs[k] = s;
      if (k === "class") classList._replace(s);
    },
    getAttribute(k){ return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
    removeAttribute(k){
      delete attrs[k];
      if (k === "class") classList._replace("");
    },
    addEventListener(ev, fn){ (listeners[ev] ||= []).push(fn); },
    removeEventListener(ev, fn){ listeners[ev] = (listeners[ev] || []).filter((f) => f !== fn); },
    dispatch(ev, payload = {}){ for (const fn of (listeners[ev] || []).slice()) fn({ preventDefault(){}, stopPropagation(){}, target: node, ...payload }); },
    querySelector(sel){
      const m = sel.match(/^\[([^=]+)="([^"]+)"\]$/);
      if (!m) return null;
      return walk(node).find((x) => x.getAttribute && x.getAttribute(m[1]) === m[2]) || null;
    },
    beginElement(){ node._beginCalls += 1; },
    getBoundingClientRect(){ return { top: node._rectTop ?? 0, bottom: (node._rectTop ?? 0) + 40 }; },
    scrollIntoView(){ node._scrolled = true; },
  };
  if (isSvg) {
    Object.defineProperty(node, "className", {
      enumerable: true,
      get(){ return { get baseVal(){ return classList.toString(); }, get animVal(){ return classList.toString(); } }; },
      set(){ throw new TypeError("Cannot set property className of #<SVGElement> which has only a getter"); },
    });
  } else {
    Object.defineProperty(node, "className", {
      enumerable: true,
      get(){ return classList.toString(); },
      set(v){ const s = String(v || ""); attrs["class"] = s; classList._replace(s); },
    });
  }
  return node;
}
function walk(n, out = []) {
  out.push(n);
  for (const c of n.children || []) walk(c, out);
  return out;
}
function collectText(n) {
  return walk(n).map((x) => x.textContent || "").join(" ");
}
function createBoardDom(search = "?token=tok_xyz_99&conversationId=cid-coord-1") {
  const byId = {};
  const ids = [
    "loading","empty-state","board","fleet-select","live-pill","live-label","scope-pill","quota-pill","nodes-pill","theme-toggle","open-external",
    "workspace-strip","workspace-label","workspace-clear","tab-badge-overview","tab-count-board","tab-count-members",
    "tab-overview","tab-board","tab-members","tab-graph","tab-raw",
    "ov-alerts","ov-goal","ov-threads","ov-harvests","ov-shots",
    "f-search","f-expand-msgs","f-follow","channel-pills","feed","btn-jump-latest",
    "composer","composer-channel","composer-input","composer-send","composer-status",
    "m-summary","m-hide-killed","members-list",
    "view-hive","view-graph","hive-zoom-controls","h-zoom-out","h-zoom-pct","h-zoom-in","h-zoom-fit","h-unfocus",
    "hive-shimmer-strip","hive-stage","hive-viewport","hive-svg","graph-stage",
    "fleet-graph","g-slider","g-step-start","g-step-back","g-play","g-step-fwd","g-live","g-pace","g-speed",
    "g-expand-all","g-hide-killed","g-replay-label","g-caption",
    "raw-search","raw-matches","raw-diff-only","raw-diff-badge","raw-pin","raw-sections","raw-expand","raw-collapse","raw-meta","raw-copy","raw-copy-full","raw-json",
    "inspector-drawer","insp-title","insp-badges","insp-close","insp-meta","insp-shimmer","insp-actions",
    "insp-subworkers","insp-feed","insp-shots","insp-steer-form","insp-steer-target","insp-steer-input",
    "insp-steer-dryrun","insp-steer-send","insp-steer-status",
    "lightbox","lightbox-img","lightbox-caption","lightbox-seq","lightbox-close","lb-prev","lb-next",
    "lb-compare-btn","lb-compare-stage","lb-compare-before","lb-compare-after","lb-compare-line","lb-compare-range","lb-strip",
    "toast","qs-copy-slash","qs-copy-cli","empty-retry"
  ];
  for (const id of ids) byId[id] = mkNode((id === "fleet-graph" || id === "hive-svg") ? "svg" : "div", id, (id === "fleet-graph" || id === "hive-svg") ? SVG_NS : null);
  for (const hid of ["empty-state","board","graph-stage","inspector-drawer","lightbox","lb-compare-stage","toast"]) {
    byId[hid].className = hid + " hidden";
  }
  byId["loading"].className = "loading";
  byId["lb-compare-range"].value = "50";
  byId["g-speed"].value = "1";
  for (const cid of ["fleet-select","tab-overview","tab-board","tab-members","tab-graph","tab-raw","inspector-drawer"]) {
    byId["board"].appendChild(byId[cid]);
  }
  for (const cid of ["ov-alerts","ov-goal","ov-threads","ov-harvests","ov-shots"]) byId["tab-overview"].appendChild(byId[cid]);
  for (const cid of ["channel-pills","feed","composer","composer-status"]) byId["tab-board"].appendChild(byId[cid]);
  byId["tab-members"].appendChild(byId["members-list"]);
  byId["hive-viewport"].appendChild(byId["hive-svg"]);
  byId["hive-stage"].appendChild(byId["hive-viewport"]);
  byId["graph-stage"].appendChild(byId["fleet-graph"]);
  for (const cid of ["hive-shimmer-strip","hive-stage","graph-stage","g-caption"]) byId["tab-graph"].appendChild(byId[cid]);
  for (const cid of ["raw-search","raw-matches","raw-diff-only","raw-diff-badge","raw-pin","raw-sections","raw-expand","raw-collapse","raw-meta","raw-copy","raw-copy-full","raw-json"]) byId["tab-raw"].appendChild(byId[cid]);
  for (const hid of ["raw-matches","raw-diff-badge","raw-copy-full"]) byId[hid].className = "hidden";
  byId["f-follow"].checked = true;

  const tabBtns = ["overview","board","members","graph","raw"].map((t) => {
    const b = mkNode("button", "tabbtn-" + t); b.setAttribute("data-tab", t); return b;
  });
  const hostPosts = [], winListeners = {}, docListeners = {}, copied = [], observers = [], lsStore = {};
  const localStorage = {
    getItem(k){ return Object.prototype.hasOwnProperty.call(lsStore, k) ? lsStore[k] : null; },
    setItem(k, v){ lsStore[k] = String(v); },
    removeItem(k){ delete lsStore[k]; },
  };
  class MockMutationObserver {
    constructor(cb){ this.cb = cb; this.disconnected = false; observers.push(this); }
    observe(target, opts){ this.target = target; this.opts = opts; }
    disconnect(){ this.disconnected = true; }
    trigger(){ if (!this.disconnected) this.cb([]); }
  }
  const doc = {
    hidden: false,
    title: "Fleet Board",
    documentElement: mkNode("html", "root"),
    body: mkNode("body", "body"),
    getElementById: (id) => byId[id] || null,
    createElement: (tag) => mkNode(tag),
    createElementNS: (ns, tag) => mkNode(tag, "", ns),
    createTextNode: (t) => ({ nodeType: 3, textContent: String(t), children: [] }),
    querySelectorAll: (sel) => (sel === ".tab" ? tabBtns : []),
    addEventListener: (ev, fn) => { (docListeners[ev] ||= []).push(fn); },
    removeEventListener: () => {},
    execCommand: (cmd) => { if (cmd === "copy") { copied.push(doc.body.children.slice(-1)[0]?.value || ""); return true; } return false; },
  };
  const win = {
    location: { search },
    localStorage,
    parent: { postMessage(m){ hostPosts.push(m); } },
    navigator: { clipboard: { async writeText(t){ copied.push(t); } } },
    MutationObserver: MockMutationObserver,
    getComputedStyle: (node) => ({
      getPropertyValue: (k) => node?.style?.getPropertyValue?.(k) || "",
      backgroundColor: node?.style?.getPropertyValue?.("--background") || "",
    }),
    addEventListener: (ev, fn) => { (winListeners[ev] ||= []).push(fn); },
    removeEventListener: (ev, fn) => { winListeners[ev] = (winListeners[ev] || []).filter((f) => f !== fn); },
  };
  return { byId, tabBtns, hostPosts, winListeners, docListeners, copied, observers, lsStore, doc, win };
}
"""


def _sample_fleet_snapshot() -> dict:
    return {
        "unchanged": False,
        "delta": False,
        "etag": "abcdef0123456789abcdef0123456789",
        "fleets": [
            {"fleet_id": "flt-1", "title": "Wave 9 Fleet <script>alert(1)</script>", "status": "active"},
            {"fleet_id": "flt-0", "title": "Past Fleet", "status": "done"},
        ],
        "fleet": {
            "fleet_id": "flt-1",
            "title": "Wave 9 Fleet <script>alert(1)</script>",
            "coordinator_cid": "cid-coord-1",
            "status": "active",
        },
        "plan": {
            "goal": {"title": "Ship /fleet v2.2", "line": "Native Hive + Ring 3/4 orchestration"},
            "tasks": {
                "worker-gpu": "Build CUDA benchmark",
                "worker-cloud": "Audit <img src=x onerror=alert(2)>",
            },
            "threads": [
                {"id": "t-1", "title": "Core Pipeline", "goal": "Parallel execution", "tasks": ["worker-gpu", "worker-cloud"]},
            ],
        },
        "channels": [
            {"name": "main", "topic": "Primary board", "archived": 0},
            {"name": "ring3-gpu", "topic": "CUDA workers", "archived": 0},
        ],
        "nodes": [
            {"alias": "anchor-node", "role": "anchor", "ring": "ring1", "is_local": True, "reachable": True, "gpu": "RX 6600 XT", "ram_used_mb": 16384, "ram_total_mb": 65536, "cpu_load": "1.10", "cpu_cores": 8, "latency_ms": 0.4},
            {"alias": "laptop-node", "role": "worker", "ring": "ring3", "reachable": True, "gpu": "RTX 3050 Mobile", "ram_used_mb": 24576, "ram_total_mb": 32768, "cpu_load": "6.20", "cpu_cores": 8, "latency_ms": 1.4},
            {"alias": "deck-node", "role": "worker", "ring": "ring3", "reachable": False, "error": "SSH timeout"},
        ],
        "quota": {"available": True, "decision": "soft_warn", "remaining_pct": 18.0, "recommended_effort": "medium"},
        "members": [
            {
                "name": "coordinator",
                "node_alias": "anchor-node",
                "host_label": "anchor-node",
                "role": "coordinator",
                "ring": "ring1",
                "transport": "local",
                "workspace_mode": "inherit",
                "state": "working",
                "local": 1,
                "conversation_id": "cid-coord-1",
                "activity": "Coordinating fleet",
                "steps": 12,
                "tokens_used": 45000,
                "sub_swarm": {
                    "swarm_id": "cid-coord-1",
                    "title": "Anchor Swarm",
                    "head": 4,
                    "active_count": 2,
                    "total_count": 3,
                    "workers": [
                        {"name": "sub-ui", "role": "worker", "state": "working", "activity": "Patching Hive SVG", "steps": 6, "conversation_id": "cid-sub-ui"},
                        {"name": "sub-sse", "role": "worker", "state": "working", "activity": "Streaming ticks", "steps": 5, "conversation_id": "cid-sub-sse"},
                        {"name": "sub-qa", "role": "verifier", "state": "stopped", "activity": "Verified build", "steps": 4, "conversation_id": "cid-sub-qa"},
                    ],
                    "recent_edges": [{"seq": 4, "from": "sub-ui", "to": "sub-qa", "kind": "mention", "ts": 1798260050000}],
                    "recent_messages": [{"seq": 4, "agent": "sub-ui", "text": "@sub-qa ready for check", "time": "10:50:00", "kind": "post"}],
                },
            },
            {
                "name": "worker-gpu",
                "node_alias": "laptop-node",
                "host_label": "laptop-node",
                "role": "worker",
                "ring": "ring3",
                "transport": "headless_stream",
                "workspace_mode": "share",
                "workspace_path": "/srv/my repo/.worktrees/fleet-flt-1-worker-gpu",
                "state": "working",
                "local": 0,
                "conversation_id": "cid-gpu-1",
                "activity": "Running suite",
                "steps": 9,
                "tokens_used": 28000,
            },
            {
                "name": "worker-cloud",
                "node_alias": "cloud-4b",
                "host_label": "cloud-4b",
                "role": "verifier",
                "ring": "ring4b",
                "transport": "cloud-4b",
                "workspace_mode": "branch",
                "state": "stalled",
                "local": 0,
                "waiting_on": "worker-gpu",
                "activity": "Awaiting retry",
                "steps": 4,
                "tokens_used": 12000,
            },
        ],
        "messages": [
            {
                "seq": 1,
                "agent": "coordinator",
                "node_alias": "anchor-node",
                "channel": "main",
                "kind": "brief",
                "text": "@worker-gpu start build; reply `@coordinator [done]` or `[stall]`; see @all",
                "is_done": False,
                "is_stall": False,
                "mentions": ["worker-gpu"],
                "all": True,
                "ts": 1798260000000,
            },
            {
                "seq": 2,
                "agent": "worker-gpu",
                "node_alias": "laptop-node",
                "channel": "ring3-gpu",
                "kind": "done",
                "text": "@coordinator [done] finished #1 <img src=x onerror=alert(9)>",
                "mentions": ["coordinator"],
                "ts": 1798260060000,
            },
        ],
        "harvests": [
            {
                "id": 1,
                "worker_name": "worker-gpu",
                "branch_name": "fleet/flt-1/worker-gpu",
                "status": "ready",
                "gate2_verdict": "PASS",
                "merge_command": "git merge --no-ff -S refs/remotes/fleet/flt-1/worker-gpu",
            }
        ],
        "screenshots": [
            {"seq": 1, "agent": "coordinator", "url": "/api/frame?path=%2Ftmp%2Fbefore.png", "caption": "Aux Pane Before"},
            {"seq": 2, "agent": "worker-gpu", "url": "/api/frame?path=%2Ftmp%2Fok.png", "caption": "Aux Pane Dark"},
            {"seq": 2, "agent": "worker-gpu", "url": "javascript:alert(3)", "caption": "Blocked XSS URL"},
        ],
        "alerts": [
            {"id": "srv-1", "severity": "warn", "kind": "stall_post", "title": "Watchdog", "message": "Check #2", "seq": 2},
            {"kind": "stall", "severity": "warning", "member": "worker-cloud", "node_alias": "cloud-4b", "message": "Awaiting retry"},
        ],
    }


class TestFleetBoardAssets(unittest.TestCase):
    """Static budgets, CSP hygiene, manifest validation, and Node DOM execution for Fleet Board."""

    def test_asset_budgets_csp_and_plugin_manifest(self) -> None:
        pkg = importlib.resources.files("harness.fleet.assets.board")
        expected_files = ("index.html", "styles.css", "bridge.js", "dom.js", "hive.js", "graph.js", "raw.js", "app.js")
        total_board_bytes = 0
        texts: dict[str, str] = {}
        for name in expected_files:
            item = pkg.joinpath(name)
            self.assertTrue(item.is_file(), f"Missing board asset: {name}")
            raw = item.read_bytes()
            total_board_bytes += len(raw.replace(b"\r\n", b"\n"))
            texts[name] = raw.decode("utf-8")

        self.assertLess(total_board_bytes, 228 * 1024, f"Board sidecar assets exceeded 228 KiB: {total_board_bytes} B")

        index_html = texts["index.html"]
        csp_match = _CSP_META_RE.search(index_html)
        self.assertIsNotNone(csp_match, "Missing Content-Security-Policy meta tag in index.html")
        assert csp_match is not None
        self.assertEqual(csp_match.group(3), "frame-src 'none'; child-src 'none'")
        self.assertIsNone(_TYPE_MODULE_RE.search(index_html), 'index.html must not contain type="module"')

        head_end = index_html.lower().find("</head>")
        body_end = index_html.lower().find("</body>")
        self.assertGreater(head_end, 0)
        self.assertGreater(body_end, head_end)
        head_html = index_html[:head_end]
        body_html = index_html[head_end:body_end]
        self.assertIn('<link rel="stylesheet" href="/styles.css">', head_html)
        self.assertNotIn("<script", head_html.lower(), "Classic board scripts must load at bottom of <body>, not <head>")

        ordered_tags = [
            '<script src="/bridge.js"></script>',
            '<script src="/dom.js"></script>',
            '<script src="/hive.js"></script>',
            '<script src="/graph.js"></script>',
            '<script src="/raw.js"></script>',
            '<script src="/app.js"></script>',
        ]
        prev_idx = -1
        for tag in ordered_tags:
            idx = body_html.find(tag)
            self.assertGreater(idx, prev_idx, f"Missing or out-of-order script tag in <body>: {tag}")
            prev_idx = idx

        self.assertNotRegex(index_html, re.compile(r"<script(?![^>]*\bsrc=)[^>]*>", re.IGNORECASE))
        self.assertNotRegex(index_html, re.compile(r"<style\b", re.IGNORECASE))
        self.assertNotRegex(index_html, re.compile(r"\son[a-z]+\s*=", re.IGNORECASE))
        self.assertIn("prefers-reduced-motion", texts["styles.css"])
        css_txt = texts["styles.css"]
        self.assertRegex(css_txt, re.compile(r"\.hw-mini-track\s*\{[^}]*display:\s*inline-block", re.DOTALL))
        self.assertRegex(css_txt, re.compile(r"\.hw-mini-fill\s*\{[^}]*display:\s*block", re.DOTALL))
        self.assertIn("--fb-peer: #2dd4bf", css_txt)
        self.assertIn("--fb-peer: #0d9488", css_txt)
        self.assertIn("@keyframes fb-spin-dash", css_txt)
        self.assertIn('id="f-expand-msgs"', index_html)
        self.assertIn('id="theme-toggle"', index_html)
        for raw_id in ('id="raw-search"', 'id="raw-diff-only"', 'id="raw-sections"', 'id="raw-expand"', 'id="raw-collapse"', 'id="raw-pin"', 'id="raw-copy"', 'id="raw-copy-full"', 'id="raw-json"', 'data-testid="raw-json"'):
            self.assertIn(raw_id, index_html)
        for raw_cls in (".json-key", ".json-str", ".json-num", ".json-bool", ".json-null", ".json-punc", ".json-hit", ".diff-added", ".diff-changed", ".diff-removed", ".json-trunc"):
            self.assertIn(raw_cls, css_txt)
        self.assertIn("@keyframes fb-shim-bg", css_txt)
        self.assertIn("-webkit-background-clip:text;background-clip:text;color:transparent;animation:fb-shim-bg", css_txt)
        for legacy_shim in (".fb-shimmer-mask", ".fb-shimmer-track", "@keyframes fb-shim-m", "@keyframes fb-shim-t", "width:200%"):
            self.assertNotIn(legacy_shim, css_txt, f"Legacy left-clipping shimmer CSS must stay removed: {legacy_shim}")
        self.assertIn(".md-code{", css_txt)
        self.assertIn(".host-hw-meta{", css_txt)
        self.assertIn(".goal-ring-fg.is-done{stroke:var(--fb-ok)}", css_txt)
        self.assertIn(".dot-done{background:var(--fb-ok)}", css_txt)
        self.assertRegex(css_txt, re.compile(r"\.header\{[^}]*background:var\(--fb-bg\)"))
        self.assertNotRegex(css_txt, re.compile(r"\.header\{[^}]*color-mix\("))
        self.assertIn("html,body,.board,.main{overflow-x:hidden;overflow-x:clip;max-width:100%}", css_txt)
        self.assertIn(".hive-pod.is-live-work", css_txt)
        self.assertIn("-webkit-line-clamp:2", css_txt)
        for cls_name in (".header-top", ".ws-strip", ".mem-toolbar", ".g-sub", ".g-row", ".host-header"):
            self.assertIn(cls_name, css_txt)

        for name, content in texts.items():
            scrubbed = content.replace("http://www.w3.org/2000/svg", "")
            self.assertIsNone(_EXTERNAL_URL_RE.search(scrubbed), f"External URL found in {name}")
            self.assertIsNone(_PERSONAL_PATH_RE.search(content), f"Personal path found in {name}")
            self.assertIsNone(_BANNED_HEX_RE.search(content), f"Banned hex found in {name}")
            self.assertNotIn("transition: all", content.lower(), f"transition: all found in {name}")
            self.assertNotIn("operator_token", content, f"Browser asset must never reference operator_token: {name}")
        for js_name in ("bridge.js", "dom.js", "hive.js", "graph.js", "raw.js", "app.js"):
            for bad_dom in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
                self.assertNotIn(bad_dom, texts[js_name], f"{bad_dom} forbidden in {js_name}")
            self.assertIsNone(_ESM_LINE_RE.search(texts[js_name]), f"ES-module import/export forbidden in {js_name}")
            self.assertIsNone(_ESM_INLINE_RE.search(texts[js_name]), f"ES-module import/export syntax forbidden in {js_name}")

        # GUI bundle budget strictly <920 KiB + Watchtower Fleet Board launcher markers
        gui_bytes = sum(
            p.stat().st_size
            for p in GUI_ASSETS_DIR.iterdir()
            if p.is_file() and p.name.endswith((".html", ".js", ".css"))
        )
        self.assertLess(gui_bytes, 920 * 1024, f"harness/gui/assets exceeded 920 KiB: {gui_bytes} B")
        for gui_file in ("mcp_app_hud.html", "watchtower_shell.html", "watchtower_v2.js"):
            gtxt = (GUI_ASSETS_DIR / gui_file).read_text(encoding="utf-8")
            self.assertIn("sidecar://agyis-harness/fleet_board/", gtxt, f"Missing sidecar launcher URI in {gui_file}")
            self.assertIn("Open Fleet Board", gtxt, f"Missing launcher label in {gui_file}")

        manifest = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("logo"), "assets/logo.svg")
        self.assertTrue((REPO_ROOT / "assets" / "logo.svg").is_file())

        agy_bin = shutil.which("agy")
        if agy_bin:
            proc = subprocess.run(
                [agy_bin, "plugin", "validate", ".", "--strict", "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=10.0,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            val = json.loads(proc.stdout)
            self.assertEqual(val.get("findings"), [])

    def test_node_syntax_check_on_all_js_assets(self) -> None:
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required for JS syntax validation")
        assert node_bin is not None
        js_paths = [
            str(BOARD_DIR / "bridge.js"),
            str(BOARD_DIR / "dom.js"),
            str(BOARD_DIR / "hive.js"),
            str(BOARD_DIR / "graph.js"),
            str(BOARD_DIR / "raw.js"),
            str(BOARD_DIR / "app.js"),
            str(GUI_ASSETS_DIR / "watchtower_v2.js"),
        ]
        checker = (
            "const fs=require('fs'),vm=require('vm');"
            "for(const p of process.argv.slice(1)){new vm.Script(fs.readFileSync(p,'utf8'),{filename:p});}"
        )
        res = subprocess.run([node_bin, "-e", checker, *js_paths], capture_output=True, text=True, timeout=5.0)
        self.assertEqual(res.returncode, 0, f"JS syntax check failed: {res.stderr}")

    def test_node_vm_classic_script_execution_and_cjs_dom_harness(self) -> None:
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required for DOM harness tests")
        assert node_bin is not None

        snap = _sample_fleet_snapshot()
        driver = (
            f"const fs = require('fs');\n"
            f"const vm = require('vm');\n"
            f"const SNAP = {json.dumps(snap)};\n"
            f"const BRIDGE_PATH = {json.dumps(str((BOARD_DIR / 'bridge.js').resolve()))};\n"
            f"const DOM_PATH = {json.dumps(str((BOARD_DIR / 'dom.js').resolve()))};\n"
            f"const HIVE_PATH = {json.dumps(str((BOARD_DIR / 'hive.js').resolve()))};\n"
            f"const GRAPH_PATH = {json.dumps(str((BOARD_DIR / 'graph.js').resolve()))};\n"
            f"const RAW_PATH = {json.dumps(str((BOARD_DIR / 'raw.js').resolve()))};\n"
            f"const APP_PATH = {json.dumps(str((BOARD_DIR / 'app.js').resolve()))};\n"
            + _MOCK_DOM_FACTORY_JS
            + r"""
async function runClassicBrowserVmScenario(responsePayload, label, withEventSource = false) {
  const { byId, tabBtns, hostPosts, winListeners, copied, doc, win } = createBoardDom("?token=tok_vm_1&conversationId=cid-coord-1");
  const fetchCalls = [], scheduledDelays = [], sseInstances = [];
  let payloadRef = responsePayload;
  async function mockFetch(url, init) {
    fetchCalls.push({ url, method: init?.method || "GET", headers: init?.headers || {}, body: init?.body ? JSON.parse(init.body) : null });
    return { ok: true, status: 200, async json(){ return payloadRef; } };
  }
  class MockEventSource {
    constructor(url){ this.url = url; this.listeners = {}; this.closed = false; sseInstances.push(this); }
    addEventListener(ev, fn){ (this.listeners[ev] ||= []).push(fn); }
    emit(ev, data){ for (const fn of (this.listeners[ev] || [])) fn({ data: typeof data === "string" ? data : JSON.stringify(data) }); }
    close(){ this.closed = true; }
  }
  const sandbox = {
    document: doc, location: win.location, parent: win.parent, navigator: win.navigator,
    MutationObserver: win.MutationObserver, getComputedStyle: win.getComputedStyle,
    addEventListener: win.addEventListener, removeEventListener: win.removeEventListener,
    fetch: mockFetch, URL, URLSearchParams, console,
    setTimeout: (_fn, ms) => { scheduledDelays.push(ms); return scheduledDelays.length; },
    clearTimeout: () => {}, setInterval: () => 1, clearInterval: () => {},
  };
  if (withEventSource) sandbox.EventSource = MockEventSource;
  sandbox.window = sandbox;
  const ctx = vm.createContext(sandbox);

  const bridgeSrc = fs.readFileSync(BRIDGE_PATH, "utf8");
  const domSrc = fs.readFileSync(DOM_PATH, "utf8");
  const hiveSrc = fs.readFileSync(HIVE_PATH, "utf8");
  const graphSrc = fs.readFileSync(GRAPH_PATH, "utf8");
  const rawSrc = fs.readFileSync(RAW_PATH, "utf8");
  const appSrc = fs.readFileSync(APP_PATH, "utf8");

  // Classic index.html load order + duplicate preload/bridge idempotency
  vm.runInContext(bridgeSrc, ctx, { filename: "preload.js" });
  const firstBridge = ctx.FleetBridge;
  if (!firstBridge || !ctx.sidecar || !ctx.FleetBoardBridge?.createFleetBridge) throw new Error(`[${label}] bridge.js failed`);
  vm.runInContext(bridgeSrc, ctx, { filename: "bridge.js" });
  if (ctx.FleetBridge !== firstBridge || (winListeners.message || []).length !== 1) throw new Error(`[${label}] duplicate bridge.js broke singleton`);

  vm.runInContext(domSrc, ctx, { filename: "dom.js" });
  if (!ctx.FleetBoardDom?.reconcileList || !ctx.FleetBoardDom?.appendFeedDelta) throw new Error(`[${label}] dom.js failed`);

  vm.runInContext(hiveSrc, ctx, { filename: "hive.js" });
  if (!ctx.FleetBoardHive?.computeHiveModel || !ctx.FleetBoardHive?.createHiveController) throw new Error(`[${label}] hive.js failed`);

  vm.runInContext(graphSrc, ctx, { filename: "graph.js" });
  if (!ctx.FleetBoardGraph?.computeTopologyModel || !ctx.FleetBoardGraph?.createGraphController) throw new Error(`[${label}] graph.js failed`);

  vm.runInContext(rawSrc, ctx, { filename: "raw.js" });
  if (!ctx.FleetBoardRaw?.createRawInspector || !ctx.FleetBoardRaw?.computeJsonDiff) throw new Error(`[${label}] raw.js failed`);

  vm.runInContext(appSrc, ctx, { filename: "app.js" });
  if (!ctx.FleetBoardApp?.createFleetBoardApp) throw new Error(`[${label}] app.js failed`);

  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  if (!fetchCalls.length || !fetchCalls[0].url.startsWith("/api/fleet?") || fetchCalls[0].headers["X-Sidecar-Token"] !== "tok_vm_1") {
    throw new Error(`[${label}] classic boot did not poll /api/fleet with token`);
  }
  if (!byId["loading"].classList.contains("hidden")) throw new Error(`[${label}] #loading stayed visible`);
  return { byId, tabBtns, hostPosts, copied, doc, scheduledDelays, fetchCalls, sseInstances, setPayload(p){ payloadRef = p; }, ctx };
}

(async () => {
  // === Part A: Classic browser script execution via vm.runInContext ===
  // 1) Active fleet boot without EventSource (fallback polling + Hive + sub-swarm + once-only SMIL packet)
  const activeVm = await runClassicBrowserVmScenario(SNAP, "vm-active", false);
  if (activeVm.byId["board"].classList.contains("hidden")) throw new Error("[vm-active] #board stayed hidden");
  if (!activeVm.byId["empty-state"].classList.contains("hidden")) throw new Error("[vm-active] #empty-state should be hidden");
  const expectedTitle = "Fleet · " + SNAP.fleet.title;
  if (!activeVm.hostPosts.some((p) => p.type === "set-tab-title" && p.payload?.title === expectedTitle)) {
    throw new Error("[vm-active] set-tab-title IPC missing");
  }
  if (activeVm.doc.title !== expectedTitle) throw new Error("[vm-active] document.title mismatch");
  if (activeVm.byId["live-label"].textContent !== "Live · Poll") throw new Error("[vm-active] expected Live · Poll when SSE inactive, got: " + activeVm.byId["live-label"].textContent);
  if (!activeVm.scheduledDelays.includes(1500)) throw new Error("[vm-active] expected 1500ms active fallback poll");

  // Open Hive tab -> verify Tier 1 pods, Tier 3 sub-swarm micro-dots, and once-only SMIL <animateMotion>
  const graphTabBtn = activeVm.tabBtns.find((b) => b.getAttribute("data-tab") === "graph");
  graphTabBtn.dispatch("click");
  const hiveNodes = walk(activeVm.byId["hive-svg"]);
  if (!hiveNodes.some((n) => n.getAttribute && n.getAttribute("data-pod") === "anchor-node")) throw new Error("[vm-active] missing anchor-node pod");
  if (!hiveNodes.some((n) => n.getAttribute && n.getAttribute("data-subworker") === "sub-ui")) throw new Error("[vm-active] missing nested sub-swarm worker sub-ui");
  if (!hiveNodes.some((n) => n.getAttribute && n.getAttribute("data-edge") === "coordinator->worker-gpu")) throw new Error("[vm-active] missing Hive edge");
  const animNode = hiveNodes.find((n) => n.tagName === "ANIMATEMOTION");
  if (!animNode || animNode._beginCalls !== 1) throw new Error("[vm-active] SMIL animateMotion did not fire strictly once: " + (animNode?._beginCalls ?? "missing"));

  // Switch to classic Graph view -> verify classic #fleet-graph + sub-swarm badge
  activeVm.byId["view-graph"].dispatch("click");
  const graphNodes = walk(activeVm.byId["fleet-graph"]);
  if (!graphNodes.some((n) => n.getAttribute && n.getAttribute("data-edge") === "coordinator->worker-gpu")) throw new Error("[vm-active] classic graph missing edge");
  if (!graphNodes.some((n) => n.getAttribute && n.getAttribute("data-sub-badge") === "coordinator")) throw new Error("[vm-active] classic graph missing sub-swarm badge");

  // Open Raw tab in classic VM -> verify interactive syntax-highlighted JSON tree rendered
  const rawTabBtn = activeVm.tabBtns.find((b) => b.getAttribute("data-tab") === "raw");
  rawTabBtn.dispatch("click");
  const vmRawNodes = walk(activeVm.byId["raw-json"]);
  if (!vmRawNodes.some((n) => n.classList?.contains("json-key")) || !vmRawNodes.some((n) => n.classList?.contains("json-str"))) {
    throw new Error("[vm-active] Raw tab did not render syntax-highlighted JSON tree");
  }

  // 2) SSE EventSource mock tick triggers immediate delta poll
  const sseVm = await runClassicBrowserVmScenario(SNAP, "vm-sse", true);
  if (sseVm.sseInstances.length !== 1 || !sseVm.sseInstances[0].url.includes("/api/events?token=tok_vm_1")) {
    throw new Error("[vm-sse] EventSource not opened with token: " + JSON.stringify(sseVm.sseInstances.map((s) => s.url)));
  }
  const callsBeforeTick = sseVm.fetchCalls.length;
  sseVm.setPayload({ delta: true, etag: "etag-sse-2", messages: [{ seq: 3, agent: "coordinator", channel: "main", text: "[FLEET-WAKE] @worker-gpu check" }] });
  sseVm.sseInstances[0].emit("open", "");
  if (sseVm.byId["live-label"].textContent !== "Live · SSE") throw new Error("[vm-sse] expected Live · SSE label, got: " + sseVm.byId["live-label"].textContent);
  sseVm.sseInstances[0].emit("tick", { etag: "etag-sse-2", head_seq: 3, kind: "post" });
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  if (sseVm.fetchCalls.length <= callsBeforeTick) throw new Error("[vm-sse] SSE tick did not trigger immediate delta poll");
  sseVm.ctx.FleetBridge.destroy();
  if (!sseVm.sseInstances[0].closed) throw new Error("[vm-sse] bridge.destroy() did not close EventSource");

  // 3) Empty fleet boot
  const emptyVm = await runClassicBrowserVmScenario({ fleet: null, fleets: [], members: [], messages: [] }, "vm-empty", false);
  if (emptyVm.byId["empty-state"].classList.contains("hidden")) throw new Error("[vm-empty] #empty-state stayed hidden");
  if (!emptyVm.byId["board"].classList.contains("hidden")) throw new Error("[vm-empty] #board stayed visible");
  if (!emptyVm.scheduledDelays.includes(5000)) throw new Error("[vm-empty] expected 5000ms idle poll schedule");

  // === Part B: CommonJS DOM harness checks (keyed diff, Steer drawer, Compare reel, XSS, regressions) ===
  const { createFleetBoardApp, formatTaskDesc } = require("./app.js");
  const { createFleetBridge, getFleetBridge } = require("./bridge.js");
  const { patchClass, reconcileList, createShimmerText, updateShimmerText, appendFeedDelta, trunc, fmtHostLabel } = require("./dom.js");
  const { computeHiveModel, createHiveController, resolveSubSwarm } = require("./hive.js");
  const { computeTopologyModel, renderFleetGraph, createGraphController } = require("./graph.js");
  const { createRawInspector, computeJsonDiff, collectSearchMatches, extractVisibleJson, childPath, MAX_DEPTH, MAX_RENDER_NODES, MAX_TOGGLED_PATHS } = require("./raw.js");
  for (const fn of [createFleetBoardApp, formatTaskDesc, createFleetBridge, getFleetBridge, patchClass, reconcileList, createShimmerText, updateShimmerText, appendFeedDelta, trunc, fmtHostLabel, computeHiveModel, createHiveController, resolveSubSwarm, computeTopologyModel, renderFleetGraph, createGraphController, createRawInspector, computeJsonDiff, collectSearchMatches, extractVisibleJson, childPath]) {
    if (typeof fn !== "function") throw new Error("Missing CJS export");
  }
  if (!globalThis.FleetBoardBridge || !globalThis.FleetBoardDom || !globalThis.FleetBoardHive || !globalThis.FleetBoardGraph || !globalThis.FleetBoardRaw || !globalThis.FleetBoardApp) {
    throw new Error("Missing globalThis.FleetBoard* namespace exports");
  }

  // Wave 12 Fix #1: Real Chromium SVGElement.className is read-only SVGAnimatedString; patchClass must use setAttribute("class")
  const strictSvgEl = mkNode("g", "", SVG_NS);
  let threwOnSvgAssign = false;
  try { strictSvgEl.className = "should-throw"; } catch (e) { threwOnSvgAssign = e instanceof TypeError; }
  if (!threwOnSvgAssign) throw new Error("Mock SVGElement.className did not throw TypeError on assignment");
  if (typeof strictSvgEl.className !== "object" || strictSvgEl.className.baseVal !== "") throw new Error("Mock SVGElement.className must return SVGAnimatedString-like object");
  if (patchClass(strictSvgEl, "hive-pod is-working") !== true) throw new Error("patchClass failed on SVGElement");
  if (strictSvgEl.getAttribute("class") !== "hive-pod is-working" || !strictSvgEl.classList.contains("is-working") || strictSvgEl.className.baseVal !== "hive-pod is-working") {
    throw new Error("patchClass did not update SVG class attribute cleanly");
  }
  if (patchClass(strictSvgEl, "hive-pod is-working") !== false) throw new Error("patchClass did not short-circuit unchanged SVG class");

  const { byId, hostPosts, winListeners, copied, observers, doc, win } = createBoardDom("?token=tok_xyz_99&conversationId=cid-coord-1");
  // Direct standalone createHiveController().update() on strict SVG DOM (pods, leads, sub-workers, edges, packets, zero throws)
  const soloSvg = mkNode("svg", "solo-hive", SVG_NS);
  const soloCtrl = createHiveController({ doc, win, svg: soloSvg });
  const soloModel = soloCtrl.update(SNAP);
  const soloNodes = walk(soloSvg);
  if (!soloModel || soloModel.pods.length < 2) throw new Error("Standalone hiveCtrl.update() failed to compute pods");
  if (!soloNodes.some((n) => n.getAttribute && n.getAttribute("data-pod") === "anchor-node")) throw new Error("Standalone hiveCtrl missing pod");
  if (!soloNodes.some((n) => n.getAttribute && n.getAttribute("data-member") === "coordinator")) throw new Error("Standalone hiveCtrl missing lead");
  if (!soloNodes.some((n) => n.getAttribute && n.getAttribute("data-subworker") === "sub-ui" && n.classList.contains("hive-worker-pill"))) throw new Error("Standalone hiveCtrl missing auto-expanded sub-worker pill");
  if (!soloNodes.some((n) => n.getAttribute && n.getAttribute("data-edge") === "coordinator->worker-gpu")) throw new Error("Standalone hiveCtrl missing edge");
  if (!soloNodes.some((n) => n.classList && n.classList.contains("hive-packet"))) throw new Error("Standalone hiveCtrl missing packet");
  soloCtrl.destroy();
  const fetchCalls = [];
  let nextResponse = { fleet: null, fleets: [], members: [], messages: [] };
  async function mockFetch(url, init) {
    fetchCalls.push({ url, method: init?.method || "GET", headers: init?.headers || {}, body: init?.body ? JSON.parse(init.body) : null });
    return { ok: true, status: 200, async json(){ return nextResponse; } };
  }

  const bridge = createFleetBridge(win, doc, mockFetch);
  if (bridge.getToken() !== "tok_xyz_99") throw new Error("Token mismatch");

  // Bridge theme-change + MutationObserver auto theme probe
  winListeners.message.forEach((fn) => fn({ data: { type: "theme-change", payload: { cssVariables: null } } }));
  winListeners.message.forEach((fn) => fn({ data: { type: "theme-change", payload: { cssVariables: { "--background": "#ffffff", "--primary": "#dc143c" } } } }));
  if (doc.documentElement.dataset.theme !== "light") throw new Error("Expected light theme");
  doc.documentElement.style.setProperty("--background", "#0d1016");
  observers.forEach((o) => o.trigger());
  if (doc.documentElement.dataset.theme !== "dark") throw new Error("MutationObserver did not switch back to dark theme");
  if (bridge.openExternal("javascript:alert(1)") !== false) throw new Error("openExternal accepted javascript: URL");
  if (bridge.openExternal("https://example.org/docs") !== true) throw new Error("openExternal rejected https URL");
  bridge.toggleConversation("cid-coord-1");
  if (!hostPosts.some((p) => p.type === "toggle-conversation" && p.payload.conversationId === "cid-coord-1")) throw new Error("toggle-conversation missing");

  // Empty -> Active snapshot
  const app = createFleetBoardApp({ doc, win, bridge, autoPoll: false });
  await app.pollOnce();
  if (byId["empty-state"].classList.contains("hidden")) throw new Error("Empty state should be visible");

  nextResponse = SNAP;
  await app.pollOnce();
  if (byId["board"].classList.contains("hidden")) throw new Error("Board should be visible");
  if (app.nextPollDelayMs() !== 1500) throw new Error("Expected 1500ms active poll");
  doc.hidden = true;
  if (app.nextPollDelayMs() !== 60000) throw new Error("Expected 60000ms hidden poll");
  doc.hidden = false;

  // Keyed DOM Reconciliation: capture exact DOM node identities before a live update tick
  const firstAlertEl = byId["ov-alerts"].children[0];
  const firstFeedCardEl = byId["feed"].querySelector('[data-seq="1"]');
  const firstHostGroupEl = byId["members-list"].children[0];

  // Open Hive at 100% zoom -> active nested /swarm sub-workers auto-expand immediately + unmistakable GPU liveness classes
  app.switchTab("graph");
  const firstAnimEl = walk(byId["hive-svg"]).find((n) => n.tagName === "ANIMATEMOTION");
  if (!firstAnimEl || firstAnimEl._beginCalls !== 1) throw new Error("Hive packet did not fire once on initial render");
  const autoExpandedPill = walk(byId["hive-svg"]).find((n) => n.getAttribute && n.getAttribute("data-subworker") === "sub-ui" && n.classList.contains("hive-worker-pill") && n.classList.contains("hive-state-working"));
  if (!autoExpandedPill) throw new Error("Active nested /swarm sub-worker did not auto-expand at 100% zoom");
  if (!walk(byId["hive-svg"]).some((n) => n.getAttribute && n.getAttribute("data-pod") === "anchor-node" && n.classList.contains("is-working"))) {
    throw new Error("Active working pod missing .is-working liveness class");
  }
  if (!walk(byId["hive-svg"]).some((n) => n.classList && n.classList.contains("hive-sweep") && n.classList.contains("is-working"))) {
    throw new Error("Active working lead missing .hive-sweep.is-working dashed ring");
  }
  if (!walk(byId["hive-svg"]).some((n) => n.classList && n.classList.contains("hive-wp-ping") && n.classList.contains("is-working"))) {
    throw new Error("Active working sub-worker missing .hive-wp-ping.is-working emerald pulse dot");
  }
  const ovWorkingPill = walk(byId["ov-goal"]).find((n) => n.classList && n.classList.contains("goal-working-pill") && !n.classList.contains("hidden"));
  if (!ovWorkingPill) throw new Error("Overview #ov-goal missing visible pulsing working pill when workers are active");

  // Click lead -> Focused LOD dims unfocused pods, click sub-worker -> opens Inspector Drawer
  const leadNode = walk(byId["hive-svg"]).find((n) => n.getAttribute && n.getAttribute("data-member") === "coordinator");
  leadNode.dispatch("click");
  const expandedPill = walk(byId["hive-svg"]).find((n) => n.getAttribute && n.getAttribute("data-subworker") === "sub-ui" && n.classList.contains("hive-worker-pill"));
  if (!expandedPill) throw new Error("Clicking lead did not retain expanded sub-swarm worker pills in Focused LOD");
  const dimmedPod = walk(byId["hive-svg"]).find((n) => n.getAttribute && n.getAttribute("data-pod") === "laptop-node" && n.classList.contains("is-dimmed"));
  if (!dimmedPod) throw new Error("Unfocused pod was not dimmed in Focused LOD");

  // Click sub-swarm worker pill -> opens Inspector Drawer & type draft steer message
  expandedPill.dispatch("click");
  if (byId["inspector-drawer"].classList.contains("hidden")) throw new Error("Inspector drawer did not open on sub-swarm worker click");
  if (!byId["insp-title"].textContent.includes("sub-ui")) throw new Error("Inspector title missing sub-ui: " + byId["insp-title"].textContent);
  byId["insp-steer-input"].value = "Hold merge until QA passes";
  byId["insp-steer-dryrun"].checked = true;

  // Live poll tick updates steps/activity -> MUST preserve DOM node identities, SMIL beginElement count === 1, AND steer draft input!
  app.applySnapshot({
    ...SNAP,
    etag: "etag-tick-2",
    members: SNAP.members.map((m) => (m.name === "coordinator" ? { ...m, steps: 13, activity: "Still coordinating" } : m)),
  });
  if (byId["ov-alerts"].children[0] !== firstAlertEl) throw new Error("Overview alert node was recreated instead of reconciled in place");
  if (byId["feed"].querySelector('[data-seq="1"]') !== firstFeedCardEl) throw new Error("Board feed card was recreated instead of preserved");
  if (byId["members-list"].children[0] !== firstHostGroupEl) throw new Error("Members host group was recreated instead of reconciled in place");
  if (firstAnimEl._beginCalls !== 1) throw new Error("SMIL animateMotion re-fired on live tick without new message: " + firstAnimEl._beginCalls);
  if (byId["insp-steer-input"].value !== "Hold merge until QA passes") throw new Error("Live poll cleared Inspector steer input value");

  // Submit Steer -> posts UI-authenticated POST /api/action with action:"steer"
  nextResponse = { unchanged: true };
  byId["insp-steer-form"].dispatch("submit");
  await new Promise((r) => setTimeout(r, 10));
  const steerCall = fetchCalls.find((c) => c.url === "/api/action" && c.body?.action === "steer");
  if (!steerCall || steerCall.headers["X-Sidecar-Token"] !== "tok_xyz_99" || steerCall.body.target_cid !== "cid-sub-ui" || steerCall.body.member_name !== "sub-ui" || steerCall.body.dry_run !== true) {
    throw new Error("Steer POST payload/auth mismatch: " + JSON.stringify(steerCall));
  }
  if (JSON.stringify(steerCall).includes("operator_token")) throw new Error("Steer payload leaked operator_token");

  // Progress Reel Lightbox Before/After Compare swipe
  const firstShotBtn = walk(byId["ov-shots"]).find((n) => n.classList.contains("shot-item"));
  firstShotBtn.dispatch("click");
  if (byId["lb-compare-btn"].classList.contains("hidden")) throw new Error("Compare button hidden despite >=2 screenshots");
  byId["lb-compare-btn"].dispatch("click");
  byId["lb-compare-range"].value = "35";
  byId["lb-compare-range"].dispatch("input");
  if (byId["lb-compare-after"].style.clipPath !== "inset(0 65% 0 0)") throw new Error("Compare clip-path mismatch: " + byId["lb-compare-after"].style.clipPath);
  byId["lightbox-close"].dispatch("click");

  // Unread "New" divider + scroll preservation when scrolled up
  app.switchTab("board");
  byId["f-follow"].checked = false;
  byId["f-follow"].dispatch("change");
  byId["feed"].scrollTop = 20;
  app.applySnapshot({
    delta: true,
    etag: "etag-delta-3",
    messages: [
      { seq: 3, agent: "coordinator", channel: "main", text: "@worker-cloud ping", mentions_json: JSON.stringify({ mentions: ["worker-cloud"], broadcast: false }) },
      { seq: 4, agent: "coordinator", channel: "main", kind: "brief", text: "@worker-cloud reply `@coordinator [done]` or `[stall]`" },
      { seq: 5, agent: "worker-gpu", channel: "main", kind: "post", is_done: false, is_stall: false, text: "Documented `[done]` and `[stall]` markers" },
      { seq: 6, agent: "worker-gpu", channel: "main", kind: "post", is_done: true, is_stall: false, text: "@coordinator [done] ready" },
    ],
  });
  if (!walk(byId["feed"]).some((n) => n.getAttribute && n.getAttribute("data-role") === "unread-divider")) {
    throw new Error("Missing unread New divider when scrolled up");
  }
  if (byId["feed"].scrollTop !== 20) throw new Error("Scrolled-up feed jumped scrollTop: " + byId["feed"].scrollTop);

  // Existing regressions: XSS, Overview dedupe, brief tags, composer, Land, GPG copy, SSH attach, plan normalization, Wave 8A anchor hw
  const ovText = collectText(byId["tab-overview"]);
  for (const tok of ["Ship /fleet v2.2", "Core Pipeline", "worker-gpu", "Gate 2: PASS", "Quota Soft Warning", "Node Unreachable: deck-node", "Aux Pane Dark", "stall (worker-cloud):"]) {
    if (!ovText.includes(tok)) throw new Error("Missing Overview token: " + tok);
  }
  if (byId["ov-alerts"].children.filter((r) => collectText(r).includes("worker-cloud")).length !== 1) throw new Error("Duplicate stall alerts");
  if (ovText.includes("Blocked XSS URL")) throw new Error("Unsafe javascript: screenshot rendered");
  if (walk(byId["board"]).some((n) => n.tagName === "SCRIPT")) throw new Error("XSS <script> injected");
  const cardPills = (seq) => walk(byId["feed"].querySelector(`[data-seq="${seq}"]`)).filter((n) => n.tagName === "SPAN" && n.classList.contains("pill")).map((n) => n.textContent);
  for (const seq of [1, 4, 5]) if (cardPills(seq).includes("[done]") || cardPills(seq).includes("[stall]")) throw new Error("False done/stall pill on seq " + seq);
  if (!cardPills(2).includes("[done]") || !cardPills(6).includes("[done]")) throw new Error("Missing genuine [done] pill");

  // Hive zoom controls (auto-LOD at >=135% + Fit reset), pacing toggle, and unreachable Recover action
  byId["h-zoom-fit"].dispatch("click");
  byId["h-zoom-in"].dispatch("click");
  byId["h-zoom-in"].dispatch("click");
  if (byId["h-zoom-pct"].textContent !== "140%") throw new Error("Expected 140% zoom, got " + byId["h-zoom-pct"].textContent);
  if (!walk(byId["hive-svg"]).some((n) => n.classList && n.classList.contains("hive-worker-pill"))) {
    throw new Error("Zoom >= 1.35x did not auto-expand sub-swarm worker pills");
  }
  byId["h-zoom-fit"].dispatch("click");
  if (byId["h-zoom-pct"].textContent !== "100%") throw new Error("Fit did not reset zoom to 100%");
  byId["g-pace"].dispatch("click");
  if (byId["g-pace"].textContent !== "Real") throw new Error("Pace toggle did not switch to Real");
  const recoverPodBtn = walk(byId["hive-svg"]).find((n) => n.getAttribute && n.getAttribute("data-action") === "recover" && !n.classList.contains("hidden"));
  if (!recoverPodBtn) throw new Error("Missing visible Recover button on unreachable deck-node pod");
  recoverPodBtn.dispatch("click");
  await new Promise((r) => setTimeout(r, 10));
  if (!fetchCalls.some((c) => c.url === "/api/action" && c.body?.action === "recover" && c.body?.node_alias === "deck-node")) {
    throw new Error("Hive Recover button did not POST action:recover for deck-node");
  }

  const sshBtn = walk(byId["members-list"]).find((n) => n.tagName === "BUTTON" && n.textContent === "Copy SSH Attach" && !n.classList.contains("hidden"));
  if (!sshBtn) throw new Error("Missing visible Copy SSH Attach button for remote worker");
  copied.length = 0; sshBtn.dispatch("click"); await new Promise((r) => setTimeout(r, 10));
  if (copied[0] !== "ssh -t laptop-node 'cd '\\''/srv/my repo/.worktrees/fleet-flt-1-worker-gpu'\\'' && exec \"$SHELL\" -l'") throw new Error("SSH attach mismatch: " + copied[0]);

  const mergeBtn = walk(byId["ov-harvests"]).find((n) => n.tagName === "BUTTON" && n.textContent === "Copy GPG Merge");
  copied.length = 0; mergeBtn.dispatch("click"); await new Promise((r) => setTimeout(r, 10));
  if (copied[0] !== "git merge --no-ff -S refs/remotes/fleet/flt-1/worker-gpu") throw new Error("GPG merge cmd mismatch");

  // Plan object normalization + Wave 8A resolved_node/m.hw fallback
  app.applySnapshot({
    ...SNAP, etag: "etag-plan-1",
    plan: { goal: { title: "3-Node Smoke", summary: "Verify 3 nodes" }, tasks: { "deck-check": { title: "Check PATH", node: "steamdeck", status: "done" }, "worker-gpu": {} }, threads: [{ id: "t-s", title: "Probes", goal: { summary: "Cross-node" }, tasks: ["deck-check", "worker-gpu"] }] },
    nodes: [{ alias: "laptop", is_local: true, role: "anchor", reachable: true, gpu: "AMD Radeon 780M", ram_used_mb: 10240, ram_total_mb: 32768, cpu_load: "0.42" }],
    members: [{ name: "coordinator", node_alias: "anchor", host_label: "anchor", resolved_node: "laptop", hw: { gpu: "AMD Radeon 780M", ram_used_mb: 10240, ram_total_mb: 32768, cpu_load: "0.42", reachable: true }, role: "coordinator", ring: "ring1", transport: "local", state: "working", local: 1 }],
  });
  const taskDescs = walk(byId["ov-threads"]).filter((n) => n.classList && n.classList.contains("task-desc")).map((n) => n.textContent);
  if (!taskDescs.includes("Check PATH · @steamdeck · [done]")) throw new Error("Plan task normalization failed: " + JSON.stringify(taskDescs));
  const anchorHwEl = walk(byId["members-list"]).find((n) => n.classList && n.classList.contains("host-hw"));
  if (!anchorHwEl || !anchorHwEl.textContent.includes("AMD Radeon 780M")) throw new Error("Anchor resolved_node hw fallback failed: " + anchorHwEl?.textContent);

  // Wave 12 Fix #3a: Graph mode anchor/local dedup (never duplicate anchor + desktop Idle node)
  const dedupSnap = {
    nodes: [
      { alias: "desktop", is_local: true, role: "anchor", ring: "ring1", reachable: true, gpu: "RX 6600 XT" },
      { alias: "laptop", role: "worker", ring: "ring3", reachable: true, gpu: "RTX 3050" },
    ],
    members: [
      { name: "coordinator", node_alias: "anchor", host_label: "anchor", local: 1, role: "coordinator", ring: "ring1", state: "working" },
      { name: "local-helper", node_alias: "local", host_label: "local", local: 1, role: "worker", ring: "ring1", state: "working" },
      { name: "laptop-lead", node_alias: "laptop", host_label: "laptop", local: 0, role: "worker", ring: "ring3", state: "working" },
    ],
    messages: [],
  };
  const dedupModel = computeTopologyModel(dedupSnap);
  const r1Hosts = dedupModel.clusters.filter((c) => c.ringId === "ring1").map((c) => c.host);
  if (r1Hosts.length !== 1 || r1Hosts[0] !== "desktop") throw new Error("Graph anchor dedup failed, Ring 1 hosts: " + JSON.stringify(r1Hosts));
  const dedupSvg = mkNode("svg", "dedup-graph", SVG_NS);
  renderFleetGraph(dedupSvg, dedupSnap, { doc });
  if (collectText(dedupSvg).includes("Idle node")) throw new Error("Graph duplicated desktop as Idle node");

  // Wave 12 Fix #3b: Overview done count for killed+done & fleet=done, plus live formatTaskDesc state
  if (formatTaskDesc({ title: "Patch Hive", node: "laptop", status: "working" }, { name: "w1", state: "stopped" }, "stopped") !== "Patch Hive · @laptop · [stopped]") {
    throw new Error("formatTaskDesc printed stale [working] instead of live [stopped]");
  }
  if (formatTaskDesc({ title: "Patch Hive", node: "laptop", status: "working" }, { name: "w1", state: "killed" }, "killed") !== "Patch Hive · @laptop · [killed]") {
    throw new Error("formatTaskDesc printed stale [working] instead of live [killed]");
  }
  app.applySnapshot({
    ...SNAP, etag: "etag-done-1",
    fleet: { fleet_id: "flt-1", title: "Done Count Test", status: "active" },
    fleets: [{ fleet_id: "flt-1", title: "Done Count Test", status: "active" }],
    plan: {
      goal: { title: "Done Count", line: "Verify killed+done" },
      tasks: {
        "worker-a": { title: "Task A", node: "laptop", status: "working" },
        "worker-b": { title: "Task B", node: "deck", status: "working" },
      },
      threads: [{ id: "t-done", title: "Tasks", tasks: ["worker-a", "worker-b"] }],
    },
    members: [
      { name: "worker-a", node_alias: "laptop", state: "killed", role: "worker", ring: "ring3" },
      { name: "worker-b", node_alias: "deck", state: "killed", role: "worker", ring: "ring3" },
    ],
    messages: [{ seq: 1, agent: "worker-a", kind: "done", text: "@coordinator [done] finished" }],
  });
  if (!collectText(byId["ov-goal"]).includes("1/2")) throw new Error("Overview did not count killed+done worker-a as 1/2: " + collectText(byId["ov-goal"]));
  const goalWorkHidden = walk(byId["ov-goal"]).find((n) => n.classList && n.classList.contains("goal-working-pill"));
  if (!goalWorkHidden || !goalWorkHidden.classList.contains("hidden")) throw new Error("Overview working pill stayed visible with 0 active workers");
  const liveDescs = walk(byId["ov-threads"]).filter((n) => n.classList && n.classList.contains("task-desc")).map((n) => n.textContent);
  if (liveDescs.some((t) => t.includes("[working]"))) throw new Error("Overview printed stale static [working] status: " + JSON.stringify(liveDescs));
  // When fleet.status === "done", both killed tasks count as completed (2/2)
  app.applySnapshot({
    ...SNAP, etag: "etag-done-2",
    fleet: { fleet_id: "flt-1", title: "Done Count Test", status: "done" },
    fleets: [{ fleet_id: "flt-1", title: "Done Count Test", status: "done" }],
    plan: {
      goal: { title: "Done Count", line: "Verify fleet done" },
      tasks: { "worker-a": { title: "Task A", status: "working" }, "worker-b": { title: "Task B", status: "working" } },
      threads: [{ id: "t-done", title: "Tasks", tasks: ["worker-a", "worker-b"] }],
    },
    members: [
      { name: "worker-a", node_alias: "laptop", state: "killed", role: "worker", ring: "ring3" },
      { name: "worker-b", node_alias: "deck", state: "killed", role: "worker", ring: "ring3" },
    ],
    messages: [],
  });
  if (!collectText(byId["ov-goal"]).includes("2/2")) throw new Error("Overview did not count killed workers on done fleet as 2/2: " + collectText(byId["ov-goal"]));

  // Wave 12 Fix #5: Observable Direct Fleet-to-Fleet Peer Comms (Hive + Graph + Board)
  const peerSnap = {
    ...SNAP, etag: "etag-peer-1",
    fleet: { fleet_id: "flt-peer", title: "Peer Mesh", status: "active" },
    fleets: [{ fleet_id: "flt-peer", title: "Peer Mesh", status: "active" }],
    messages: [
      { seq: 10, agent: "coordinator", node_alias: "anchor-node", channel: "main", text: "@worker-gpu start", mentions: ["worker-gpu"] },
      { seq: 11, agent: "worker-cloud", node_alias: "cloud-4b", channel: "main", text: "@worker-gpu ready for sync", mentions: ["worker-gpu"] },
      { seq: 12, agent: "worker-gpu", node_alias: "laptop-node", channel: "main", direct_peer: true, relay_latency_ms: 14.2, text: "@worker-cloud @coordinator artifacts pushed", mentions: ["worker-cloud", "coordinator"], peer_targets: ["worker-cloud"] },
    ],
  };
  app.applySnapshot(peerSnap);
  app.switchTab("board");
  const peerCard12 = byId["feed"].querySelector('[data-seq="12"]');
  const peerBadge12 = walk(peerCard12).find((n) => n.classList && n.classList.contains("pill-peer"));
  if (!peerBadge12 || peerBadge12.textContent !== "direct · 14ms") throw new Error("Board missing direct · 14ms pill-peer badge: " + peerBadge12?.textContent);
  const peerCard11 = byId["feed"].querySelector('[data-seq="11"]');
  const peerBadge11 = walk(peerCard11).find((n) => n.classList && n.classList.contains("pill-peer"));
  if (!peerBadge11 || peerBadge11.textContent !== "direct") throw new Error("Board missing inferred direct pill-peer badge: " + peerBadge11?.textContent);
  const coordCard10 = byId["feed"].querySelector('[data-seq="10"]');
  if (walk(coordCard10).some((n) => n.classList && n.classList.contains("pill-peer"))) throw new Error("Coordinator message falsely tagged pill-peer");

  app.switchTab("graph");
  app.setTopologyView("hive");
  const hivePeerNodes = walk(byId["hive-svg"]);
  const hivePeerEdge = hivePeerNodes.find((n) => n.getAttribute && n.getAttribute("data-edge") === "worker-gpu->worker-cloud");
  if (!hivePeerEdge || hivePeerEdge.getAttribute("data-pulse-kind") !== "direct_peer" || hivePeerEdge.getAttribute("marker-end") !== "url(#hive-arr-peer)") {
    throw new Error("Hive direct_peer edge missing marker/pulseKind");
  }
  const hivePeerPill12 = hivePeerNodes.find((n) => n.getAttribute && n.getAttribute("data-peer-edge") === "worker-gpu->worker-cloud");
  if (!hivePeerPill12 || !collectText(hivePeerPill12).includes("direct · 14ms")) throw new Error("Hive missing direct · 14ms edge midpoint pill: " + (hivePeerPill12 && collectText(hivePeerPill12)));
  const hivePeerPill11 = hivePeerNodes.find((n) => n.getAttribute && n.getAttribute("data-peer-edge") === "worker-cloud->worker-gpu");
  if (!hivePeerPill11 || !collectText(hivePeerPill11).includes("direct ×1")) throw new Error("Hive missing direct ×1 inferred peer pill: " + (hivePeerPill11 && collectText(hivePeerPill11)));
  const hivePeerPackets = hivePeerNodes.filter((n) => n.classList && n.classList.contains("hive-packet"));
  if (hivePeerPackets.length !== 2 || !hivePeerPackets.some((n) => n.classList.contains("hive-packet-echo"))) {
    throw new Error("Hive direct_peer edge did not render dual-pulse burst packets: " + hivePeerPackets.length);
  }
  // Multi-mention regression: @worker-cloud @coordinator must NOT classify worker-gpu->coordinator as direct_peer
  const hiveCoordEdge = hivePeerNodes.find((n) => n.getAttribute && n.getAttribute("data-edge") === "worker-gpu->coordinator");
  if (!hiveCoordEdge || hiveCoordEdge.getAttribute("data-pulse-kind") === "direct_peer" || hiveCoordEdge.getAttribute("marker-end") === "url(#hive-arr-peer)") {
    throw new Error("Hive misclassified multi-mention worker->coordinator edge as direct_peer: " + hiveCoordEdge?.getAttribute("data-pulse-kind"));
  }
  if (hivePeerNodes.some((n) => n.getAttribute && n.getAttribute("data-peer-edge") === "worker-gpu->coordinator")) {
    throw new Error("Hive rendered a direct peer pill on worker->coordinator edge");
  }

  app.setTopologyView("graph");
  const graphPeerNodes = walk(byId["fleet-graph"]);
  const graphPeerEdge = graphPeerNodes.find((n) => n.getAttribute && n.getAttribute("data-edge") === "worker-gpu->worker-cloud");
  if (!graphPeerEdge || graphPeerEdge.getAttribute("data-pulse-kind") !== "direct_peer" || graphPeerEdge.getAttribute("marker-end") !== "url(#arr-peer)") {
    throw new Error("Graph direct_peer edge missing #arr-peer marker or pulseKind");
  }
  const graphCoordEdge = graphPeerNodes.find((n) => n.getAttribute && n.getAttribute("data-edge") === "worker-gpu->coordinator");
  if (!graphCoordEdge || graphCoordEdge.getAttribute("data-pulse-kind") === "direct_peer" || graphCoordEdge.getAttribute("marker-end") === "url(#arr-peer)") {
    throw new Error("Graph misclassified multi-mention worker->coordinator edge as direct_peer: " + graphCoordEdge?.getAttribute("data-pulse-kind"));
  }
  if (graphPeerNodes.some((n) => n.getAttribute && n.getAttribute("data-peer-edge") === "worker-gpu->coordinator")) {
    throw new Error("Graph rendered a direct peer pill on worker->coordinator edge");
  }
  // @all broadcast regression with expandAll=true: broadcast-only targets (including non-coordinators) stay "broadcast", only explicit peer targets become "direct_peer"
  const viaAllSnap = {
    ...peerSnap,
    members: [...peerSnap.members, { name: "worker-aux", node_alias: "laptop-node", role: "worker", ring: "ring3", state: "waiting" }],
    messages: [{ seq: 20, agent: "worker-gpu", direct_peer: true, all: true, mentions: ["worker-cloud"], peer_targets: ["worker-cloud"], text: "@worker-cloud @all sync" }],
  };
  const viaAllHive = computeHiveModel(viaAllSnap, { expandAll: true });
  const viaAllPeerE = viaAllHive.edges.find((e) => e.key === "worker-gpu->worker-cloud");
  const viaAllBcastCoord = viaAllHive.edges.find((e) => e.key === "worker-gpu->coordinator");
  const viaAllBcastAux = viaAllHive.edges.find((e) => e.key === "worker-gpu->worker-aux");
  if (viaAllPeerE?.pulseKind !== "direct_peer" || viaAllBcastCoord?.pulseKind !== "broadcast" || viaAllBcastAux?.pulseKind !== "broadcast") {
    throw new Error("Hive expandAll misclassified explicit peer vs @all broadcast: " + JSON.stringify(viaAllHive.edges));
  }
  const viaAllGraph = computeTopologyModel(viaAllSnap, { expandAll: true });
  const gViaAllPeerE = viaAllGraph.edges.find((e) => e.key === "worker-gpu->worker-cloud");
  const gViaAllBcastCoord = viaAllGraph.edges.find((e) => e.key === "worker-gpu->coordinator");
  const gViaAllBcastAux = viaAllGraph.edges.find((e) => e.key === "worker-gpu->worker-aux");
  if (gViaAllPeerE?.pulseKind !== "direct_peer" || gViaAllBcastCoord?.pulseKind !== "broadcast" || gViaAllBcastAux?.pulseKind !== "broadcast") {
    throw new Error("Graph expandAll misclassified explicit peer vs @all broadcast: " + JSON.stringify(viaAllGraph.edges));
  }
  const graphPeerPill = graphPeerNodes.find((n) => n.getAttribute && n.getAttribute("data-peer-edge") === "worker-gpu->worker-cloud");
  if (!graphPeerPill || !collectText(graphPeerPill).includes("direct · 14ms")) throw new Error("Graph missing direct · 14ms midpoint pill");
  const graphPeerPackets = graphPeerNodes.filter((n) => n.classList && n.classList.contains("graph-packet"));
  if (graphPeerPackets.length !== 2) throw new Error("Graph direct_peer edge did not render dual packets: " + graphPeerPackets.length);

  // Wave 12 Fix #2: Auto-Follow Active Fleet + #fleet-select sort + userPinnedFleet + loop guard
  fetchCalls.length = 0;
  const staleDoneSnap = {
    etag: "etag-done-old",
    fleet: { fleet_id: "flt-old", title: "Old Completed", status: "done" },
    fleets: [
      { fleet_id: "flt-old", title: "Old Completed", status: "done", updated_at: "2026-12-24 10:00:00" },
      { fleet_id: "flt-act-older", title: "Active Older", status: "active", updated_at: "2026-12-25 10:00:00" },
      { fleet_id: "flt-act-newest", title: "Wave 12 Live", status: "active", updated_at: "2026-12-26 10:00:00" },
    ],
    members: [], messages: [],
  };
  nextResponse = staleDoneSnap; // Deliberately return stale snapshot to verify infinite-loop guard!
  app.applySnapshot(staleDoneSnap);
  await new Promise((r) => setTimeout(r, 15));
  const optValues = byId["fleet-select"].children.map((o) => o.value);
  if (JSON.stringify(optValues) !== JSON.stringify(["flt-act-newest", "flt-act-older", "flt-old"])) {
    throw new Error("#fleet-select options not sorted active-newest-first: " + JSON.stringify(optValues));
  }
  if (!byId["toast"].textContent.includes("Switched to active fleet: Wave 12 Live")) {
    throw new Error("Missing auto-switch toast: " + byId["toast"].textContent);
  }
  const autoFetches = fetchCalls.filter((c) => c.url.includes("fleet_id=flt-act-newest"));
  if (autoFetches.length !== 1) throw new Error("Auto-switch did not poll exactly once (loop guard check): " + autoFetches.length);

  // Manually select non-active fleet -> userPinnedFleet = true -> must NOT auto-switch
  fetchCalls.length = 0;
  byId["fleet-select"].value = "flt-old";
  byId["fleet-select"].dispatch("change");
  await new Promise((r) => setTimeout(r, 15));
  if (app.state.userPinnedFleet !== true) throw new Error("Manual selection of non-active fleet did not set userPinnedFleet=true");
  if (fetchCalls.some((c) => c.url.includes("fleet_id=flt-act-newest"))) throw new Error("Pinned non-active fleet unexpectedly auto-switched");

  // Manually select active fleet -> resets userPinnedFleet = false; unchanged:true with newer active fleet auto-switches
  byId["fleet-select"].value = "flt-act-newest";
  byId["fleet-select"].dispatch("change");
  await new Promise((r) => setTimeout(r, 15));
  if (app.state.userPinnedFleet !== false) throw new Error("Manual selection of active fleet did not reset userPinnedFleet=false");
  fetchCalls.length = 0;
  nextResponse = { unchanged: true };
  app.applySnapshot({
    unchanged: true,
    fleet: { fleet_id: "flt-act-newest", title: "Wave 12 Live", status: "done" },
    fleets: [
      { fleet_id: "flt-act-v2", title: "Wave 13 Live", status: "active", updated_at: "2026-12-27 10:00:00" },
      { fleet_id: "flt-act-newest", title: "Wave 12 Live", status: "done", updated_at: "2026-12-26 10:00:00" },
    ],
  });
  await new Promise((r) => setTimeout(r, 15));
  if (!fetchCalls.some((c) => c.url.includes("fleet_id=flt-act-v2"))) throw new Error("unchanged:true snapshot with new active fleet did not auto-switch");

  // Wave 12.1 Fix #1: Local headless_stream monitor lands in ring1 (Hive + Graph) with zero dangling edges & ring:host pod keys
  const monSnap = {
    fleet: { fleet_id: "flt-mon", title: "Monitor Ring1", status: "active" },
    nodes: [
      { alias: "desktop", is_local: true, role: "anchor", ring: "ring1", reachable: true, gpu: "RX 6600 XT" },
      { alias: "laptop", is_local: false, role: "worker", ring: "ring3", reachable: true, gpu: "RTX 3050" },
    ],
    members: [
      { name: "coordinator", node_alias: "anchor", host_label: "anchor", local: 1, role: "coordinator", ring: "ring1", transport: "local", state: "working" },
      { name: "monitor", node_alias: "desktop", host_label: "desktop", local: 1, role: "monitor", ring: "ring3", transport: "headless_stream", state: "working" },
      { name: "laptop-w", node_alias: "laptop", host_label: "laptop", local: 0, role: "worker", ring: "ring3", transport: "headless_stream", state: "working" },
    ],
    messages: [
      { seq: 1, agent: "monitor", text: "@coordinator @laptop-w heartbeat ok", mentions: ["coordinator", "laptop-w"] },
    ],
  };
  const monHive = computeHiveModel(monSnap);
  const deskPods = monHive.pods.filter((p) => p.host === "desktop");
  if (deskPods.length !== 1 || deskPods[0].ringId !== "ring1") throw new Error("Hive duplicated or misrouted desktop pod: " + JSON.stringify(deskPods.map((p) => ({ r: p.ringId, h: p.host }))));
  if (!deskPods[0].leads.some((l) => l.name === "monitor")) throw new Error("Hive did not place local headless_stream monitor in ring1 desktop pod");
  const monSvg = mkNode("svg", "mon-hive", SVG_NS);
  const monCtrl = createHiveController({ doc, win, svg: monSvg });
  monCtrl.update(monSnap);
  const monNodes = walk(monSvg);
  const renderedMembers = new Set(monNodes.map((n) => n.getAttribute?.("data-member")).filter(Boolean));
  if (!renderedMembers.has("monitor") || !renderedMembers.has("coordinator") || !renderedMembers.has("laptop-w")) throw new Error("Missing rendered members in monitor Hive");
  const renderedPodKeys = monNodes.filter((n) => n.getAttribute?.("data-pod")).map((n) => n.getAttribute("data-key"));
  if (!renderedPodKeys.includes("ring1:desktop") || !renderedPodKeys.includes("ring3:laptop")) throw new Error("Hive podsG not keyed by ringId:host: " + JSON.stringify(renderedPodKeys));
  for (const edgeNode of monNodes.filter((n) => n.getAttribute?.("data-edge"))) {
    const [ef, et] = edgeNode.getAttribute("data-edge").split("->");
    if (!renderedMembers.has(ef) || !renderedMembers.has(et)) throw new Error("Dangling Hive edge: " + edgeNode.getAttribute("data-edge"));
  }
  monCtrl.destroy();
  const monGraph = computeTopologyModel(monSnap);
  const gDeskClusters = monGraph.clusters.filter((c) => c.host === "desktop");
  if (gDeskClusters.length !== 1 || gDeskClusters[0].ringId !== "ring1" || !gDeskClusters[0].members.some((m) => m.name === "monitor")) {
    throw new Error("Graph misrouted local headless_stream monitor: " + JSON.stringify(gDeskClusters));
  }

  // Wave 12.1 Fix #3: is-live-work only on working pods, retired sub-worker hygiene, done-fleet non-auto-expand, coordinator·coor suppression
  const killedList = Array.from({ length: 12 }, (_, i) => ({ name: `old-w${i + 1}`, role: "worker", state: "killed", steps: i + 1 }));
  const stoppedList = Array.from({ length: 5 }, (_, i) => ({ name: `done-w${i + 1}`, role: "worker", state: "stopped", steps: i + 1 }));
  const hySnap = {
    fleet: { fleet_id: "flt-hy", title: "Hygiene Fleet", status: "active" },
    nodes: [
      { alias: "desktop", is_local: true, role: "anchor", ring: "ring1", reachable: true },
      { alias: "laptop", is_local: false, role: "worker", ring: "ring3", reachable: true },
      { alias: "deck", is_local: false, role: "worker", ring: "ring3", reachable: true },
    ],
    members: [
      {
        name: "coordinator", node_alias: "desktop", local: 1, role: "coordinator", ring: "ring1", state: "working",
        sub_swarm: {
          swarm_id: "sw-hy", head: 20, active_count: 2, total_count: 20,
          workers: [
            { name: "coordinator", role: "coordinator", state: "working", steps: 9 },
            { name: "sub-live", role: "worker", state: "working", steps: 4 },
            { name: "sub-qa", role: "verifier", state: "stopped", steps: 3 },
            ...stoppedList,
            ...killedList,
          ],
        },
      },
      {
        name: "laptop-done", node_alias: "laptop", local: 0, role: "worker", ring: "ring3", state: "stopped",
        sub_swarm: { swarm_id: "sw-lap", head: 5, active_count: 0, total_count: 2, workers: [{ name: "lap-old-1", role: "worker", state: "killed", steps: 2 }, { name: "lap-old-2", role: "worker", state: "stopped", steps: 3 }] },
      },
    ],
    messages: [],
  };
  const hySvg = mkNode("svg", "hy-hive", SVG_NS), hyHideKilled = mkNode("input", "hy-hk");
  const hyCtrl = createHiveController({ doc, win, svg: hySvg, hideKilled: hyHideKilled });
  hyCtrl.update(hySnap);
  const hyNodes = walk(hySvg);
  const hyDeskPod = hyNodes.find((n) => n.getAttribute?.("data-pod") === "desktop");
  const hyLapPod = hyNodes.find((n) => n.getAttribute?.("data-pod") === "laptop");
  const hyDeckPod = hyNodes.find((n) => n.getAttribute?.("data-pod") === "deck");
  if (!hyDeskPod?.classList.contains("is-live-work")) throw new Error("Working desktop pod missing is-live-work");
  if (hyLapPod?.classList.contains("is-live-work") || hyLapPod?.classList.contains("is-working")) throw new Error("Idle/stopped laptop pod falsely got is-live-work");
  if (hyDeckPod?.classList.contains("is-live-work") || hyDeckPod?.classList.contains("is-working")) throw new Error("Idle deck pod falsely got is-live-work");
  const hyPills = hyNodes.filter((n) => n.classList?.contains("hive-worker-pill") && n.getAttribute?.("data-subworker"));
  if (hyPills.length > 8) throw new Error("Non-focused pod rendered >8 sub-worker pills: " + hyPills.length);
  if (hyPills.some((n) => n.classList.contains("hive-state-killed"))) throw new Error("Non-focused pod rendered killed sub-worker pills by default");
  if (hyPills.some((n) => n.getAttribute("data-pod") === "laptop")) throw new Error("Stopped laptop lead should stay collapsed, not render worker pills");
  const retiredBadge = hyNodes.find((n) => n.getAttribute?.("data-retired-badge") === "1");
  if (!retiredBadge || !collectText(retiredBadge).includes("+12 retired")) throw new Error("Missing +12 retired badge: " + (retiredBadge && collectText(retiredBadge)));
  const coordSubPill = hyPills.find((n) => n.getAttribute("data-subworker") === "coordinator");
  if (!coordSubPill || collectText(coordSubPill).includes("·coor") || !collectText(coordSubPill).includes("coordinator")) {
    throw new Error("Redundant coordinator·coor pill text not suppressed: " + (coordSubPill && collectText(coordSubPill)));
  }
  const hySubNames = hyPills.map((n) => n.getAttribute("data-subworker"));
  if (hySubNames.length !== 6 || !hySubNames.includes("done-w5") || hySubNames.includes("sub-qa") || hySubNames.includes("done-w1")) {
    throw new Error("Expected 2 live + 4 most recent stopped pills (6 total), got: " + JSON.stringify(hySubNames));
  }
  // Clicking +12 retired badge focuses desktop pod and reveals retired killed workers when hideKilled is unchecked
  retiredBadge.dispatch("click");
  const focusedPills = walk(hySvg).filter((n) => n.classList?.contains("hive-worker-pill") && n.getAttribute?.("data-subworker"));
  if (!focusedPills.some((n) => n.getAttribute("data-subworker") === "old-w1")) throw new Error("Focused pod with hideKilled=false did not reveal retired sub-workers");
  const focusedQa = focusedPills.find((n) => n.getAttribute("data-subworker") === "sub-qa");
  if (!focusedQa || !collectText(focusedQa).includes("sub-qa·veri")) throw new Error("Informative sub-qa·veri role tag missing: " + (focusedQa && collectText(focusedQa)));
  // With hideKilled=true, even focused pod hides killed sub-workers
  hyHideKilled.checked = true;
  hyCtrl.update(hySnap);
  if (walk(hySvg).some((n) => n.classList?.contains("hive-worker-pill") && n.getAttribute?.("data-subworker") === "old-w1")) throw new Error("Focused pod with hideKilled=true leaked killed sub-worker");
  hyCtrl.destroy();
  // Closed/done fleet must NOT auto-expand dead/stopped leads unless focused or zoomed
  const doneFleetModel = computeHiveModel({
    ...hySnap,
    fleet: { fleet_id: "flt-done", title: "Closed Fleet", status: "done" },
    members: [{ name: "coordinator", node_alias: "desktop", local: 1, role: "coordinator", ring: "ring1", state: "stopped", sub_swarm: { swarm_id: "sw-d", head: 10, active_count: 1, total_count: 4, workers: [{ name: "w1", role: "worker", state: "stopped", steps: 2 }, { name: "w2", role: "worker", state: "killed", steps: 1 }] } }],
  });
  if (doneFleetModel.pods[0].leads[0].subExpanded !== false) throw new Error("Stopped lead on done fleet auto-expanded without focus/zoom");
  if (doneFleetModel.pods[0].working !== false) throw new Error("Done fleet pod with no working leads/subs marked working");

  // Wave 12.1 Fix #4: Board messages start collapsed, toggle expand/collapse, Expand all/Collapse all, jumpToSeq auto-expands
  app.applySnapshot({
    ...SNAP, etag: "etag-collapse-1",
    fleet: { fleet_id: "flt-col", title: "Collapse Test", status: "active" },
    fleets: [{ fleet_id: "flt-col", title: "Collapse Test", status: "active" }],
    messages: [
      { seq: 101, agent: "coordinator", channel: "main", text: "Line 1\nLine 2\nLine 3 long brief body" },
      { seq: 102, agent: "worker-gpu", channel: "main", text: "@coordinator [done] see #101\nDetailed output line 2\nLine 3" },
    ],
  });
  app.switchTab("board");
  const c101 = byId["feed"].querySelector('[data-seq="101"]');
  const c102 = byId["feed"].querySelector('[data-seq="102"]');
  if (!c101?.classList.contains("is-collapsed") || c101.getAttribute("aria-expanded") !== "false") throw new Error("Message #101 did not start collapsed");
  if (!c102?.classList.contains("is-collapsed") || c102.getAttribute("aria-expanded") !== "false") throw new Error("Message #102 did not start collapsed");
  if (byId["f-expand-msgs"].textContent !== "Expand all" || byId["f-expand-msgs"].getAttribute("aria-pressed") !== "false") throw new Error("Expand all button wrong initial state");
  // Click card #101 -> expands #101 only
  c101.dispatch("click");
  if (c101.classList.contains("is-collapsed") || c101.getAttribute("aria-expanded") !== "true") throw new Error("Clicking #101 did not expand card");
  if (!c102.classList.contains("is-collapsed")) throw new Error("Clicking #101 unexpectedly expanded #102");
  // Clicking agent button inside #102 must NOT toggle #102 collapse state
  const agBtn102 = walk(c102).find((n) => n.classList?.contains("msg-agent"));
  c102.dispatch("click", { target: agBtn102 });
  if (!c102.classList.contains("is-collapsed")) throw new Error("Clicking agent button inside #102 toggled collapse state");
  // Clicking chevron button on #101 collapses #101 back
  const chev101 = walk(c101).find((n) => n.classList?.contains("msg-chev"));
  if (!chev101 || chev101.getAttribute("aria-expanded") !== "true") throw new Error("Missing expanded chevron on #101");
  chev101.dispatch("click");
  if (!c101.classList.contains("is-collapsed") || chev101.getAttribute("aria-expanded") !== "false") throw new Error("Clicking chevron did not collapse #101");
  // Expand all / Collapse all toggle button (+ single-card collapse while Expand all is active)
  byId["f-expand-msgs"].dispatch("click");
  if (byId["f-expand-msgs"].textContent !== "Collapse all" || byId["f-expand-msgs"].getAttribute("aria-pressed") !== "true") throw new Error("Expand all button did not flip to Collapse all");
  if (c101.classList.contains("is-collapsed") || c102.classList.contains("is-collapsed")) throw new Error("Expand all did not expand all message cards");
  c101.dispatch("click");
  if (!c101.classList.contains("is-collapsed") || c102.classList.contains("is-collapsed") || byId["f-expand-msgs"].textContent !== "Expand all") {
    throw new Error("Collapsing single card from Expand all mode did not preserve sibling or flip button");
  }
  byId["f-expand-msgs"].dispatch("click");
  byId["f-expand-msgs"].dispatch("click");
  if (byId["f-expand-msgs"].textContent !== "Expand all" || !c101.classList.contains("is-collapsed") || !c102.classList.contains("is-collapsed")) throw new Error("Collapse all did not collapse all message cards");
  // jumpToSeq(102) auto-expands target card #102 immediately even when already rendered
  app.jumpToSeq(102);
  if (c102.classList.contains("is-collapsed") || c102.getAttribute("aria-expanded") !== "true" || !c102.classList.contains("is-highlight")) {
    throw new Error("jumpToSeq(102) did not auto-expand and highlight target message card");
  }
  if (!c101.classList.contains("is-collapsed")) throw new Error("jumpToSeq(102) unexpectedly expanded #101");

  // Wave 13 QA fixes: trunc(), ?theme=light + #theme-toggle + localStorage, Live · Poll, done goal ring + dot-done + suppressed sub working pill,
  // desktop (anchor) naming, st step units, non-overlapping direct pill & Graph sub/step/curve coords, drawer scrollTop=0, collapsed \n\n trim, Copied! feedback
  if (trunc("NVIDIA GeForce RTX 3050 Mobile", 11) !== "NVIDIA GeF…") throw new Error("trunc ellipsis mismatch: " + trunc("NVIDIA GeForce RTX 3050 Mobile", 11));
  if (trunc("short", 11) !== "short") throw new Error("trunc modified short string");
  if (fmtHostLabel("anchor", "desktop", "desktop") !== "desktop (local)") throw new Error("fmtHostLabel anchor failed");
  if (fmtHostLabel("desktop", "", "desktop") !== "desktop (local)") throw new Error("fmtHostLabel local desktop failed");
  if (fmtHostLabel("laptop", "", "desktop") !== "laptop") throw new Error("fmtHostLabel remote failed");

  // ?theme=light query param boots in light theme even when Desktop host pre-set dark --background and styleObserver fires on colorScheme write
  const lightDom = createBoardDom("?token=tok_l&theme=light");
  lightDom.doc.documentElement.style.setProperty("--background", "#1e1e1e");
  const lightBridge = createFleetBridge(lightDom.win, lightDom.doc, mockFetch);
  lightDom.observers.forEach((o) => o.trigger());
  if (lightDom.doc.documentElement.dataset.theme !== "light" || lightDom.doc.documentElement.dataset.themeUser !== "light" || lightBridge.getTheme() !== "light") {
    throw new Error("?theme=light reverted under pre-set dark --background + MutationObserver");
  }
  const lightApp = createFleetBoardApp({ doc: lightDom.doc, win: lightDom.win, bridge: lightBridge, autoPoll: false });
  if (lightDom.byId["theme-toggle"].textContent !== "Dark" || lightDom.byId["theme-toggle"].getAttribute("aria-pressed") !== "true") {
    throw new Error("theme-toggle initial light label mismatch: " + lightDom.byId["theme-toggle"].textContent);
  }
  lightDom.byId["theme-toggle"].dispatch("click");
  lightDom.observers.forEach((o) => o.trigger());
  if (lightDom.doc.documentElement.dataset.theme !== "dark" || lightDom.lsStore["agyis_fleet_theme"] !== "dark" || lightDom.byId["theme-toggle"].textContent !== "Light") {
    throw new Error("theme-toggle did not flip to dark & persist localStorage");
  }
  lightDom.byId["theme-toggle"].dispatch("click");
  lightDom.observers.forEach((o) => o.trigger());
  if (lightDom.doc.documentElement.dataset.theme !== "light" || lightDom.doc.documentElement.dataset.themeUser !== "light") {
    throw new Error("setTheme('light') reverted when styleObserver fired under dark --background");
  }
  lightApp.destroy(); lightBridge.destroy();

  // localStorage theme restores on fresh boot even when host pre-set dark --background and styleObserver fires
  const lsDom = createBoardDom("?token=tok_ls");
  lsDom.doc.documentElement.style.setProperty("--background", "#1e1e1e");
  lsDom.lsStore["agyis_fleet_theme"] = "light";
  const lsBridge = createFleetBridge(lsDom.win, lsDom.doc, mockFetch);
  lsDom.observers.forEach((o) => o.trigger());
  if (lsDom.doc.documentElement.dataset.theme !== "light" || lsDom.doc.documentElement.dataset.themeUser !== "light") {
    throw new Error("localStorage light theme reverted under pre-set dark --background + MutationObserver");
  }
  lsBridge.destroy();

  // Overview done fleet: emerald goal-ring-fg.is-done, suppressed sub working pill even with stale active_count, dot-done vs dot-killed
  app.applySnapshot({
    etag: "etag-w13-done",
    fleet: { fleet_id: "flt-w13-d", title: "Closed Wave", status: "done" },
    fleets: [{ fleet_id: "flt-w13-d", title: "Closed Wave", status: "done" }],
    nodes: [{ alias: "desktop", is_local: true, role: "anchor", ring: "ring1", reachable: true, gpu: "AMD Radeon RX 6600 XT" }],
    plan: {
      goal: { title: "Closed Goal", line: "All finished" },
      tasks: { "w-ok": "Done work", "w-stop": "Stopped work" },
      threads: [{ id: "t-w13", title: "Done Thread", tasks: ["w-ok", "w-stop"] }],
    },
    members: [
      { name: "coordinator", node_alias: "anchor", host_label: "anchor", resolved_node: "desktop", local: 1, role: "coordinator", ring: "ring1", state: "stopped", sub_swarm: { swarm_id: "sw-stale", active_count: 6, total_count: 10 } },
      { name: "w-ok", node_alias: "laptop", state: "killed", role: "worker", ring: "ring3" },
      { name: "w-stop", node_alias: "steamdeck", state: "stopped", role: "worker", ring: "ring3" },
    ],
    messages: [
      { seq: 29, agent: "coordinator", node_alias: "anchor", channel: "main", text: "\n\n@all Heading line\n\nSecond paragraph content\nThird line" },
    ],
  });
  const doneRing = walk(byId["ov-goal"]).find((n) => n.classList?.contains("goal-ring-fg"));
  if (!doneRing || !doneRing.classList.contains("is-done")) throw new Error("Done fleet goal-ring-fg missing .is-done emerald class");
  const doneWorkPill = walk(byId["ov-goal"]).find((n) => n.classList?.contains("goal-working-pill"));
  if (!doneWorkPill || !doneWorkPill.classList.contains("hidden")) throw new Error("Done fleet failed to suppress N sub working pill");
  const doneDots = walk(byId["ov-threads"]).filter((n) => n.classList?.contains("dot"));
  if (doneDots.length !== 2 || !doneDots.every((d) => d.classList.contains("dot-done"))) {
    throw new Error("Done fleet Plan Threads dots were not emerald dot-done: " + JSON.stringify(doneDots.map((d) => d.className)));
  }

  // Unified desktop (local) host label in Members & Board + collapsed \n\n preview trim
  app.switchTab("members");
  const hostTitles = walk(byId["members-list"]).filter((n) => n.classList?.contains("host-title")).map((n) => collectText(n));
  if (!hostTitles.some((t) => t.includes("desktop (local)"))) throw new Error("Members missing unified desktop (local) title: " + JSON.stringify(hostTitles));
  app.switchTab("board");
  const card29 = byId["feed"].querySelector('[data-seq="29"]');
  if (!collectText(card29).includes("desktop (local)")) throw new Error("Board message #29 missing unified desktop (local) pill: " + collectText(card29));
  const body29 = walk(card29).find((n) => n.classList?.contains("msg-body"));
  const collapsedTxt29 = collectText(body29);
  if (collapsedTxt29.startsWith("\n") || collapsedTxt29.includes("\n\n")) throw new Error("Collapsed #29 kept blank lines: " + JSON.stringify(collapsedTxt29));
  card29.dispatch("click");
  if (!collectText(body29).includes("\n\n")) throw new Error("Expanded #29 did not restore paragraph break");

  // Inspector drawer scrollTop reset + Local Swarm meta + Host online shimmer + Raw Copy JSON transient "Copied!" feedback
  byId["inspector-drawer"].scrollTop = 240;
  app.openInspector({ kind: "lead", host: "desktop", member: app.state.snap.members[0] });
  if (byId["inspector-drawer"].scrollTop !== 0) throw new Error("openInspector() did not reset scrollTop to 0: " + byId["inspector-drawer"].scrollTop);
  const inspLeadMeta = collectText(byId["insp-meta"]);
  if (!inspLeadMeta.includes("Local Swarm: 6/10")) throw new Error("Inspector lead meta missing Local Swarm: 6/10: " + inspLeadMeta);
  if (!inspLeadMeta.includes(" tok")) throw new Error("Inspector lead meta missing non-compact tok suffix: " + inspLeadMeta);
  app.openInspector({ kind: "node", host: "desktop" });
  const inspNodeShim = collectText(byId["insp-shimmer"]);
  if (!inspNodeShim.includes("Host online")) throw new Error("Inspector online node shimmer missing Host online: " + inspNodeShim);
  byId["raw-copy"].dispatch("click");
  await new Promise((r) => setTimeout(r, 10));
  if (byId["raw-copy"].textContent !== "Copied!") throw new Error("Clicking #raw-copy did not show Copied!, got: " + byId["raw-copy"].textContent);

  // Deduplicated snapshot.sub_swarms hydration + Hive/Graph non-overlapping direct peer pills, st units, & Graph sub/step/curve spacing
  const qaTopoSnap = {
    fleet: { fleet_id: "flt-qa-topo", title: "QA Geometry", status: "active" },
    nodes: [
      { alias: "desktop", is_local: true, role: "anchor", ring: "ring1", reachable: true, gpu: "AMD Radeon RX 6600 XT", latency_ms: 0.4 },
      { alias: "steamdeck", is_local: false, role: "handheld", ring: "ring3", reachable: true, gpu: "AMD Custom GPU 0405", latency_ms: 329.0 },
      { alias: "laptop", is_local: false, role: "worker", ring: "ring3", reachable: true, gpu: "NVIDIA GeForce RTX 3050 Mobile", latency_ms: 1021.5 },
    ],
    members: [
      { name: "coordinator", node_alias: "anchor", resolved_node: "desktop", local: 1, role: "coordinator", ring: "ring1", state: "working", steps: 39, sub_swarm: { swarm_id: "sw-dedup", head: 90, active_count: 2, total_count: 84, retired_count: 82 } },
      { name: "deck-peer", node_alias: "steamdeck", local: 0, role: "worker", ring: "ring3", state: "working", steps: 302, sub_swarm: { swarm_id: "sw-deck", head: 5, active_count: 2, total_count: 5, retired_count: 0 } },
      { name: "laptop-peer", node_alias: "laptop", local: 0, role: "worker", ring: "ring3", state: "working", steps: 725 },
    ],
    sub_swarms: [
      {
        swarm_id: "sw-dedup", member_name: "coordinator", head: 90, active_count: 2, total_count: 84, retired_count: 82,
        workers: [
          { name: "w-live-1", role: "worker", state: "working", steps: 23 },
          { name: "w-live-2", role: "worker", state: "working", steps: 19 },
          { name: "w-old-82", role: "worker", state: "killed", steps: 5 },
        ],
      },
      { swarm_id: "sw-deck", member_name: "deck-peer", head: 5, active_count: 2, total_count: 5, retired_count: 0, workers: [{ name: "d-1", role: "worker", state: "working", steps: 4 }, { name: "d-2", role: "worker", state: "working", steps: 3 }] },
    ],
    messages: [
      { seq: 1, agent: "coordinator", text: "@laptop-peer run check", mentions: ["laptop-peer"] },
      { seq: 2, agent: "deck-peer", direct_peer: true, relay_latency_ms: 235, text: "@laptop-peer ping", mentions: ["laptop-peer"], peer_targets: ["laptop-peer"] },
      { seq: 3, agent: "laptop-peer", direct_peer: true, relay_latency_ms: 142, text: "@deck-peer pong", mentions: ["deck-peer"], peer_targets: ["deck-peer"] },
    ],
  };
  const qaHiveSvg = mkNode("svg", "qa-hive", SVG_NS);
  const qaReplayLbl = mkNode("span", "qa-replay-lbl");
  const qaHiveCtrl = createHiveController({ doc, win, svg: qaHiveSvg, replayLabel: qaReplayLbl });
  const qaHiveModel = qaHiveCtrl.update(qaTopoSnap);
  if (!qaReplayLbl.textContent.includes("· 89 swarm workers")) {
    throw new Error("Hive replayLabel missing swarm worker suffix: " + qaReplayLbl.textContent);
  }
  const qaHiveNodes = walk(qaHiveSvg);
  const qaHiveText = collectText(qaHiveSvg);
  if (!qaHiveText.includes("39 st") || !qaHiveText.includes("23 st") || qaHiveText.includes("39s")) {
    throw new Error("Hive did not switch compact step suffix to st: " + qaHiveText);
  }
  if (!qaHiveText.includes("+82 retired")) throw new Error("Hive did not preserve exact +82 retired from compacted sub_swarms: " + qaHiveText);
  const lapPod = qaHiveModel.pods.find((p) => p.host === "laptop");
  const hivePills = qaHiveNodes.filter((n) => n.classList?.contains("hive-peer-pill"));
  if (hivePills.length !== 2) throw new Error("Expected 2 bidirectional Hive peer pills, got: " + hivePills.length);
  const hivePillRects = hivePills.map((p) => p.children[0]);
  for (const r of hivePillRects) {
    const rx = Number(r.getAttribute("x")), rw = Number(r.getAttribute("width"));
    if (rx <= lapPod.x + lapPod.w) throw new Error(`Hive direct pill overlapped Ring 3 pod right border: pillX=${rx} <= podRight=${lapPod.x + lapPod.w}`);
    if (rx + rw > qaHiveModel.width) throw new Error(`Hive direct pill clipped viewBox width: ${rx + rw} > ${qaHiveModel.width}`);
  }
  if (Math.abs(Number(hivePillRects[0].getAttribute("y")) - Number(hivePillRects[1].getAttribute("y"))) < 18) {
    throw new Error("Bidirectional Hive direct peer pills overlapped vertically");
  }
  qaHiveCtrl.update({
    fleet: { fleet_id: "flt-qa-empty", status: "active" },
    nodes: [{ alias: "desktop", is_local: true, role: "anchor", ring: "ring1", reachable: true }],
    members: [{ name: "coord", node_alias: "desktop", role: "coordinator", ring: "ring1", state: "working" }],
    messages: [],
  });
  if (!qaReplayLbl.textContent.includes("hosts") || qaReplayLbl.textContent.includes("swarm workers")) {
    throw new Error("Hive replayLabel with subT===0 unexpected text: " + qaReplayLbl.textContent);
  }
  qaHiveCtrl.destroy();

  const qaGraphSvg = mkNode("svg", "qa-graph", SVG_NS);
  const qaGraphModel = renderFleetGraph(qaGraphSvg, qaTopoSnap, { doc });
  const qaGraphNodes = walk(qaGraphSvg);
  const qaGraphText = collectText(qaGraphSvg);
  if (!qaGraphText.includes("302 st") || !qaGraphText.includes("725 st") || qaGraphText.includes("725s")) {
    throw new Error("Graph did not switch step suffix to st: " + qaGraphText);
  }
  const deckMemG = qaGraphNodes.find((n) => n.getAttribute?.("data-member") === "deck-peer");
  const subBadge = walk(deckMemG).find((n) => n.getAttribute?.("data-sub-badge") === "deck-peer");
  const stepTextEl = walk(deckMemG).find((n) => n.textContent === "302 st");
  if (!subBadge || !stepTextEl || Number(stepTextEl.getAttribute("x")) - Number(subBadge.getAttribute("x")) < 50) {
    throw new Error("Graph sub badge too close to step counter: subX=" + subBadge?.getAttribute("x") + " stepX=" + stepTextEl?.getAttribute("x"));
  }
  const gLapBox = qaGraphModel.clusters.find((c) => c.host === "laptop");
  const gPills = qaGraphNodes.filter((n) => n.classList?.contains("graph-peer-pill"));
  for (const gp of gPills) {
    const gr = gp.children[0], rx = Number(gr.getAttribute("x")), rw = Number(gr.getAttribute("width"));
    if (rx <= gLapBox.x + gLapBox.w) throw new Error(`Graph direct pill overlapped laptop box: ${rx} <= ${gLapBox.x + gLapBox.w}`);
    if (rx + rw > qaGraphModel.width) throw new Error(`Graph direct pill clipped viewBox: ${rx + rw} > ${qaGraphModel.width}`);
  }
  const coordToLap = qaGraphNodes.find((n) => n.getAttribute?.("data-edge") === "coordinator->laptop-peer");
  const dMatch = coordToLap?.getAttribute("d")?.match(/^M\s+([\d.]+)\s+([\d.]+)\s+C\s+([\d.]+)\s+([\d.]+),/);
  const gDeskBox = qaGraphModel.clusters.find((c) => c.host === "desktop");
  if (!dMatch || Number(dMatch[3]) <= gDeskBox.x + gDeskBox.w || Number(dMatch[4]) !== Number(dMatch[2])) {
    throw new Error("Graph coordinator->laptop-peer did not exit horizontally past desktop box: " + coordToLap?.getAttribute("d"));
  }

  // Wave 13 Raw JSON Inspector: syntax tokens, smart depth, toggle persistence across SSE, diff/Only diff/Pin, sections, search/<mark>, copy path/val/visible/full, bounds
  const rawSnap1 = {
    etag: "etag-raw-1",
    fleet: { fleet_id: "flt-raw", title: "Raw Inspector <script>alert(1)</script>", status: "active", note: null },
    quota: { available: true, remaining_pct: 84.5, recommended_effort: "high" },
    members: [
      { name: "coordinator", steps: 12, active: true, sub_swarm: { head: 4, workers: [{ name: "sub-1", state: "working" }] } },
      { name: "worker-gpu", steps: 9, active: true },
    ],
    messages: [{ seq: 1, agent: "coordinator", text: "@worker-gpu start" }],
    nodes: [{ alias: "desktop", reachable: true }],
    plan: { goal: { title: "Ship Raw JSON" } },
    harvests: [],
  };
  const rawSnap2 = {
    etag: "etag-raw-2",
    fleet: { fleet_id: "flt-raw", title: "Raw Inspector <script>alert(1)</script>", status: "active", note: null },
    quota: { available: true, remaining_pct: 84.5 },
    members: [
      { name: "coordinator", steps: 15, active: true, sub_swarm: { head: 4, workers: [{ name: "sub-1", state: "working" }] } },
      { name: "worker-gpu", steps: 9, active: true },
    ],
    messages: [
      { seq: 1, agent: "coordinator", text: "@worker-gpu start" },
      { seq: 2, agent: "worker-gpu", text: "@coordinator [done] raw ok" },
    ],
    nodes: [{ alias: "desktop", reachable: true }],
    plan: { goal: { title: "Ship Raw JSON" } },
    harvests: [],
  };
  app.applySnapshot(rawSnap1);
  app.switchTab("raw");
  const rawDom1 = walk(byId["raw-json"]);
  for (const cls of ["json-key", "json-str", "json-num", "json-bool", "json-null", "json-punc"]) {
    if (!rawDom1.some((n) => n.classList?.contains(cls))) throw new Error("Raw inspector missing syntax class: " + cls);
  }
  if (rawDom1.some((n) => n.tagName === "SCRIPT")) throw new Error("Raw inspector injected <script>");
  if (!byId["raw-meta"].textContent.includes("ETag: etag-raw-1") || !byId["raw-meta"].textContent.includes("bytes")) {
    throw new Error("Raw meta mismatch: " + byId["raw-meta"].textContent);
  }
  // Smart default expand depth (<2): $.fleet & $.members open, $.members[0] collapsed with summary count badge
  const memNode0 = rawDom1.find((n) => n.getAttribute?.("data-path") === "$.members[0]");
  const fleetNode = rawDom1.find((n) => n.getAttribute?.("data-path") === "$.fleet");
  if (!fleetNode || fleetNode.getAttribute("aria-expanded") !== "true") throw new Error("Depth-1 $.fleet did not start expanded");
  if (!memNode0 || memNode0.getAttribute("aria-expanded") !== "false") throw new Error("Depth-2 $.members[0] did not start collapsed");
  const mem0Cnt = walk(memNode0).find((n) => n.classList?.contains("json-cnt"));
  if (!mem0Cnt || !/^\{\d+ keys\}$/.test(mem0Cnt.textContent)) throw new Error("Collapsed $.members[0] missing {N keys} count badge: " + mem0Cnt?.textContent);
  // Expand $.members[0] manually -> verify preserved across live SSE tick (rawSnap2)
  const mem0Tog = walk(memNode0).find((n) => n.classList?.contains("json-tog"));
  mem0Tog.dispatch("click");
  if (walk(byId["raw-json"]).find((n) => n.getAttribute?.("data-path") === "$.members[0]")?.getAttribute("aria-expanded") !== "true") {
    throw new Error("Clicking $.members[0] toggle did not expand node");
  }
  app.applySnapshot(rawSnap2);
  const rawDom2 = walk(byId["raw-json"]);
  if (rawDom2.find((n) => n.getAttribute?.("data-path") === "$.members[0]")?.getAttribute("aria-expanded") !== "true") {
    throw new Error("Manual expanded path $.members[0] was lost on live SSE tick");
  }
  // Verify diff badges (+, ~, -) and diff count badge (4 diffs: etag ~, members[0].steps ~, messages[1] +, quota.recommended_effort -)
  if (byId["raw-diff-badge"].classList.contains("hidden") || byId["raw-diff-badge"].textContent !== "4 diffs") {
    throw new Error("Expected 4 diffs badge, got: " + byId["raw-diff-badge"].textContent);
  }
  if (!rawDom2.some((n) => n.getAttribute?.("data-diff") === "changed" && n.textContent === "~")) throw new Error("Missing ~ changed diff badge");
  if (!rawDom2.some((n) => n.getAttribute?.("data-diff") === "added" && n.textContent === "+")) throw new Error("Missing + added diff badge");
  if (!rawDom2.some((n) => n.getAttribute?.("data-diff") === "removed" && n.textContent === "-")) throw new Error("Missing - removed diff badge");
  // Toggle Only diff -> unchanged $.plan & $.nodes pruned, changed/added/removed kept; Copy JSON copies filtered diff, Copy Full copies entire snapshot
  byId["raw-diff-only"].checked = true;
  byId["raw-diff-only"].dispatch("change");
  const diffOnlyDom = walk(byId["raw-json"]);
  if (diffOnlyDom.some((n) => n.getAttribute?.("data-path") === "$.plan" || n.getAttribute?.("data-path") === "$.nodes")) {
    throw new Error("Only diff did not prune unchanged $.plan / $.nodes branches");
  }
  if (!diffOnlyDom.some((n) => n.getAttribute?.("data-path") === "$.members[0].steps") || !diffOnlyDom.some((n) => n.getAttribute?.("data-path") === "$.messages[1]")) {
    throw new Error("Only diff hid changed/added paths");
  }
  if (byId["raw-copy-full"].classList.contains("hidden")) throw new Error("Copy Full stayed hidden while Only diff filtered");
  copied.length = 0; byId["raw-copy"].dispatch("click"); await new Promise((r) => setImmediate(r));
  const diffCopiedObj = JSON.parse(copied[0]);
  if (diffCopiedObj.plan !== undefined || diffCopiedObj.members?.[0]?.steps !== 15) {
    throw new Error("Copy JSON under Only diff did not copy filtered diff JSON: " + copied[0]);
  }
  copied.length = 0; byId["raw-copy-full"].dispatch("click"); await new Promise((r) => setImmediate(r));
  if (!JSON.parse(copied[0]).plan?.goal?.title) throw new Error("Copy Full did not copy complete snapshot JSON");
  // Pin baseline -> diff becomes 0 -> Only diff renders friendly empty note
  byId["raw-pin"].dispatch("click");
  if (byId["raw-pin"].textContent !== "Reset diff" || !collectText(byId["raw-json"]).includes("No changes since previous snapshot.")) {
    throw new Error("Pin baseline under Only diff did not show empty diff message: " + collectText(byId["raw-json"]));
  }
  byId["raw-pin"].dispatch("click");
  byId["raw-diff-only"].checked = false;
  byId["raw-diff-only"].dispatch("change");
  // Collapse all -> resets to depth 1 ($ open, depth-1 keys collapsed); Expand all -> deep sub_swarm open
  byId["raw-collapse"].dispatch("click");
  if (walk(byId["raw-json"]).find((n) => n.getAttribute?.("data-path") === "$.fleet")?.getAttribute("aria-expanded") !== "false") {
    throw new Error("Collapse all did not collapse depth-1 $.fleet");
  }
  byId["raw-expand"].dispatch("click");
  if (walk(byId["raw-json"]).find((n) => n.getAttribute?.("data-path") === "$.members[0].sub_swarm")?.getAttribute("aria-expanded") !== "true") {
    throw new Error("Expand all did not expand nested sub_swarm");
  }
  // Selective section pills (present & non-empty: All, fleet, members, messages, nodes, quota, plan; empty harvests omitted)
  const secPills = walk(byId["raw-sections"]).filter((n) => n.getAttribute?.("data-section"));
  const secNames = secPills.map((n) => n.getAttribute("data-section"));
  for (const s of ["all", "fleet", "members", "messages", "nodes", "quota", "plan"]) {
    if (!secNames.includes(s)) throw new Error("Missing section pill: " + s);
  }
  if (secNames.includes("harvests")) throw new Error("Empty harvests array should not render a section pill");
  secPills.find((n) => n.getAttribute("data-section") === "members").dispatch("click");
  const memSecDom = walk(byId["raw-json"]);
  if (memSecDom.some((n) => n.getAttribute?.("data-path") === "$.fleet") || !memSecDom.some((n) => n.getAttribute?.("data-path") === "$.members[1]")) {
    throw new Error("Section pill 'members' did not scope tree to $.members");
  }
  copied.length = 0; byId["raw-copy"].dispatch("click"); await new Promise((r) => setImmediate(r));
  if (!Array.isArray(JSON.parse(copied[0])) || JSON.parse(copied[0]).length !== 2) throw new Error("Copy JSON in members section did not copy scoped array");
  walk(byId["raw-sections"]).find((n) => n.getAttribute?.("data-section") === "all").dispatch("click");
  // Search & highlight (<mark class="json-hit">), match count, auto-expand, and empty search
  byId["raw-collapse"].dispatch("click");
  byId["raw-search"].value = "worker-gpu";
  byId["raw-search"].dispatch("input");
  const hitMarks = walk(byId["raw-json"]).filter((n) => n.tagName === "MARK" && n.classList?.contains("json-hit"));
  if (hitMarks.length < 3 || !hitMarks.every((m) => m.textContent.toLowerCase() === "worker-gpu")) {
    throw new Error("Search did not highlight worker-gpu with <mark class='json-hit'>: count=" + hitMarks.length);
  }
  if (byId["raw-matches"].classList.contains("hidden") || !byId["raw-matches"].textContent.includes("matches")) {
    throw new Error("Search match counter missing: " + byId["raw-matches"].textContent);
  }
  byId["raw-search"].value = "no_such_raw_token_999";
  byId["raw-search"].dispatch("input");
  if (byId["raw-matches"].textContent !== "0 matches" || !collectText(byId["raw-json"]).includes("No matches for")) {
    throw new Error("Empty search state mismatch: " + byId["raw-matches"].textContent);
  }
  byId["raw-search"].value = "";
  byId["raw-search"].dispatch("input");
  // Clearing search restores pre-search collapsed state ($.fleet collapsed); expand to test key/value copy
  if (walk(byId["raw-json"]).find((n) => n.getAttribute?.("data-path") === "$.fleet")?.getAttribute("aria-expanded") !== "false") {
    throw new Error("Clearing search did not restore pre-search collapsed $.fleet");
  }
  byId["raw-expand"].dispatch("click");
  // Click key -> copy JSON path; click value copy button -> copy value
  const statusKeyEl = walk(byId["raw-json"]).find((n) => n.classList?.contains("json-key") && n.getAttribute?.("data-path") === "$.fleet.status");
  if (!statusKeyEl) throw new Error("Missing clickable $.fleet.status key");
  copied.length = 0; statusKeyEl.dispatch("click"); await new Promise((r) => setImmediate(r));
  if (copied[0] !== "$.fleet.status") throw new Error("Clicking key did not copy path: " + copied[0]);
  const statusValCp = walk(byId["raw-json"]).find((n) => n.classList?.contains("json-val-copy") && n.getAttribute?.("data-copy-path") === "$.fleet.status");
  if (!statusValCp) throw new Error("Missing $.fleet.status value copy button");
  copied.length = 0; statusValCp.dispatch("click"); await new Promise((r) => setImmediate(r));
  if (copied[0] !== "active") throw new Error("Clicking value copy did not copy value: " + copied[0]);
  // Fleet switch resets diff baseline cleanly
  app.applySnapshot({ ...rawSnap2, etag: "etag-other-fleet", fleet: { fleet_id: "flt-other", title: "Other Fleet", status: "active" } });
  if (app.rawCtrl.getState().diffCount !== 0) throw new Error("Fleet switch did not reset diff baseline: " + app.rawCtrl.getState().diffCount);
  // Bounded tree rendering: default MAX_RENDER_NODES=2000 & MAX_DEPTH=12 + "… N more items" & "… depth limit" truncation pills
  if (MAX_RENDER_NODES !== 2000 || MAX_DEPTH !== 12 || MAX_TOGGLED_PATHS !== 512) {
    throw new Error(`Unexpected raw inspector caps: nodes=${MAX_RENDER_NODES}, depth=${MAX_DEPTH}, toggled=${MAX_TOGGLED_PATHS}`);
  }
  const bigContainer = mkNode("div", "big-raw");
  const bigInspector = createRawInspector({ container: bigContainer }, { doc, maxNodes: 40 });
  bigInspector.update({ huge: Array.from({ length: 2100 }, (_, i) => i) });
  const bigSt = bigInspector.getState();
  if (bigSt.renderedNodes !== 40 || bigSt.truncated !== 2062) throw new Error("Node cap failed: " + JSON.stringify(bigSt));
  const bigTxt = collectText(bigContainer);
  if (!bigTxt.includes("… 2062 more items")) throw new Error("Missing truncation pill in giant payload: " + bigTxt.slice(-120));
  const mkFastEl = (t) => ({ tagName: t.toUpperCase(), children: [], className: "", textContent: "", setAttribute(){}, addEventListener(){}, appendChild(c){ this.children.push(c); return c; }, removeChild(c){ const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); return c; }, get firstChild(){ return this.children[0] || null; } });
  const fastDoc = { createElement: mkFastEl, createTextNode: (t) => ({ nodeType: 3, textContent: String(t), children: [] }) };
  const defCapContainer = mkFastEl("div");
  const defCapInspector = createRawInspector({ container: defCapContainer }, { doc: fastDoc });
  defCapInspector.update({ huge: Array.from({ length: 2010 }, (_, i) => i) });
  const defSt = defCapInspector.getState();
  if (defSt.renderedNodes !== 2000 || defSt.truncated !== 12) throw new Error("Default 2000-node cap failed: " + JSON.stringify(defSt));
  const hugeChildren = defCapContainer.children[0]?.children[1]?.children[0]?.children[1]?.children || [];
  const lastRow = hugeChildren[hugeChildren.length - 1];
  if (!lastRow || lastRow.children[0]?.textContent !== "… 12 more items") {
    throw new Error("Default 2000-node truncation pill mismatch: " + lastRow?.children?.[0]?.textContent);
  }
  const deepObj = (() => { let o = { leaf: "deep" }; for (let i = 0; i < 16; i++) o = { nested: o }; return o; })();
  const deepContainer = mkNode("div", "deep-raw");
  const deepInspector = createRawInspector({ container: deepContainer }, { doc });
  deepInspector.update(deepObj, undefined, { render: false });
  deepInspector.expandAll();
  if (!collectText(deepContainer).includes("… depth limit")) throw new Error("Missing depth-12 truncation pill");
  bigInspector.destroy(); defCapInspector.destroy(); deepInspector.destroy();

  app.destroy();
  bridge.destroy();

  // Conversation-scoped Fleet Board checks (bridge + app + standalone mode)
  {
    const sc = createBoardDom("?token=tok_scope_1&conversationId=cid-coord-1");
    const scFetches = [];
    let scResp = {
      etag: "etag-scope-1",
      fleet: { fleet_id: "flt-own", title: "Own Fleet", coordinator_cid: "cid-coord-1", status: "active" },
      fleets: [
        { fleet_id: "flt-own", title: "Own Fleet", coordinator_cid: "cid-coord-1", status: "active" },
        { fleet_id: "flt-legacy-mock", title: "Legacy Mock", status: "done" },
        { fleet_id: "flt-foreign", title: "Foreign Fleet", coordinator_cid: "cid-other-99", status: "active" },
      ],
      members: [], messages: [],
    };
    const scBridge = createFleetBridge(sc.win, sc.doc, async (url) => {
      scFetches.push(url);
      return { ok: true, status: 200, async json() { return scResp; } };
    });
    if (!sc.win.sidecar?.__agyisBridgeShim) throw new Error("Bridge shim missing __agyisBridgeShim marker");
    if (scBridge.getConversationId() !== "cid-coord-1") throw new Error("Initial conversationId mismatch");
    const scApp = createFleetBoardApp({ doc: sc.doc, win: sc.win, bridge: scBridge, autoPoll: false });
    await scApp.pollOnce();
    const firstUrl = new URL(scFetches[0], "http://127.0.0.1");
    if (firstUrl.searchParams.get("conversation_id") !== "cid-coord-1") throw new Error("Missing conversation_id in pollOnce: " + scFetches[0]);
    if (firstUrl.searchParams.has("workspace")) throw new Error("workspace param must be omitted when conversationId is set");

    // Foreign coordinator_cid fleet must be filtered out of #fleet-select while omitting-cid mock is kept
    const optVals = sc.byId["fleet-select"].children.map((o) => o.value);
    if (!optVals.includes("flt-own") || !optVals.includes("flt-legacy-mock") || optVals.includes("flt-foreign")) {
      throw new Error("Foreign fleet leaked into #fleet-select: " + JSON.stringify(optVals));
    }

    // workspace-change must keep #workspace-strip hidden & omit workspace param when conversationId is set
    sc.winListeners.message.forEach((fn) => fn({ data: { type: "workspace-change", payload: { workspaceUris: ["file:///srv/repo-a"] } } }));
    await new Promise((r) => setImmediate(r));
    if (!sc.byId["workspace-strip"].classList.contains("hidden")) throw new Error("#workspace-strip must stay hidden in conversation-scoped mode");
    const afterWsUrl = new URL(scFetches[scFetches.length - 1], "http://127.0.0.1");
    if (afterWsUrl.searchParams.get("conversation_id") !== "cid-coord-1" || afterWsUrl.searchParams.get("workspace") !== "file:///srv/repo-a") {
      throw new Error("workspace-change must send both conversation_id and workspace for #196 fallback: " + afterWsUrl.search);
    }

    // Dynamic conversation-change resets fleet state and polls new CID
    scApp.state.userPinnedFleet = true;
    scApp.state.autoSwitchedFleetId = "flt-old-auto";
    scResp = { etag: "etag-scope-2", fleet: null, fleets: [], members: [], messages: [] };
    sc.winListeners.message.forEach((fn) => fn({ data: { type: "conversation-change", payload: { conversationId: "cid-next-2" } } }));
    await new Promise((r) => setImmediate(r));
    const afterConvUrl = new URL(scFetches[scFetches.length - 1], "http://127.0.0.1");
    if (afterConvUrl.searchParams.get("conversation_id") !== "cid-next-2") throw new Error("conversation-change did not poll new cid: " + afterConvUrl.search);
    if (afterConvUrl.searchParams.has("fleet_id")) throw new Error("conversation-change did not clear fleet_id: " + afterConvUrl.search);
    if (scApp.state.userPinnedFleet !== false || scApp.state.autoSwitchedFleetId !== "") throw new Error("conversation-change did not reset pin/autoSwitch state");

    // context-change updates only when conversationId is a string
    sc.winListeners.message.forEach((fn) => fn({ data: { type: "context-change", payload: { unrelated: true } } }));
    if (scBridge.getConversationId() !== "cid-next-2") throw new Error("Unrelated context-change mutated conversationId");
    sc.winListeners.message.forEach((fn) => fn({ data: { type: "context-change", payload: { conversationId: "cid-ctx-3" } } }));
    await new Promise((r) => setImmediate(r));
    if (scBridge.getConversationId() !== "cid-ctx-3") throw new Error("context-change did not update conversationId");

    // Explicit clear via conversation-change("") does not revert back to initial URL CID
    sc.winListeners.message.forEach((fn) => fn({ data: { type: "conversation-change", payload: { conversationId: "" } } }));
    await new Promise((r) => setImmediate(r));
    if (scBridge.getConversationId() !== "") throw new Error("Cleared conversationId reverted to URL param: " + scBridge.getConversationId());

    // lastCfgCid stays synced when host mutates config alongside conversation-change, so a later clear won't revert
    sc.win.__ANTIGRAVITY_SIDECAR_CONFIG__ = { conversationId: "cid-cfg-mut" };
    sc.winListeners.message.forEach((fn) => fn({ data: { type: "conversation-change", payload: { conversationId: "cid-cfg-mut" } } }));
    await new Promise((r) => setImmediate(r));
    sc.winListeners.message.forEach((fn) => fn({ data: { type: "conversation-change", payload: { conversationId: "" } } }));
    await new Promise((r) => setImmediate(r));
    if (scBridge.getConversationId() !== "") throw new Error("Cleared conversationId reverted to mutated config: " + scBridge.getConversationId());
    scApp.destroy();
    scBridge.destroy();

    // In-flight pollOnce() race: switching conversation mid-fetch drops stale response, closes inspector, and polls cid-2 cleanly without since/fleet_id
    const rc = createBoardDom("?token=tok_race_1&conversationId=cid-race-1");
    const rcFetches = [];
    let releaseStale;
    const rcBridge = createFleetBridge(rc.win, rc.doc, (url) => {
      rcFetches.push(url);
      if (rcFetches.length === 1) {
        return new Promise((res) => { releaseStale = () => res({ ok: true, status: 200, async json() { return { etag: "etag-stale", fleet: { fleet_id: "flt-race-1", title: "Old", coordinator_cid: "cid-race-1", status: "active" }, fleets: [{ fleet_id: "flt-race-1", coordinator_cid: "cid-race-1", status: "active" }], members: [], messages: [{ seq: 9, agent: "w1", text: "secret-cid-1" }] }; } }); });
      }
      return Promise.resolve({ ok: true, status: 200, async json() { return { etag: "etag-race-2", fleet: { fleet_id: "flt-race-2", title: "New", coordinator_cid: "cid-race-2", status: "active" }, fleets: [{ fleet_id: "flt-race-2", coordinator_cid: "cid-race-2", status: "active" }], members: [], messages: [{ seq: 2, agent: "w2", text: "clean-cid-2" }] }; } });
    });
    const rcApp = createFleetBoardApp({ doc: rc.doc, win: rc.win, bridge: rcBridge, autoPoll: false });
    rcApp.applySnapshot({ etag: "etag-init", fleet: { fleet_id: "flt-race-1", title: "Old", coordinator_cid: "cid-race-1", status: "active" }, fleets: [{ fleet_id: "flt-race-1", coordinator_cid: "cid-race-1", status: "active" }], members: [{ name: "w1", node_alias: "local" }], messages: [{ seq: 5, agent: "w1", text: "init-1" }] });
    rcApp.openInspector({ kind: "lead", member: { name: "w1", node_alias: "local" } });
    if (rc.byId["inspector-drawer"].classList.contains("hidden")) throw new Error("Inspector should be open before switch");
    const inflight = rcApp.pollOnce();
    rc.winListeners.message.forEach((fn) => fn({ data: { type: "conversation-change", payload: { conversationId: "cid-race-2" } } }));
    if (!rc.byId["inspector-drawer"].classList.contains("hidden")) throw new Error("Inspector drawer stayed open across conversation switch");
    releaseStale();
    await inflight;
    await new Promise((r) => setImmediate(r));
    const rcUrl2 = new URL(rcFetches[1], "http://127.0.0.1");
    if (rcUrl2.searchParams.get("conversation_id") !== "cid-race-2" || rcUrl2.searchParams.has("fleet_id") || rcUrl2.searchParams.has("since") || rcUrl2.searchParams.has("etag")) {
      throw new Error("In-flight switch leaked stale query params into cid-2 poll: " + rcUrl2.search);
    }
    if (rcApp.state.fleetId !== "flt-race-2" || rcApp.state.snap.messages.some((m) => m.text === "secret-cid-1" || m.text === "init-1")) {
      throw new Error("Stale cid-1 messages leaked into cid-2 state");
    }
    // Cross-fleet delta merge guard + foreign-only snapshot shows #empty-state and never auto-follows foreign fleet
    rcApp.applySnapshot({ delta: true, etag: "etag-xflt", fleet: { fleet_id: "flt-other", coordinator_cid: "cid-other", status: "active" }, fleets: [{ fleet_id: "flt-other", coordinator_cid: "cid-other", status: "active" }], members: [], messages: [{ seq: 3, agent: "x", text: "foreign-msg" }] });
    if (rcApp.state.snap.messages.some((m) => m.text === "clean-cid-2")) throw new Error("Cross-fleet delta merged old messages into different fleet");
    if (rc.byId["empty-state"].classList.contains("hidden") || !rc.byId["board"].classList.contains("hidden")) {
      throw new Error("Foreign-only snapshot must show #empty-state and hide #board");
    }
    rcApp.applySnapshot({ etag: "etag-done-2", fleet: { fleet_id: "flt-race-2", coordinator_cid: "cid-race-2", status: "done" }, fleets: [{ fleet_id: "flt-race-2", coordinator_cid: "cid-race-2", status: "done" }, { fleet_id: "flt-foreign-act", coordinator_cid: "cid-other", status: "active" }], members: [], messages: [] });
    if (rcApp.state.autoSwitchedFleetId === "flt-foreign-act") throw new Error("maybeAutoFollowActive followed a foreign conversation fleet");
    rcApp.destroy();
    rcBridge.destroy();

    // Pre-existing host win.sidecar.conversationId is respected without recursion
    const hostDom = createBoardDom("?token=tok_host_1");
    hostDom.win.sidecar = { conversationId: "cid-from-host-sidecar" };
    const hostBridge = createFleetBridge(hostDom.win, hostDom.doc, async () => ({ ok: true, status: 200, async json() { return { fleet: null, fleets: [] }; } }));
    if (hostBridge.getConversationId() !== "cid-from-host-sidecar") throw new Error("Pre-existing host sidecar.conversationId ignored");
    hostBridge.destroy();

    // Standalone mode (no conversationId) sends workspace & shows #workspace-strip
    const sa = createBoardDom("?token=tok_sa_1");
    const saFetches = [];
    const saBridge = createFleetBridge(sa.win, sa.doc, async (url) => {
      saFetches.push(url);
      return { ok: true, status: 200, async json() { return { fleet: null, fleets: [], members: [], messages: [] }; } };
    });
    const saApp = createFleetBoardApp({ doc: sa.doc, win: sa.win, bridge: saBridge, autoPoll: false });
    sa.winListeners.message.forEach((fn) => fn({ data: { type: "workspace-change", payload: { workspaceUris: ["file:///srv/solo-ws"] } } }));
    await new Promise((r) => setImmediate(r));
    if (sa.byId["workspace-strip"].classList.contains("hidden")) throw new Error("Standalone #workspace-strip stayed hidden");
    const saUrl = new URL(saFetches[saFetches.length - 1], "http://127.0.0.1");
    if (saUrl.searchParams.has("conversation_id") || saUrl.searchParams.get("workspace") !== "file:///srv/solo-ws") {
      throw new Error("Standalone workspace poll mismatch: " + saUrl.search);
    }
    saApp.destroy();
    saBridge.destroy();
  }

  // Issues #196/#197: visibility/unload SSE lifecycle, BroadcastChannel dedup, workspace fallback pill, boot params, #open-external
  {
    // A) visibilitychange + pagehide/beforeunload close & recreate EventSource cleanly
    const vis = createBoardDom("?fleet_id=flt-boot-1&tab=members");
    const createdES = [];
    vis.win.EventSource = class MockES {
      constructor(url) { this.url = url; this.closed = false; this.l = {}; createdES.push(this); }
      addEventListener(k, fn) { (this.l[k] = this.l[k] || []).push(fn); }
      close() { this.closed = true; }
    };
    const visBridge = createFleetBridge(vis.win, vis.doc, async () => ({ ok: true, status: 200, async json() { return { fleet: null, fleets: [], members: [], messages: [] }; } }));
    const visApp = createFleetBoardApp({ doc: vis.doc, win: vis.win, bridge: visBridge, autoPoll: false, connectEvents: true });
    if (visApp.state.fleetId !== "flt-boot-1" || visApp.state.tab !== "members") {
      throw new Error("Boot URL params not restored: " + visApp.state.fleetId + "/" + visApp.state.tab);
    }
    if (createdES.length !== 1 || createdES[0].closed) throw new Error("Initial EventSource missing");
    // Hidden closes EventSource
    vis.doc.hidden = true;
    (vis.docListeners.visibilitychange || []).forEach((fn) => fn());
    if (!createdES[0].closed) throw new Error("visibilitychange hidden did not close EventSource");
    // Visible reopens EventSource
    vis.doc.hidden = false;
    (vis.docListeners.visibilitychange || []).forEach((fn) => fn());
    if (createdES.length !== 2 || createdES[1].closed) throw new Error("visibilitychange visible did not reopen EventSource");
    // pagehide destroys and closes EventSource
    (vis.winListeners.pagehide || []).forEach((fn) => fn());
    if (!createdES[1].closed) throw new Error("pagehide did not close EventSource");
    visApp.destroy(); visBridge.destroy();

    // B) BroadcastChannel leader dedup: follower receives ticks without opening a second EventSource
    const bcBus = [];
    class FakeBC {
      constructor() { this.onmessage = null; bcBus.push(this); }
      postMessage(data) { for (const peer of bcBus) if (peer !== this && peer.onmessage) peer.onmessage({ data }); }
      close() { const i = bcBus.indexOf(this); if (i >= 0) bcBus.splice(i, 1); }
    }
    const bcES = [];
    class SharedES {
      constructor(url) { this.url = url; this.closed = false; this.l = {}; bcES.push(this); }
      addEventListener(k, fn) { (this.l[k] = this.l[k] || []).push(fn); }
      close() { this.closed = true; }
    }
    const d1 = createBoardDom(""), d2 = createBoardDom("");
    d1.win.BroadcastChannel = d2.win.BroadcastChannel = FakeBC;
    d1.win.EventSource = d2.win.EventSource = SharedES;
    const b1 = createFleetBridge(d1.win, d1.doc), b2 = createFleetBridge(d2.win, d2.doc);
    const t1 = [], t2 = [];
    const h1 = b1.connectEvents("/api/events", { onTick: (p) => t1.push(p) });
    await new Promise((r) => setTimeout(r, 150));
    const h2 = b2.connectEvents("/api/events", { onTick: (p) => t2.push(p) });
    await new Promise((r) => setTimeout(r, 150));
    if (bcES.length !== 1) throw new Error("Expected 1 leader EventSource with BroadcastChannel, got " + bcES.length);
    (bcES[0].l.tick || []).forEach((fn) => fn({ data: JSON.stringify({ kind: "post", head_seq: 7 }) }));
    if (t1.length !== 1 || t2.length !== 1 || t2[0].head_seq !== 7) throw new Error("Follower did not receive BroadcastChannel tick");
    // Simulate split-brain lower-id beat -> incumbent leader steps down and closes ES
    bcBus[0].onmessage({ data: { type: "beat", id: "00000000" } });
    if (!bcES[0].closed) throw new Error("Incumbent leader did not step down on lower-id beat");
    h1.close(); h2.close(); b1.destroy(); b2.destroy();

    // B2) Resign triggers follower takeover after jitter
    const bcES2 = [];
    class TakeoverES {
      constructor(url) { this.url = url; this.closed = false; this.l = {}; bcES2.push(this); }
      addEventListener(k, fn) { (this.l[k] = this.l[k] || []).push(fn); }
      close() { this.closed = true; }
    }
    const td1 = createBoardDom(""), td2 = createBoardDom("");
    td1.win.BroadcastChannel = td2.win.BroadcastChannel = FakeBC;
    td1.win.EventSource = td2.win.EventSource = TakeoverES;
    const tb1 = createFleetBridge(td1.win, td1.doc), tb2 = createFleetBridge(td2.win, td2.doc);
    const th1 = tb1.connectEvents("/api/events", {});
    await new Promise((r) => setTimeout(r, 150));
    const th2 = tb2.connectEvents("/api/events", {});
    await new Promise((r) => setTimeout(r, 150));
    if (bcES2.length !== 1) throw new Error("Takeover setup expected 1 ES, got " + bcES2.length);
    th1.close();
    await new Promise((r) => setTimeout(r, 140));
    if (bcES2.length !== 2 || bcES2[1].closed) throw new Error("Follower did not take over after leader resign");
    th2.close(); tb1.destroy(); tb2.destroy();

    // C) Workspace fallback renders fleet + shows #scope-pill, and pollOnce sends BOTH conversation_id & workspace
    const fb = createBoardDom("?conversationId=cid-btw&workspace=file:///srv/ws-both");
    const fbFetches = [];
    const fbBridge = createFleetBridge(fb.win, fb.doc, async (url) => { fbFetches.push(url); return { ok: true, status: 200, async json() { return { fleet: null, fleets: [] }; } }; });
    // Standalone: #open-external hidden (set win.parent = win)
    fb.win.parent = fb.win;
    const fbApp = createFleetBoardApp({ doc: fb.doc, win: fb.win, bridge: fbBridge, autoPoll: false });
    await fbApp.pollOnce();
    const fbUrl = new URL(fbFetches[fbFetches.length - 1], "http://127.0.0.1");
    if (fbUrl.searchParams.get("conversation_id") !== "cid-btw" || fbUrl.searchParams.get("workspace") !== "file:///srv/ws-both") {
      throw new Error("pollOnce must send BOTH conversation_id and workspace, got: " + fbUrl.search);
    }
    fbApp.applySnapshot({
      scope_fallback: "workspace",
      board_url: "http://127.0.0.1:45678",
      fleet: { fleet_id: "flt-fb", coordinator_cid: "cid-other", status: "active", title: "Fallback" },
      fleets: [{ fleet_id: "flt-fb", coordinator_cid: "cid-other", status: "active", title: "Fallback" }],
      members: [], messages: [],
    });
    if (fb.byId["board"].classList.contains("hidden")) throw new Error("scope_fallback='workspace' must render #board");
    if (fb.byId["scope-pill"].classList.contains("hidden")) throw new Error("#scope-pill stayed hidden on workspace fallback");
    // Unchanged snapshot clears scope_fallback
    fbApp.applySnapshot({ unchanged: true, fleets: [{ fleet_id: "flt-fb", coordinator_cid: "cid-other", status: "active", title: "Fallback" }] });
    if (fbApp.state.snap.scope_fallback !== "") throw new Error("unchanged snapshot did not clear scope_fallback");
    // Standalone: #open-external hidden
    if (!fb.byId["open-external"].hidden) throw new Error("#open-external must be hidden when standalone");
    fbApp.destroy(); fbBridge.destroy();

    // C2) Booted done ?fleet_id= sets userPinnedFleet and is NOT overwritten by active sibling
    const pinDom = createBoardDom("?fleet_id=flt-done-pin&tab=members");
    const pinBridge = createFleetBridge(pinDom.win, pinDom.doc, async () => ({ ok: true, status: 200, async json() { return { fleet: null, fleets: [] }; } }));
    const pinApp = createFleetBoardApp({ doc: pinDom.doc, win: pinDom.win, bridge: pinBridge, autoPoll: false });
    if (!pinApp.state.userPinnedFleet) throw new Error("Boot ?fleet_id= must set userPinnedFleet=true");
    pinApp.applySnapshot({
      fleet: { fleet_id: "flt-done-pin", status: "done", title: "Done" },
      fleets: [{ fleet_id: "flt-done-pin", status: "done", title: "Done" }, { fleet_id: "flt-active-sib", status: "active", title: "Active" }],
      members: [], messages: [],
    });
    if (pinApp.state.fleetId !== "flt-done-pin" || pinApp.state.autoSwitchedFleetId) {
      throw new Error("Booted done fleet was overwritten by active sibling: " + pinApp.state.fleetId);
    }
    pinApp.destroy(); pinBridge.destroy();

    // D) Embedded: #open-external visible and posts /api/auth/bootstrap -> open-external IPC without token
    const emb = createBoardDom("?token=tok_emb_secret&tab=board&fleet_id=flt-emb");
    const postedHost = [];
    emb.win.parent = { postMessage(msg) { postedHost.push(msg); } };
    const embBridge = createFleetBridge(emb.win, emb.doc, async (url) => {
      if (url === "/api/auth/bootstrap") return { ok: true, status: 200, async json() { return { ok: true, url: "http://127.0.0.1:45678/auth/bootstrap?code=one_time_code" }; } };
      return { ok: true, status: 200, async json() { return { fleet: null, fleets: [] }; } };
    });
    const embApp = createFleetBoardApp({ doc: emb.doc, win: emb.win, bridge: embBridge, autoPoll: false });
    if (emb.byId["open-external"].hidden) throw new Error("#open-external must be visible when embedded");
    emb.byId["open-external"].dispatch("click");
    await new Promise((r) => setTimeout(r, 20));
    const extMsg = postedHost.find((m) => m.type === "open-external");
    if (!extMsg || !String(extMsg.payload?.url || "").includes("/auth/bootstrap?code=one_time_code") || String(extMsg.payload?.url || "").includes("tok_emb_secret")) {
      throw new Error("Bad open-external IPC payload: " + JSON.stringify(extMsg));
    }
    embApp.destroy(); embBridge.destroy();

    // E) __ANTIGRAVITY_SIDECAR_SEARCH__ overrides location.search; destroy() is idempotent; bridge.connectEvents("") defaults to /api/events
    const bootDom = createBoardDom("?fleet_id=flt-loc-other&tab=board");
    bootDom.win.__ANTIGRAVITY_SIDECAR_SEARCH__ = "?fleet_id=flt-boot-var&tab=members";
    const openedEsUrls = [];
    bootDom.win.EventSource = class MockES {
      constructor(u) { this.url = u; this.closed = false; openedEsUrls.push(u); }
      addEventListener() {}
      close() { this.closed = true; }
    };
    const bootBridge = createFleetBridge(bootDom.win, bootDom.doc, async () => ({ ok: true, status: 200, async json() { return { fleet: null, fleets: [] }; } }));
    const esFallback = bootBridge.connectEvents("", {});
    if (!openedEsUrls[0] || !openedEsUrls[0].startsWith("/api/events")) {
      throw new Error("connectEvents('') did not fall back to /api/events: " + JSON.stringify(openedEsUrls));
    }
    esFallback.close();
    const bootApp = createFleetBoardApp({ doc: bootDom.doc, win: bootDom.win, bridge: bootBridge, autoPoll: false });
    if (bootApp.state.fleetId !== "flt-boot-var" || bootApp.state.tab !== "members") {
      throw new Error("__ANTIGRAVITY_SIDECAR_SEARCH__ did not take precedence: " + JSON.stringify({ fleetId: bootApp.state.fleetId, tab: bootApp.state.tab }));
    }
    bootApp.destroy();
    if (!bootApp.state.destroyed) throw new Error("app.destroy() did not set state.destroyed=true");
    bootApp.destroy();
    bootBridge.destroy();
  }

  console.log("FLEET_BOARD_DOM_OK");
})().catch((err) => { console.error(err); process.exit(1); });
"""
        )

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "package.json").write_text('{"type":"commonjs"}\n', encoding="utf-8")
            for js_name in ("bridge.js", "dom.js", "hive.js", "graph.js", "raw.js", "app.js"):
                shutil.copy2(BOARD_DIR / js_name, td_path / js_name)
            script = td_path / "run_board_dom.cjs"
            script.write_text(driver, encoding="utf-8")
            proc = subprocess.run([node_bin, str(script)], capture_output=True, text=True, timeout=8.0)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("FLEET_BOARD_DOM_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
