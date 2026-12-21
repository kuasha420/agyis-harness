// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Arafat Zahan (@kuasha420)
// Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
// Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

/**
 * hud_header.js — In-situ HUD Header Component (Avc / snc Parity).
 * 
 * Provides:
 * 1. Top navigation bar with verbatim stock Antigravity copy.
 * 2. Dynamic subagent indicator badge "(subagent)" next to title.
 * 3. 1-click "← Parent" jump pill with stock styling.
 * 4. Child subagents dropdown pill "${count} Child Subagent(s)" and menu.
 * 5. Conversation history dropdown with "• subagent of '...'" annotations.
 * 6. Search steps input with match counter and keyboard navigation (Enter/Shift+Enter/Esc).
 * 7. Layout orientation toggles ("Side-by-Side" vs "Stacked").
 */

(function(global) {
    "use strict";

    const escapeHeaderHtml = (global.__agyis_utils && global.__agyis_utils.escapeHtml)
        || (val => String(val ?? "").replace(/[&<>"']/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch])));
    const _theme = () => global.__agyis_theme || {};
    const svgIcon = (name, size = 13) => (_theme().svgIcon ? _theme().svgIcon(name, size) : "");
    const shieldMarkSvg = () => _theme().SHIELD_MARK_SVG
        || '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="16" height="16" aria-hidden="true" style="display:inline-block;vertical-align:middle;flex-shrink:0;"><path d="M40 12 L88 12 L112 32 L112 74 L64 116 L16 74 L16 32 Z" fill="#21131A" stroke="#DC143C" stroke-width="5"/></svg>';

    /**
     * Renders the top HUD navigation header HTML.
     * @param {Object} state - Active HUD state
     * @param {Object} cur - Current trajectory data
     * @param {Array} conversationList - Recent conversation summaries
     * @returns {string} HTML string for the header
     */
    function renderHudHeader(state, cur, conversationList) {
        const isChildView = Boolean(cur && cur.parent_id);
        const subagents = (cur && cur.subagents) || [];
        const subagentInfos = (cur && cur.subagent_infos) || [];
        const parentId = cur && cur.parent_id ? String(cur.parent_id) : "";

        // Build effective conversation list including active if missing
        const effectiveConvoList = (conversationList || []).slice();
        if (cur && cur.conversation_id && !effectiveConvoList.some(c => c.id === cur.conversation_id)) {
            effectiveConvoList.unshift({
                id: cur.conversation_id,
                summary: cur.summary || `Conversation ${cur.conversation_id.slice(0, 12)}`,
                mtime: Math.floor(Date.now() / 1000),
                parentConversationId: cur.parent_id || null,
            });
        }

        // Child subagents dropdown (snc parity)
        const subagentsDropdownHtml = subagents.length > 0 ? `
            <div style="position: relative;">
                <button id="agyis-subagents-dropdown-toggle"
                        class="agyis-hud-pill agyis-hud-pill-purple"
                        style="cursor: pointer; background: rgba(251, 113, 133, 0.14); color: #FDA4AF; border: 1px solid rgba(251, 113, 133, 0.34); border-radius: 9999px; padding: 2px 10px; font-size: 11px; display: inline-flex; align-items: center; gap: 4px; white-space: nowrap;"
                        title="View child subagents">
                    <span>${subagents.length} Child Subagent${subagents.length === 1 ? "" : "s"}</span>
                    <span class="agyis-subagents-arrow" style="font-size: 9px; transform: ${state.subagentsDropdownOpen ? "rotate(180deg)" : "rotate(0deg)"}; transition: transform 0.15s;">▼</span>
                </button>
                <div id="agyis-subagents-menu"
                     style="display: ${state.subagentsDropdownOpen ? "block" : "none"}; position: absolute; top: 100%; left: 0; margin-top: 4px; background: #170E13; border: 1px solid #331B26; border-radius: 6px; box-shadow: 0 10px 25px rgba(6, 3, 5, 0.85); z-index: 200; min-width: 260px; max-height: 240px; overflow-y: auto;">
                    <div style="font-size: 10px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.05em; color: #B59AA4; padding: 6px 10px; border-bottom: 1px solid #331B26;">
                        Child Subagents (${subagents.length})
                    </div>
                    ${subagents.map((sid, idx) => {
                        const info = subagentInfos.find(si => si.id === sid) || { name: `Subagent #${idx + 1}`, summary: sid };
                        return `
                            <div class="agyis-subagent-item"
                                 data-sub-id="${escapeHeaderHtml(sid)}"
                                 style="padding: 6px 10px; cursor: pointer; border-bottom: 1px solid #331B26; transition: background 0.15s;">
                                <div style="font-weight: 600; color: #FB7185; font-size: 11px;">${escapeHeaderHtml(info.name)}</div>
                                <div style="font-size: 10px; color: #B59AA4; font-family: var(--agyis-font-mono, monospace);">${escapeHeaderHtml(sid.slice(0, 16))}...</div>
                            </div>
                        `;
                    }).join("")}
                </div>
            </div>
        ` : "";

        // 1-Click Jump to Parent Pill (snc / Avc parity)
        const parentPillHtml = isChildView ? `
            <button id="agyis-parent-btn"
                    class="agyis-hud-pill agyis-hud-pill-blue"
                    style="cursor: pointer; background: rgba(220, 20, 60, 0.16); color: #FB7185; border: 1px solid rgba(251, 113, 133, 0.35); border-radius: 9999px; padding: 2px 10px; font-size: 11px; white-space: nowrap;"
                    title="Navigate up to parent: ${escapeHeaderHtml(parentId)}">
                ← Parent
            </button>
        ` : "";

        // Search counter display
        const q = (state.filterQuery || "").trim().toLowerCase();
        const steps = (cur && cur.steps) || [];
        const matchCount = state.searchMatchIndices ? state.searchMatchIndices.length : 0;
        const hasActiveMatch = typeof state.currentMatchIdx === "number" && state.currentMatchIdx >= 0 && state.currentMatchIdx < matchCount;
        const matchDisplay = q ? (matchCount === 0 ? "0/0" : `${hasActiveMatch ? state.currentMatchIdx + 1 : "-"}/${matchCount}`) : `${steps.length}/${steps.length}`;

        const isSide = (state.layoutOrientation || "horizontal") === "horizontal" || state.layoutOrientation === "side";
        const isStack = state.layoutOrientation === "vertical" || state.layoutOrientation === "stack";

        return `
            <div class="agyis-hud-header">
                <div class="agyis-hud-header-left">
                    <div style="display: inline-flex; align-items: center; gap: 6px;">
                        ${shieldMarkSvg()}
                        <span class="agyis-hud-pill agyis-hud-pill-cobalt" style="font-weight: 700;">Trajectory Debug View</span>
                        ${isChildView ? '<span class="agyis-hud-subagent-tag" style="color: #B59AA4; font-size: 11px; margin-left: 2px; flex-shrink: 0;">(subagent)</span>' : ""}
                    </div>
                    <select id="agyis-convo-select" class="agyis-hud-select" title="Search conversations (by name or Cascade ID)">
                        ${effectiveConvoList.map(c => {
                            const isSelected = cur && c.id === cur.conversation_id;
                            const pId = c.parentConversationId || c.parent_id;
                            const baseTitle = String(c.display_title || c.summary || `Conversation ${c.id.slice(0, 8)}`);
                            const hasTagPrefix = /^\[(?:Root|Swarm|Subagent)\]/i.test(baseTitle);
                            const subNote = (pId && !hasTagPrefix) ? ` • subagent of "${String(pId).slice(0, 12)}..."` : "";
                            const titleText = `${baseTitle}${subNote}`;
                            return `<option value="${escapeHeaderHtml(c.id)}" title="${escapeHeaderHtml(c.id)}${pId ? ` (subagent of ${escapeHeaderHtml(String(pId).slice(0, 12))})` : ""}" ${isSelected ? "selected" : ""}>${escapeHeaderHtml(titleText)}</option>`;
                        }).join("")}
                    </select>
                    <button id="agyis-refresh-btn" class="agyis-hud-btn" title="Refresh Trajectory from Server">${svgIcon("refresh")} Refresh</button>
                    ${parentPillHtml}
                    ${subagentsDropdownHtml}
                    <div class="agyis-hud-search-box">
                        <input id="agyis-search-input"
                               class="agyis-hud-search-input"
                               type="text"
                               placeholder="Search steps..."
                               value="${escapeHeaderHtml(state.filterQuery || "")}">
                        <span class="agyis-hud-search-counter" title="Search match counter">${matchDisplay}</span>
                        ${q ? `<button id="agyis-search-clear" title="Clear search (Esc)" style="background: none; border: none; color: #B59AA4; cursor: pointer; padding: 0 2px; display: inline-flex; align-items: center;">${svgIcon("close", 11)}</button>` : ""}
                    </div>
                </div>
                <div class="agyis-hud-header-right">
                    <div role="group" aria-label="Debug view layout" style="display: inline-flex; border: 1px solid #331B26; border-radius: 6px; overflow: hidden;">
                        <button id="agyis-layout-side"
                                class="agyis-hud-btn ${isSide ? "active" : ""}"
                                style="border: none; border-radius: 0;"
                                title="Side-by-side layout">${svgIcon("split")} Side-by-Side</button>
                        <button id="agyis-layout-stack"
                                class="agyis-hud-btn ${isStack ? "active" : ""}"
                                style="border: none; border-radius: 0;"
                                title="Stacked layout">${svgIcon("stack")} Stacked</button>
                    </div>
                    <button id="agyis-maximize-btn" class="agyis-hud-btn" title="Toggle Maximize">${state.isMaximized ? `${svgIcon("restore")} Restore` : `${svgIcon("maximize")} Maximize`}</button>
                    <button id="agyis-close-btn" class="agyis-hud-btn" title="Close (Escape)">${svgIcon("close")}</button>
                </div>
            </div>
        `;
    }

    /**
     * Binds event listeners for all interactive header controls.
     */
    function bindHudHeaderEvents(hudEl, state, cur, renderCallback, selectStepCallback) {
        if (!hudEl) return;

        // Conversation dropdown selection
        hudEl.querySelector("#agyis-convo-select")?.addEventListener("change", (e) => {
            if (e.target.value && typeof window.__agyis_hud_load_convo === "function") {
                window.__agyis_hud_load_convo(e.target.value);
            }
        });

        // Refresh button (refreshes active viewed conversation, falling back to URL context)
        hudEl.querySelector("#agyis-refresh-btn")?.addEventListener("click", () => {
            const targetId = state.convoId
                || (typeof window.detectActiveConversationContext === "function" ? window.detectActiveConversationContext() : null)
                || (typeof window.__agyis_extract_convo_id === "function" ? window.__agyis_extract_convo_id() : null);
            if (targetId && typeof window.__agyis_hud_load_convo === "function") {
                const btn = hudEl.querySelector("#agyis-refresh-btn");
                if (btn) btn.innerHTML = `${svgIcon("refresh")} ...`;
                const preserve = Boolean(state.convoId && targetId === state.convoId);
                Promise.resolve(window.__agyis_hud_load_convo(targetId, { preserveCursor: preserve })).finally(() => {
                    if (btn) btn.innerHTML = `${svgIcon("refresh")} Refresh`;
                });
            }
        });

        // Close & Maximize buttons
        hudEl.querySelector("#agyis-close-btn")?.addEventListener("click", () => {
            if (typeof global.__agyis_on_hud_close === "function") {
                global.__agyis_on_hud_close();
            } else {
                hudEl.style.display = "none";
            }
        });
        hudEl.querySelector("#agyis-maximize-btn")?.addEventListener("click", () => {
            state.isMaximized = !state.isMaximized;
            if (renderCallback) renderCallback();
        });

        // Layout orientation buttons
        hudEl.querySelector("#agyis-layout-side")?.addEventListener("click", () => {
            state.layoutOrientation = "horizontal";
            try { localStorage.setItem("jetski_debug_v2_layout_orientation", "horizontal"); } catch (_) {}
            if (renderCallback) renderCallback();
        });
        hudEl.querySelector("#agyis-layout-stack")?.addEventListener("click", () => {
            state.layoutOrientation = "vertical";
            try { localStorage.setItem("jetski_debug_v2_layout_orientation", "vertical"); } catch (_) {}
            if (renderCallback) renderCallback();
        });

        // Subagents dropdown toggle
        hudEl.querySelector("#agyis-subagents-dropdown-toggle")?.addEventListener("click", (e) => {
            e.stopPropagation();
            state.subagentsDropdownOpen = !state.subagentsDropdownOpen;
            const menu = hudEl.querySelector("#agyis-subagents-menu");
            if (menu) menu.style.display = state.subagentsDropdownOpen ? "block" : "none";
            const arrow = hudEl.querySelector("#agyis-subagents-dropdown-toggle .agyis-subagents-arrow, #agyis-subagents-dropdown-toggle span:last-child");
            if (arrow) arrow.style.transform = state.subagentsDropdownOpen ? "rotate(180deg)" : "rotate(0deg)";
        });

        // Subagent item click (jump directly to child subagent conversation)
        hudEl.querySelectorAll(".agyis-subagent-item").forEach(el => {
            el.addEventListener("click", (e) => {
                e.stopPropagation();
                const sid = el.getAttribute("data-sub-id");
                state.subagentsDropdownOpen = false;
                const menu = hudEl.querySelector("#agyis-subagents-menu");
                if (menu) menu.style.display = "none";
                const arrow = hudEl.querySelector("#agyis-subagents-dropdown-toggle .agyis-subagents-arrow, #agyis-subagents-dropdown-toggle span:last-child");
                if (arrow) arrow.style.transform = "rotate(0deg)";

                const applySnapshotState = (targetData, fallbackCid) => {
                    state.currentData = targetData;
                    state.convoId = fallbackCid || targetData.conversation_id || targetData.id || state.convoId;
                    if (targetData.model) state.sessionModel = targetData.model;
                    if (typeof window.__agyis_hud_sync === "function") {
                        window.__agyis_hud_sync(state);
                    } else if (global.__agyis_utils && typeof global.__agyis_utils.syncToLatestState === "function") {
                        global.__agyis_utils.syncToLatestState(state);
                    } else {
                        const checkpoints = targetData.checkpoints || [];
                        const steps = targetData.steps || [];
                        state.activeCheckpointIndex = checkpoints.length > 0 ? checkpoints.length - 1 : -1;
                        state.selectedIndex = Math.max(0, steps.length - 1);
                        state.tablePage = Math.max(0, Math.ceil(steps.length / (state.pageSize || 50)) - 1);
                        state.timelinePage = Math.max(0, Math.ceil(steps.length / 200) - 1);
                    }
                    if (renderCallback) renderCallback();
                };

                const subTraj = cur && cur.subagent_trajectories ? cur.subagent_trajectories[sid] : null;
                if (sid && typeof window.__agyis_hud_load_convo === "function") {
                    Promise.resolve(window.__agyis_hud_load_convo(sid)).then((loaded) => {
                        if (!loaded && subTraj) applySnapshotState(subTraj, sid);
                    });
                } else if (subTraj) {
                    applySnapshotState(subTraj, sid);
                }
            });
        });

        // Parent conversation return button (1-click ← Parent jump)
        hudEl.querySelector("#agyis-parent-btn")?.addEventListener("click", () => {
            if (cur && cur.parent_id && typeof window.__agyis_hud_load_convo === "function") {
                window.__agyis_hud_load_convo(cur.parent_id);
            } else if (state.rootData) {
                state.currentData = state.rootData;
                state.convoId = state.rootData.conversation_id || state.rootData.id || state.convoId;
                if (state.rootData.model) state.sessionModel = state.rootData.model;
                if (typeof window.__agyis_hud_sync === "function") {
                    window.__agyis_hud_sync(state);
                } else if (global.__agyis_utils && typeof global.__agyis_utils.syncToLatestState === "function") {
                    global.__agyis_utils.syncToLatestState(state);
                } else {
                    const checkpoints = state.rootData.checkpoints || [];
                    const steps = state.rootData.steps || [];
                    state.activeCheckpointIndex = checkpoints.length > 0 ? checkpoints.length - 1 : -1;
                    state.selectedIndex = Math.max(0, steps.length - 1);
                    state.tablePage = Math.max(0, Math.ceil(steps.length / (state.pageSize || 50)) - 1);
                    state.timelinePage = Math.max(0, Math.ceil(steps.length / 200) - 1);
                }
                if (renderCallback) renderCallback();
            }
        });

        // Debounced search input (handles both input and change, resetting counter cleanly when cleared)
        const searchInputEl = hudEl.querySelector("#agyis-search-input");
        const applySearchQuery = (val, selStart, selEnd, immediate) => {
            if (state.searchDebounceTimer) {
                clearTimeout(state.searchDebounceTimer);
                state.searchDebounceTimer = null;
            }
            const commit = () => {
                state.searchDebounceTimer = null;
                state.filterQuery = val;
                state.currentMatchIdx = -1;
                const curSteps = (cur && cur.steps) || [];
                const utils = global.__agyis_utils || {};
                const nextFiltered = typeof utils.computeFilteredIndices === "function"
                    ? utils.computeFilteredIndices(curSteps, val)
                    : [];
                state.searchMatchIndices = nextFiltered;
                const pageSize = state.pageSize || 50;
                if (!String(val || "").trim()) {
                    state.tablePage = Math.floor(Math.max(0, state.selectedIndex || 0) / pageSize);
                } else {
                    const matchPos = nextFiltered.indexOf(state.selectedIndex);
                    state.tablePage = matchPos >= 0 ? Math.floor(matchPos / pageSize) : 0;
                }
                if (renderCallback) renderCallback();
                const inputEl = hudEl.querySelector("#agyis-search-input");
                if (inputEl && (typeof document === "undefined" || document.activeElement !== inputEl) && typeof inputEl.focus === "function") {
                    inputEl.focus();
                    if (typeof inputEl.setSelectionRange === "function" && typeof selStart === "number") {
                        inputEl.setSelectionRange(selStart, typeof selEnd === "number" ? selEnd : selStart);
                    }
                }
            };
            if (immediate || !String(val || "").trim()) commit();
            else state.searchDebounceTimer = setTimeout(commit, 150);
        };
        searchInputEl?.addEventListener("input", (e) => {
            const val = e.target.value;
            const selStart = typeof e.target.selectionStart === "number" ? e.target.selectionStart : val.length;
            const selEnd = typeof e.target.selectionEnd === "number" ? e.target.selectionEnd : val.length;
            applySearchQuery(val, selStart, selEnd, false);
        });
        searchInputEl?.addEventListener("change", (e) => {
            const val = e.target.value;
            if (!String(val || "").trim() || val !== (state.filterQuery || "")) {
                applySearchQuery(val, val.length, val.length, true);
            }
        });

        // Search keyboard navigation (Enter: Next match starting at 0, Shift+Enter: Prev match, Esc: Clear)
        hudEl.querySelector("#agyis-search-input")?.addEventListener("keydown", (e) => {
            if (e.key === "Enter" && state.searchMatchIndices && state.searchMatchIndices.length > 0) {
                e.preventDefault();
                const len = state.searchMatchIndices.length;
                const curMatch = typeof state.currentMatchIdx === "number" ? state.currentMatchIdx : -1;
                if (curMatch < 0 || curMatch >= len) {
                    state.currentMatchIdx = e.shiftKey ? (len - 1) : 0;
                } else {
                    state.currentMatchIdx = e.shiftKey
                        ? (curMatch - 1 + len) % len
                        : (curMatch + 1) % len;
                }
                if (selectStepCallback) {
                    selectStepCallback(state.searchMatchIndices[state.currentMatchIdx]);
                }
            } else if (e.key === "Escape") {
                if (state.searchDebounceTimer) {
                    clearTimeout(state.searchDebounceTimer);
                    state.searchDebounceTimer = null;
                }
                if (e.target && typeof e.target.value === "string") e.target.value = "";
                state.filterQuery = "";
                state.currentMatchIdx = -1;
                state.tablePage = Math.floor(Math.max(0, state.selectedIndex || 0) / (state.pageSize || 50));
                if (renderCallback) renderCallback();
            }
        });

        // Clear search button
        hudEl.querySelector("#agyis-search-clear")?.addEventListener("click", () => {
            if (state.searchDebounceTimer) {
                clearTimeout(state.searchDebounceTimer);
                state.searchDebounceTimer = null;
            }
            const inputEl = hudEl.querySelector("#agyis-search-input");
            if (inputEl && typeof inputEl.value === "string") inputEl.value = "";
            state.filterQuery = "";
            state.currentMatchIdx = -1;
            state.tablePage = Math.floor(Math.max(0, state.selectedIndex || 0) / (state.pageSize || 50));
            if (renderCallback) renderCallback();
        });
    }

    // Export module onto window namespace
    global.renderHudHeader = renderHudHeader;
    global.bindHudHeaderEvents = bindHudHeaderEvents;

})(typeof window !== "undefined" ? window : globalThis);
