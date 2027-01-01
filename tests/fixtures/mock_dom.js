// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Arafat Zahan (@kuasha420)
// Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
// Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"use strict";

/**
 * Lightweight deterministic Node CJS/VM DOM harness shared by GUI & Fleet asset tests.
 * Provides fake timers (`advanceTimersByTime`, `flushTimers`, `flushMicrotasks`) so
 * tests avoid slow real `setTimeout(...)` waits.
 */

const SVG_NS = "http://www.w3.org/2000/svg";

function createClassList(initial = "", onChange = null) {
  const s = new Set(String(initial || "").split(/\s+/).filter(Boolean));
  const sync = () => {
    if (onChange) onChange([...s].join(" "));
  };
  return {
    add(...cs) {
      cs.forEach((c) => {
        if (c) s.add(c);
      });
      sync();
    },
    remove(...cs) {
      cs.forEach((c) => s.delete(c));
      sync();
    },
    contains(c) {
      return s.has(c);
    },
    toggle(c, f) {
      if (f === undefined) {
        if (s.has(c)) s.delete(c);
        else s.add(c);
      } else if (f) {
        s.add(c);
      } else {
        s.delete(c);
      }
      sync();
    },
    _replace(str) {
      s.clear();
      String(str || "")
        .split(/\s+/)
        .filter(Boolean)
        .forEach((c) => s.add(c));
    },
    toString() {
      return [...s].join(" ");
    },
  };
}

function walk(n, out = []) {
  out.push(n);
  for (const c of n.children || []) walk(c, out);
  return out;
}

function collectText(n) {
  return walk(n)
    .map((x) => x.textContent || "")
    .join(" ");
}

function createMockNode(tag, id = "", ns = null) {
  const isSvg = ns === SVG_NS || String(tag).toLowerCase() === "svg";
  const attrs = {};
  const listeners = {};
  const styleProps = {};
  const classList = createClassList("", (str) => {
    attrs["class"] = str;
  });

  const node = {
    nodeType: 1,
    tagName: String(tag).toUpperCase(),
    namespaceURI: isSvg ? SVG_NS : "http://www.w3.org/1999/xhtml",
    id,
    textContent: "",
    innerHTML: "",
    value: "",
    checked: false,
    disabled: false,
    src: "",
    alt: "",
    selected: false,
    max: "0",
    scrollTop: 0,
    scrollHeight: 100,
    clientHeight: 100,
    dataset: {},
    children: [],
    parentNode: null,
    _beginCalls: 0,
    _rectTop: 0,
    _scrolled: false,
    style: {
      position: "",
      opacity: "",
      transform: "",
      clipPath: "",
      left: "",
      top: "",
      colorScheme: "",
      display: "",
      setProperty(k, v) {
        styleProps[k] = String(v);
      },
      getPropertyValue(k) {
        return styleProps[k] || "";
      },
      removeProperty(k) {
        delete styleProps[k];
      },
      _props: styleProps,
    },
    classList,
    get firstChild() {
      return this.children[0] || null;
    },
    get lastChild() {
      return this.children[this.children.length - 1] || null;
    },
    appendChild(c) {
      const idx = this.children.indexOf(c);
      if (idx >= 0) this.children.splice(idx, 1);
      this.children.push(c);
      c.parentNode = this;
      return c;
    },
    insertBefore(c, ref) {
      const idx = this.children.indexOf(c);
      if (idx >= 0) this.children.splice(idx, 1);
      const rIdx = ref ? this.children.indexOf(ref) : -1;
      if (rIdx >= 0) this.children.splice(rIdx, 0, c);
      else this.children.push(c);
      c.parentNode = this;
      return c;
    },
    removeChild(c) {
      const i = this.children.indexOf(c);
      if (i >= 0) {
        this.children.splice(i, 1);
        c.parentNode = null;
      }
      return c;
    },
    remove() {
      if (this.parentNode && typeof this.parentNode.removeChild === "function") {
        this.parentNode.removeChild(this);
      }
    },
    setAttribute(k, v) {
      const s = String(v);
      attrs[k] = s;
      if (k === "id") node.id = s;
      if (k === "class") classList._replace(s);
    },
    getAttribute(k) {
      return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null;
    },
    hasAttribute(k) {
      return Object.prototype.hasOwnProperty.call(attrs, k);
    },
    removeAttribute(k) {
      delete attrs[k];
      if (k === "class") classList._replace("");
    },
    addEventListener(ev, fn) {
      (listeners[ev] ||= []).push(fn);
    },
    removeEventListener(ev, fn) {
      listeners[ev] = (listeners[ev] || []).filter((f) => f !== fn);
    },
    dispatch(ev, payload = {}) {
      const event = {
        type: ev,
        preventDefault() {},
        stopPropagation() {},
        target: node,
        currentTarget: node,
        ...payload,
      };
      for (const fn of (listeners[ev] || []).slice()) fn(event);
      return event;
    },
    dispatchEvent(event) {
      const ev = typeof event === "string" ? event : event?.type || "";
      return node.dispatch(ev, typeof event === "object" && event ? event : {});
    },
    querySelector(sel) {
      if (!sel) return null;
      if (sel.startsWith("#")) {
        const wantId = sel.slice(1);
        return walk(node).find((x) => x.id === wantId) || null;
      }
      if (sel.startsWith(".")) {
        const wantCls = sel.slice(1);
        return walk(node).find((x) => x.classList && x.classList.contains(wantCls)) || null;
      }
      const m = sel.match(/^\[([^=]+)="([^"]+)"\]$/);
      if (m) {
        return walk(node).find((x) => x.getAttribute && x.getAttribute(m[1]) === m[2]) || null;
      }
      return null;
    },
    querySelectorAll(sel) {
      if (!sel) return [];
      if (sel.startsWith(".")) {
        const wantCls = sel.slice(1);
        return walk(node).filter((x) => x.classList && x.classList.contains(wantCls));
      }
      const m = sel.match(/^\[([^=]+)="([^"]+)"\]$/);
      if (m) {
        return walk(node).filter((x) => x.getAttribute && x.getAttribute(m[1]) === m[2]);
      }
      return [];
    },
    beginElement() {
      node._beginCalls += 1;
    },
    getBoundingClientRect() {
      return {
        top: node._rectTop ?? 0,
        bottom: (node._rectTop ?? 0) + 40,
        left: 0,
        right: 100,
        width: 100,
        height: 40,
      };
    },
    scrollIntoView() {
      node._scrolled = true;
    },
  };

  if (isSvg) {
    Object.defineProperty(node, "className", {
      enumerable: true,
      get() {
        return {
          get baseVal() {
            return classList.toString();
          },
          get animVal() {
            return classList.toString();
          },
        };
      },
      set() {
        throw new TypeError("Cannot set property className of #<SVGElement> which has only a getter");
      },
    });
  } else {
    Object.defineProperty(node, "className", {
      enumerable: true,
      get() {
        return classList.toString();
      },
      set(v) {
        const s = String(v || "");
        attrs["class"] = s;
        classList._replace(s);
      },
    });
  }

  return node;
}

function createFakeTimers() {
  let nowMs = 0;
  let nextId = 1;
  let seq = 0;
  const tasks = new Map();
  const scheduledDelays = [];

  function schedule(fn, delay, intervalMs) {
    const id = nextId++;
    const ms = Math.max(0, Number(delay) || 0);
    scheduledDelays.push(ms);
    tasks.set(id, {
      id,
      fn,
      at: nowMs + ms,
      interval: intervalMs,
      seq: seq++,
    });
    return id;
  }

  function nextDue(maxTime) {
    let best = null;
    for (const task of tasks.values()) {
      if (task.at <= maxTime) {
        if (!best || task.at < best.at || (task.at === best.at && task.seq < best.seq)) {
          best = task;
        }
      }
    }
    return best;
  }

  function setTimeout(fn, ms = 0) {
    return schedule(fn, ms, null);
  }

  function clearTimeout(id) {
    tasks.delete(id);
  }

  function setInterval(fn, ms = 0) {
    const interval = Math.max(0, Number(ms) || 0);
    return schedule(fn, interval, interval);
  }

  function clearInterval(id) {
    tasks.delete(id);
  }

  function advanceTimersByTime(ms) {
    const delta = Math.max(0, Number(ms) || 0);
    const target = nowMs + delta;
    let count = 0;
    while (count < 10000) {
      const task = nextDue(target);
      if (!task) break;
      nowMs = task.at;
      if (task.interval === null) {
        tasks.delete(task.id);
      } else {
        task.at = nowMs + task.interval;
        task.seq = seq++;
      }
      task.fn();
      count += 1;
    }
    nowMs = target;
    return count;
  }

  function flushTimers(maxSteps = 10000) {
    let count = 0;
    while (count < maxSteps && tasks.size > 0) {
      const task = nextDue(Infinity);
      if (!task) break;
      nowMs = task.at;
      tasks.delete(task.id);
      task.fn();
      count += 1;
    }
    if (count >= maxSteps) {
      throw new Error(`flushTimers exceeded safety limit (${maxSteps})`);
    }
    return count;
  }

  async function flushMicrotasks(ticks = 5) {
    for (let i = 0; i < ticks; i += 1) {
      await Promise.resolve();
    }
  }

  function reset() {
    nowMs = 0;
    tasks.clear();
    scheduledDelays.length = 0;
  }

  return {
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    advanceTimersByTime,
    flushTimers,
    flushMicrotasks,
    now: () => nowMs,
    pendingCount: () => tasks.size,
    scheduledDelays,
    reset,
  };
}

function createMockDom(options = {}) {
  const {
    ids = [],
    svgIds = [],
    search = "",
    pathname = "/",
    localStorageData = {},
    title = "Mock Document",
  } = options;

  const byId = Object.create(null);
  const svgSet = new Set(svgIds);
  for (const id of ids) {
    const isSvg = svgSet.has(id);
    byId[id] = createMockNode(isSvg ? "svg" : "div", id, isSvg ? SVG_NS : null);
  }

  const timers = createFakeTimers();
  const hostPosts = [];
  const winListeners = Object.create(null);
  const docListeners = Object.create(null);
  const copied = [];
  const observers = [];
  const lsStore = { ...localStorageData };

  const localStorage = {
    getItem(k) {
      return Object.prototype.hasOwnProperty.call(lsStore, k) ? lsStore[k] : null;
    },
    setItem(k, v) {
      lsStore[k] = String(v);
    },
    removeItem(k) {
      delete lsStore[k];
    },
    clear() {
      for (const k of Object.keys(lsStore)) delete lsStore[k];
    },
  };

  class MockMutationObserver {
    constructor(cb) {
      this.cb = cb;
      this.disconnected = false;
      observers.push(this);
    }
    observe(target, opts) {
      this.target = target;
      this.opts = opts;
    }
    disconnect() {
      this.disconnected = true;
    }
    trigger(records = []) {
      if (!this.disconnected) this.cb(records);
    }
  }

  const doc = {
    hidden: false,
    title,
    documentElement: createMockNode("html", "root"),
    head: createMockNode("head", "head"),
    body: createMockNode("body", "body"),
    getElementById: (id) => byId[id] || null,
    createElement: (tag) => createMockNode(tag),
    createElementNS: (ns, tag) => createMockNode(tag, "", ns),
    createTextNode: (t) => ({ nodeType: 3, textContent: String(t), children: [] }),
    querySelector: (sel) => {
      if (sel && sel.startsWith("#")) return byId[sel.slice(1)] || null;
      return doc.body.querySelector(sel);
    },
    querySelectorAll: (sel) => doc.body.querySelectorAll(sel),
    addEventListener: (ev, fn) => {
      (docListeners[ev] ||= []).push(fn);
    },
    removeEventListener: (ev, fn) => {
      docListeners[ev] = (docListeners[ev] || []).filter((f) => f !== fn);
    },
    execCommand: (cmd) => {
      if (cmd === "copy") {
        const last = doc.body.children.slice(-1)[0];
        copied.push(last?.value || "");
        return true;
      }
      return false;
    },
  };

  const win = {
    document: doc,
    location: { search, pathname, href: `${pathname}${search}` },
    localStorage,
    parent: {
      postMessage(m) {
        hostPosts.push(m);
      },
    },
    navigator: {
      clipboard: {
        async writeText(t) {
          copied.push(t);
        },
      },
    },
    MutationObserver: MockMutationObserver,
    setTimeout: timers.setTimeout,
    clearTimeout: timers.clearTimeout,
    setInterval: timers.setInterval,
    clearInterval: timers.clearInterval,
    getComputedStyle: (node) => ({
      getPropertyValue: (k) => node?.style?.getPropertyValue?.(k) || "",
      backgroundColor: node?.style?.getPropertyValue?.("--background") || "",
    }),
    addEventListener: (ev, fn) => {
      (winListeners[ev] ||= []).push(fn);
    },
    removeEventListener: (ev, fn) => {
      winListeners[ev] = (winListeners[ev] || []).filter((f) => f !== fn);
    },
  };

  return {
    byId,
    doc,
    document: doc,
    win,
    window: win,
    timers,
    advanceTimersByTime: timers.advanceTimersByTime,
    flushTimers: timers.flushTimers,
    flushMicrotasks: timers.flushMicrotasks,
    localStorage,
    lsStore,
    observers,
    hostPosts,
    copied,
    winListeners,
    docListeners,
    walk,
    collectText,
  };
}

module.exports = {
  SVG_NS,
  collectText,
  createClassList,
  createFakeTimers,
  createMockDom,
  createMockNode,
  walk,
};
