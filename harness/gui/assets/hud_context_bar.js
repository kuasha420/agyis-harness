// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Arafat Zahan (@kuasha420)
// Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
// Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

/**
 * hud_context_bar.js — Proportional Context Bar Component (Wtc / Atc Parity).
 * 
 * Implements the canonical Antigravity 2.26.0 Wtc context bar with Atc multi-row
 * slice packing, ztc dynamic inflation optimization (10% threshold / 2% width delta gate),
 * 2px sub-pixel clamping (xtc), normalized context capacity t = (m/n)*p, and full granular
 * attribution for individual system prompt sections and native/MCP tools.
 */

(function(global) {
    "use strict";

    const _u = () => global.__agyis_utils || {};
    const _fallbackEscapeHtml = (val) => String(val ?? "").replace(/[&<>"']/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
    const escapeHtml = (val) => (_u().escapeHtml ? _u().escapeHtml(val) : _fallbackEscapeHtml(val));
    const cssEscape = (val) => (_u().cssEscape ? _u().cssEscape(val) : String(val ?? ""));
    const THIRD_PARTY_CACHE_TTL_S = 300;
    const THIRD_PARTY_CACHE_WARN_S = 60;
    const _CLAUDE_MODEL_RE = /(?:claude|anthropic|sonnet|opus|haiku)/i;

    function _resolveModelPricing(modelId) {
        const norm = String(modelId || "").trim().toLowerCase().replace(/[_ ]+/g, "-");
        if (norm.includes("carbon")) return { family: "gemini-4-carbon", pool: "gemini", inPerM: 12.0, readPerM: 0.60, writePerM: 0.0, writeFrac: 0.0 };
        if (norm.includes("opus")) return { family: "claude-opus-5-5", pool: "3p", inPerM: 4.0, readPerM: 0.20, writePerM: 5.0, writeFrac: 0.91 };
        if (norm.includes("sonnet") || _CLAUDE_MODEL_RE.test(norm)) return { family: "claude-sonnet-5-5", pool: "3p", inPerM: 2.0, readPerM: 0.10, writePerM: 2.5, writeFrac: 0.91 };
        if (norm.includes("neon")) return { family: "gemini-4-neon", pool: "gemini", inPerM: 3.0, readPerM: 0.15, writePerM: 0.0, writeFrac: 0.0 };
        if (norm.includes("helium")) return { family: "gemini-helium", pool: "gemini", inPerM: 1.5, readPerM: 0.075, writePerM: 0.0, writeFrac: 0.0 };
        return { family: "gemini-4-hydrogen", pool: "gemini", inPerM: 1.5, readPerM: 0.075, writePerM: 0.0, writeFrac: 0.0 };
    }

    function compute3pCacheTtl(modelId, lastStepEpoch, nowEpoch, contextTokens) {
        if (!_CLAUDE_MODEL_RE.test(String(modelId || ""))) return null;
        const rawLast = Number(lastStepEpoch);
        if (!Number.isFinite(rawLast) || rawLast <= 0) return null;
        const lastSec = rawLast > 1e11 ? rawLast / 1000 : rawLast;
        const rawNow = nowEpoch === undefined || nowEpoch === null ? (Date.now() / 1000) : Number(nowEpoch);
        const nowSec = Number.isFinite(rawNow) ? (rawNow > 1e11 ? rawNow / 1000 : rawNow) : (Date.now() / 1000);
        const pricing = _resolveModelPricing(modelId);
        const writePerM = pricing.writePerM > 0 ? pricing.writePerM : pricing.inPerM * 1.25;
        const readPerM = pricing.readPerM > 0 ? pricing.readPerM : pricing.inPerM * 0.10;
        const elapsedS = Math.max(0, nowSec - lastSec);
        const remainingS = Math.max(0, THIRD_PARTY_CACHE_TTL_S - elapsedS);
        const tokens = Math.max(0, Math.round(Number(contextTokens) || 0));
        const rewriteDeltaUsd = Number(((tokens * Math.max(0, writePerM - readPerM)) / 1e6).toFixed(4));
        const isCold = remainingS <= 0;
        const remInt = isCold ? 0 : Math.ceil(remainingS);
        const mm = String(Math.floor(remInt / 60)).padStart(2, "0");
        const ss = String(remInt % 60).padStart(2, "0");
        const state = isCold ? "cold" : (remainingS <= THIRD_PARTY_CACHE_WARN_S ? "warning" : "warm");
        const label = isCold ? `COLD (+$${rewriteDeltaUsd.toFixed(2)} rewrite)` : `3P CACHE ${mm}:${ss}`;
        return {
            active: true, model: pricing.family, pool: "3p", ttlSeconds: THIRD_PARTY_CACHE_TTL_S,
            elapsedSeconds: Number(elapsedS.toFixed(1)), remainingSeconds: Number(remainingS.toFixed(1)),
            countdown: `${mm}:${ss}`, isCold, state, contextTokens: tokens, rewriteDeltaUsd,
            lastStepEpochS: lastSec, lastStepMs: lastSec * 1000, label,
        };
    }

    function estimateForkColdPrefill(modelId, contextTokens) {
        const pricing = _resolveModelPricing(modelId);
        const tokens = Math.max(0, Math.round(Number(contextTokens) || 0));
        const coldCostUsd = Number((
            pricing.writeFrac > 0 && pricing.writePerM > 0
                ? ((tokens * pricing.writeFrac * pricing.writePerM) + (tokens * (1 - pricing.writeFrac) * pricing.inPerM)) / 1e6
                : (tokens * pricing.inPerM) / 1e6
        ).toFixed(4));
        const warmCostUsd = Number(((tokens * pricing.readPerM) / 1e6).toFixed(4));
        const extraCostUsd = Number(Math.max(0, coldCostUsd - warmCostUsd).toFixed(4));
        return {
            model: pricing.family, pool: pricing.pool, contextTokens: tokens,
            inheritedCachePct: 0, coldPrefillTokens: tokens, coldCostUsd, warmCostUsd, extraCostUsd,
            label: tokens > 0 ? `Fork: +$${extraCostUsd.toFixed(2)}` : "Fork: $0.00",
            tooltip: tokens > 0
                ? `Fork inherits 0% KV cache: ${tokens.toLocaleString()} tok cold re-prefill (~$${coldCostUsd.toFixed(4)}, +$${extraCostUsd.toFixed(4)} vs warm)`
                : "No active context tokens to re-prefill on fork",
        };
    }

    function _extractLatestStepEpochS(cur, steps) {
        if (cur && Number.isFinite(Number(cur.last_step_epoch_s)) && Number(cur.last_step_epoch_s) > 0) {
            const v = Number(cur.last_step_epoch_s);
            return v > 1e11 ? v / 1000 : v;
        }
        const list = Array.isArray(steps) ? steps : [];
        for (let i = list.length - 1; i >= 0; i--) {
            const st = list[i];
            if (!st || typeof st !== "object") continue;
            const ms = Number(st.timestamp_ms || 0);
            if (Number.isFinite(ms) && ms > 0) return ms > 1e11 ? ms / 1000 : ms;
            const iso = st.completed_at || st.created_at || st.timestamp;
            if (typeof iso === "string" && iso.trim()) {
                const parsed = Date.parse(iso);
                if (Number.isFinite(parsed) && parsed > 0) return parsed / 1000;
            }
        }
        return null;
    }

    function stopTtlTimer() {
        if (global.__agyis_3p_ttl_timer) {
            try { clearInterval(global.__agyis_3p_ttl_timer); } catch (_) {}
            global.__agyis_3p_ttl_timer = null;
        }
    }

    /**
     * Clamped segment width function (xtc).
     * Enforces a minimum clickable width (minSegmentPx, default 2px) for any segment with tokens > 0.
     */
    function xtc(segment, pxPerToken, minSegmentPx) {
        const tokens = segment && (segment.tokens || 0) > 0 ? segment.tokens : 0;
        return tokens > 0 ? Math.max(tokens * pxPerToken, minSegmentPx) : 0;
    }

    /**
     * Evaluates visual layout metrics and pixel inflation for a given row count candidate (ytc).
     */
    function ytc(segments, capacityTokens, containerWidth, minSegmentPx, rowsCount) {
        const capacityPx = containerWidth * rowsCount;
        const pxPerToken = capacityTokens > 0 ? capacityPx / capacityTokens : 0;
        let usedPx = 0;
        let trueUsedPx = 0;
        for (let i = 0; i < segments.length; i++) {
            const tok = segments[i].tokens || 0;
            usedPx += xtc(segments[i], pxPerToken, minSegmentPx);
            trueUsedPx += (tok > 0 ? tok : 0) * pxPerToken;
        }
        return {
            capacityPx: capacityPx,
            pxPerToken: pxPerToken,
            usedPx: usedPx,
            trueUsedPx: trueUsedPx,
            inflationPx: usedPx - trueUsedPx,
        };
    }

    /**
     * Determines optimal row count using the two-gate inflation algorithm (ztc).
     * Gate 1: If inflation is <= 10% of true tokens, single or current row layout is acceptable.
     * Gate 2: If adding another row reduces visual distortion by < 2% of container width, terminate.
     */
    function ztc(segments, capacityTokens, containerWidth, minSegmentPx, maxRows) {
        let current = ytc(segments, capacityTokens, containerWidth, minSegmentPx, 1);
        for (let r = 1; r < maxRows; r++) {
            if (current.inflationPx <= 0.10 * current.trueUsedPx) {
                return r;
            }
            const next = ytc(segments, capacityTokens, containerWidth, minSegmentPx, r + 1);
            if (current.inflationPx - next.inflationPx < 0.02 * containerWidth) {
                return r;
            }
            current = next;
        }
        return maxRows;
    }

    /**
     * Multi-row continuous slice packing engine (Atc).
     * Computes optimal row count, scales overflow, and slices continuous segments across rows.
     */
    function Atc(segments, capacityTokens, containerWidth, options) {
        const opts = options || {};
        const minSegmentPx = opts.minSegmentPx ?? 2;
        const maxRows = Math.min(8, Math.max(1, opts.maxRows ?? 8));
        const emptyResult = { rows: [], rowCount: 1, inflationPx: 0 };

        if (!segments || segments.length === 0 || !Number.isFinite(containerWidth) || !Number.isFinite(capacityTokens) || containerWidth <= 0 || capacityTokens <= 0) {
            return emptyResult;
        }

        const rowCount = ztc(segments, capacityTokens, containerWidth, minSegmentPx, maxRows);
        const layout = ytc(segments, capacityTokens, containerWidth, minSegmentPx, rowCount);
        const scaleFactor = layout.usedPx > layout.capacityPx ? layout.capacityPx / layout.usedPx : 1.0;
        const segmentWidths = segments.map(s => xtc(s, layout.pxPerToken, minSegmentPx) * scaleFactor);
        const unusedPx = Math.max(0, layout.capacityPx - layout.usedPx * scaleFactor);

        const rows = [];
        for (let r = 0; r < rowCount; r++) rows.push([]);

        let cursorPx = 0;
        const placeCell = (seg, widthPx, keyPrefix, showDivider) => {
            let remainingWidth = widthPx;
            let subIndex = 0;
            while (remainingWidth > 1e-6) {
                const rowIndex = Math.min(rows.length - 1, Math.floor((cursorPx + 1e-6) / containerWidth));
                const rowStartPx = cursorPx - rowIndex * containerWidth;
                const availableInRow = containerWidth - rowStartPx;
                if (availableInRow <= 1e-6) break;

                const sliceWidth = Math.min(remainingWidth, availableInRow);
                remainingWidth -= sliceWidth;
                cursorPx += sliceWidth;

                const isDone = remainingWidth <= 1e-6;
                const fillsRow = sliceWidth >= availableInRow - 1e-6;

                rows[rowIndex].push({
                    key: `${keyPrefix}#${subIndex}`,
                    segment: seg,
                    startFraction: rowStartPx / containerWidth,
                    widthFraction: sliceWidth / containerWidth,
                    sliceTokens: seg ? Math.round(seg.tokens * (sliceWidth / Math.max(1e-6, widthPx))) : Math.round(sliceWidth / Math.max(1e-6, layout.pxPerToken)),
                    continuesFromPreviousRow: subIndex > 0,
                    continuesOnNextRow: !isDone,
                    showDividerAfter: showDivider && isDone && !fillsRow,
                });
                subIndex++;
            }
        };

        segments.forEach((seg, idx) => {
            const nextSeg = segments[idx + 1];
            const showDivider = nextSeg !== undefined && nextSeg.colorKey === seg.colorKey;
            placeCell(seg, segmentWidths[idx], `${idx}:${seg.id}`, showDivider);
        });

        if (unusedPx > 1e-6) {
            placeCell(null, unusedPx, "unused", false);
        }

        return { rows: rows, rowCount: rowCount, inflationPx: layout.inflationPx * scaleFactor, pxPerToken: layout.pxPerToken };
    }

    /**
     * Canonical palette lookup delegated to Crimson Regent SSOT (hud_theme.js).
     */
    const getPromptPalette = () => (global.__agyis_theme && global.__agyis_theme.PROMPT_PALETTE) || {};

    /**
     * Builds individual segments from protobuf token breakdown groups (Group 1 & 2) and checkpoint window steps.
     * Implements the Operator Directive for granular individual section and tool attributions.
     */
    function extractGranularSegments(cur, state, steps, activeCheckpoint, checkpointSteps, maxTokens) {
        const segments = [];
        const breakdown = cur.token_breakdown || {};
        const promptPalette = getPromptPalette();

        // 1. Granular System Prompt Sections (from token_breakdown.groups Group 1 or system_prompt_slices)
        const sysSlices = cur.system_prompt_slices || [];
        if (sysSlices.length > 0) {
            sysSlices.forEach((sl, sidx) => {
                const tok = sl.tokens || 0;
                if (tok > 0) {
                    const tagKey = (sl.tag || sl.name || "").toLowerCase().replace(/[^a-z0-9_]/g, "_");
                    const color = sl.color || promptPalette[tagKey] || "#A78BFA";
                    segments.push({
                        id: `prompt-section-${sidx}`,
                        itemKey: `prompt-section-${sidx}`,
                        type: "system_prompt_section",
                        sectionName: sl.name,
                        label: `Prompt: ${sl.name}`,
                        tokens: tok,
                        color: color,
                        colorKey: "bg-indigo-500",
                        tooltipContent: `System Prompt [${sl.name}]: ${tok.toLocaleString()} tokens`,
                    });
                }
            });
        } else if ((breakdown.system_prompt || 0) > 0) {
            segments.push({
                id: "prompt-section-root",
                itemKey: "prompt-section-root",
                type: "system_prompt",
                label: "System Prompt",
                tokens: breakdown.system_prompt,
                color: "#A78BFA",
                colorKey: "bg-indigo-500",
                tooltipContent: `Base System Instructions: ${breakdown.system_prompt.toLocaleString()} tokens`,
            });
        }

        // 2. Granular Tool Definitions (from token_breakdown.groups Group 2/4 or tool_def_slices)
        const toolSlices = cur.tool_def_slices || [];
        if (toolSlices.length > 0) {
            toolSlices.forEach((tl, tidx) => {
                const tok = tl.tokens || 0;
                if (tok > 0) {
                    const isMcp = Boolean(tl.server_name || tl.is_mcp);
                    const color = tl.color || (isMcp ? "#14B8A6" : "#2DD4BF");
                    const itemKey = `tool-def-${tl.name}`;
                    segments.push({
                        id: `tool-def-${tidx}`,
                        itemKey: itemKey,
                        type: "tool_definition",
                        toolName: tl.name,
                        serverName: tl.server_name || "",
                        label: `Tool: ${tl.name}`,
                        tokens: tok,
                        color: color,
                        colorKey: "bg-cyan-500",
                        tooltipContent: isMcp
                            ? `MCP Tool [${tl.server_name} -> ${tl.name}]: ${tok.toLocaleString()} tokens`
                            : `Native Tool [${tl.name}]: ${tok.toLocaleString()} tokens`,
                    });
                }
            });
        } else if ((breakdown.tool_defs || 0) > 0) {
            segments.push({
                id: "tool-defs-root",
                itemKey: "tool-defs-root",
                type: "tool_definition",
                label: "Tool Definitions",
                tokens: breakdown.tool_defs,
                color: "#2DD4BF",
                colorKey: "bg-cyan-500",
                tooltipContent: `Tool Schemas: ${breakdown.tool_defs.toLocaleString()} tokens`,
            });
        }

        // 3. Compaction Checkpoint Milestone (if checkpoint window starts with or contains checkpoint)
        const hasCpInWindow = checkpointSteps.some(s => s.type === "CHECKPOINT");
        const windowCpTok = (activeCheckpoint && activeCheckpoint.token_breakdown && activeCheckpoint.token_breakdown.checkpoint) || breakdown.checkpoint || 0;
        if (!hasCpInWindow && activeCheckpoint && activeCheckpoint.has_checkpoint && windowCpTok > 0) {
            segments.push({
                id: "checkpoint-summary",
                itemKey: `checkpoint-${activeCheckpoint.start_index}`,
                type: "checkpoint",
                label: "Compaction Checkpoint",
                tokens: windowCpTok,
                color: "#2AD089",
                colorKey: "bg-green-600",
                tooltipContent: activeCheckpoint.summary || "Compacted Context Summary",
            });
        }

        // 4. Checkpoint Window Steps (User prompts, Model outputs, Tool calls)
        checkpointSteps.forEach((s, offset) => {
            const arrIdx = activeCheckpoint ? (activeCheckpoint.start_index + offset) : offset;
            const displayIdx = s.step_index !== undefined ? s.step_index : arrIdx;
            const sTok = s.tokens || Math.round((s.size_bytes || 100) / 3.5);
            let segColor = "#60A5FA";
            let segColorKey = "bg-blue-600";
            let segLabel = `Step #${displayIdx}: ${s.type || "STEP"}`;

            const stUpper = s.type || "";
            if (stUpper === "PLANNER_RESPONSE" || stUpper === "MODEL_OUTPUT") {
                segColor = "#F5B74F";
                segColorKey = "bg-amber-600";
            } else if (stUpper === "CHECKPOINT") {
                segColor = "#2AD089";
                segColorKey = "bg-green-600";
                segLabel = `Step #${displayIdx}: Checkpoint`;
            } else if (/ERROR|FAIL|CANCEL/.test(stUpper) || s.status === "ERROR" || s.status === "FAILED") {
                segColor = "#FF6B6B";
                segColorKey = "bg-red-600";
            } else if (/COMMAND|TOOL|FILE|EDIT|WRITE|REPLACE|SEARCH|SWARM|BOARD|WORKFLOW|TASK|PLAN|FOCUS|STEPS|QUESTION|MCP|RESOURCE|MARKETPLACE|PLUGIN/.test(stUpper)) {
                segColor = "#2DD4BF";
                segColorKey = "bg-teal-600";
            } else if (stUpper === "SYSTEM" || stUpper === "SYSTEM_MESSAGE") {
                segColor = "#C084FC";
                segColorKey = "bg-purple-600";
            } else if (stUpper !== "USER_INPUT" && stUpper !== "USER") {
                segColor = "#94A3B8";
                segColorKey = "bg-slate-500";
            }

            let tip = s.thinking || s.content || "";
            if (s.type === "CHECKPOINT") tip = s.compaction_summary || s.summary || s.sessionSummary || tip || "Checkpoint";
            if (!tip && (s.tool_calls || []).length > 0) tip = s.tool_calls.map(tc => tc.name).join(", ");
            tip = tip.replace(/\n/g, " ").slice(0, 160);

            segments.push({
                id: `step-${arrIdx}`,
                itemKey: `step-${arrIdx}`,
                type: "step",
                stepIndex: arrIdx,
                label: segLabel,
                tokens: sTok,
                color: segColor,
                colorKey: segColorKey,
                tooltipContent: tip || segLabel,
            });
        });

        // 5. Unattributed Overhead (Remains 0 in honest SSOT mode)
        const unattrTok = Math.max(0, (activeCheckpoint && activeCheckpoint.unattributed !== undefined)
            ? activeCheckpoint.unattributed
            : ((breakdown && breakdown.unattributed) || 0));
        if (unattrTok > 0) {
            segments.push({
                id: "unattributed-context",
                itemKey: "unattributed-context",
                type: "unattributed",
                label: "Unattributed Overhead",
                tokens: unattrTok,
                color: "#8C707B",
                colorKey: "bg-slate-500",
                tooltipContent: `Unattributed Tokens: ${unattrTok.toLocaleString()}`,
            });
        }

        return segments;
    }

    /**
     * Main context bar rendering function.
     * Computes normalized capacity t = (m/n)*p and runs Atc multi-row layout.
     */
    function renderContextBar(cur, state, steps, activeCheckpoint, checkpointSteps, maxTokens, containerWidth) {
        const segments = extractGranularSegments(cur, state, steps, activeCheckpoint, checkpointSteps, maxTokens);
        const rawSegmentsSum = segments.reduce((acc, seg) => acc + (seg.tokens || 0), 0);
        const checkpoints = (cur && cur.checkpoints) || [];
        const isLatestCheckpoint = (state.activeCheckpointIndex === -1 || state.activeCheckpointIndex === checkpoints.length - 1);
        const selectedCheckpointTotal = (activeCheckpoint && activeCheckpoint.total_tokens !== undefined)
            ? (activeCheckpoint.total_tokens || 0)
            : (isLatestCheckpoint ? (cur.total_tokens || 0) : rawSegmentsSum);
        const activeTokensSum = selectedCheckpointTotal > 0 ? selectedCheckpointTotal : rawSegmentsSum;
        const totalTokens = activeTokensSum;

        const ROW_CAPACITY = Math.max(64000, Math.ceil(maxTokens / 4));
        const rowCount = Math.min(4, Math.max(1, Math.ceil(activeTokensSum / ROW_CAPACITY)));
        const totalActiveCapacity = rowCount * ROW_CAPACITY;
        const scaleFactor = (activeTokensSum > 0 && rawSegmentsSum > 0)
            ? (activeTokensSum / rawSegmentsSum)
            : 1.0;

        if (rawSegmentsSum === 0 && activeTokensSum > 0) {
            segments.push({ id: "context-gap", itemKey: "context-gap", type: "unattributed", label: "Unattributed Context", tokens: activeTokensSum, color: "#8C707B", colorKey: "bg-slate-500", tooltipContent: `Unattributed Context (${activeTokensSum.toLocaleString()} tokens)` });
        }

        const rows = [];
        for (let r = 0; r < rowCount; r++) rows.push([]);
        const rowPx = Math.max(200, Number.isFinite(containerWidth) && containerWidth > 0 ? containerWidth : 800);
        let tCursor = 0;
        let placedTotal = 0;
        segments.forEach((seg, sIdx) => {
            const rawScaled = Math.max(0, (seg.tokens || 0) * scaleFactor);
            let segTokens = Math.max(0, Math.round(rawScaled));
            if (scaleFactor !== 1.0 && sIdx === segments.length - 1) {
                const residual = Math.round(activeTokensSum - placedTotal);
                segTokens = Math.max(0, residual);
            }
            const segStart = tCursor;
            const segEnd = Math.min(rowCount * ROW_CAPACITY, tCursor + segTokens);
            tCursor = segStart + segTokens;
            placedTotal += segTokens;
            let sliceCursor = segStart;
            while (sliceCursor < segEnd) {
                const r = Math.min(rowCount - 1, Math.floor(sliceCursor / ROW_CAPACITY));
                const rowEndTokens = (r + 1) * ROW_CAPACITY;
                const sliceEnd = Math.min(segEnd, rowEndTokens);
                const sliceTokens = Math.max(0, sliceEnd - sliceCursor);
                const startFraction = Math.min(1, Math.max(0, (sliceCursor - r * ROW_CAPACITY) / ROW_CAPACITY));
                // Apply xtc minimum clickable pixel floor for non-zero segments
                const minSegPx = xtc({ tokens: sliceTokens }, rowPx / ROW_CAPACITY, 2);
                const minFraction = Math.min(1 - startFraction, minSegPx / rowPx);
                const widthFraction = Math.min(1 - startFraction, Math.max(minFraction, sliceTokens / ROW_CAPACITY));
                if (sliceTokens > 0) {
                    rows[r].push({ segment: seg, startFraction, widthFraction, sliceTokens });
                }
                sliceCursor = sliceEnd;
                if (sliceEnd >= rowEndTokens && r === rowCount - 1) break;
            }
        });

        let uCursor = Math.min(tCursor, totalActiveCapacity);
        while (uCursor < totalActiveCapacity) {
            const r = Math.min(rowCount - 1, Math.floor(uCursor / ROW_CAPACITY));
            const rowEndTokens = (r + 1) * ROW_CAPACITY;
            const sliceEnd = Math.min(totalActiveCapacity, rowEndTokens);
            const sliceTokens = Math.max(0, sliceEnd - uCursor);
            const startFraction = Math.min(1, Math.max(0, (uCursor - r * ROW_CAPACITY) / ROW_CAPACITY));
            const widthFraction = Math.min(1 - startFraction, Math.max(0, sliceTokens / ROW_CAPACITY));
            if (sliceTokens > 0) {
                rows[r].push({ segment: null, startFraction, widthFraction, sliceTokens });
            }
            uCursor = sliceEnd;
        }

        const inferCtx = _u().inferModelContextWindow;
        const p = maxTokens || (inferCtx ? inferCtx((cur && cur.model) || (state && state.sessionModel)) : 256000);
        const n = activeTokensSum;
        const rawFillPct = p > 0 ? (n / p) * 100 : 0;
        const clampedFillPct = Math.min(100, rawFillPct).toFixed(1);
        const effProvisional = (activeCheckpoint && activeCheckpoint.is_provisional !== undefined) ? activeCheckpoint.is_provisional : (cur && cur.is_provisional);
        const effCacheTokens = (activeCheckpoint && typeof activeCheckpoint.cache_tokens === "number") ? activeCheckpoint.cache_tokens : ((cur && cur.cache_tokens) || 0);
        const estBadge = effProvisional ? ' <span class="agyis-hud-pill agyis-hud-pill-amber" title="Provisional estimate">~est</span>' : "";
        const burnRate = (cur && cur.burn_rate_tokens_per_min) || 0;
        const burnBadge = burnRate > 0 ? ` <span class="agyis-hud-pill agyis-hud-pill-teal">${burnRate.toFixed(0)} tok/m</span>` : "";
        const cacheHitBadge = effCacheTokens > 0 ? ` <span class="agyis-hud-pill agyis-hud-pill-green">Cache: ${(effCacheTokens / 1000).toFixed(1)}k</span>` : "";
        const activeModel = (cur && (cur.model || cur.response_model)) || (state && state.sessionModel) || "";
        const lastStepSec = _extractLatestStepEpochS(cur, steps);
        const nowEpochS = (cur && typeof cur._now_epoch_s === "number")
            ? cur._now_epoch_s
            : (cur && typeof cur._now_ms === "number"
                ? cur._now_ms / 1000
                : (state && typeof state._now_epoch_s === "number" ? state._now_epoch_s : (Date.now() / 1000)));
        const ttl3p = compute3pCacheTtl(activeModel, lastStepSec, nowEpochS, n);
        const ttl3pClass = ttl3p ? (ttl3p.isCold ? "agyis-hud-pill-red" : (ttl3p.state === "warning" ? "agyis-hud-pill-amber" : "agyis-hud-pill-green")) : "";
        const ttl3pBadge = ttl3p
            ? ` <span id="agyis-3p-cache-ttl-pill" class="agyis-hud-pill ${ttl3pClass}" data-ttl-state="${escapeHtml(ttl3p.state)}" data-model="${escapeHtml(activeModel)}" data-last-step-s="${ttl3p.lastStepEpochS}" data-context-tokens="${n}" aria-live="polite" title="3P Claude 300s KV-cache TTL (cold rewrite +$${ttl3p.rewriteDeltaUsd.toFixed(4)} vs warm read)">${escapeHtml(ttl3p.label)}</span>`
            : "";
        const forkEst = n > 0 ? estimateForkColdPrefill(activeModel, n) : null;
        const forkBadge = forkEst
            ? ` <span id="agyis-fork-cost-pill" class="agyis-hud-pill agyis-hud-pill-zinc" data-cold-usd="${forkEst.coldCostUsd}" data-extra-usd="${forkEst.extraCostUsd}" title="${escapeHtml(forkEst.tooltip)}">${escapeHtml(forkEst.label)}</span>`
            : "";

        const activeCpIdx = state.activeCheckpointIndex >= 0 ? state.activeCheckpointIndex : 0;
        const activeCp = checkpoints[activeCpIdx] || activeCheckpoint || { start_index: 0, end_index: steps.length - 1 };

        // Render rows HTML
        const trackHeight = rowCount <= 1 ? 24 : 14;
        let rowsHtml = "";
        rows.forEach((rowCells, rIdx) => {
            const cellsHtml = rowCells.map(cell => {
                const seg = cell.segment;
                const isUnused = seg === null;
                const isSelected = !isUnused && seg.stepIndex !== undefined && seg.stepIndex === state.selectedIndex;
                const isHovered = !isUnused && seg.itemKey && state.hoveredItemKey === seg.itemKey;
                const colorStyle = isUnused ? "" : `background: ${seg.color};`;
                const borderRight = isUnused ? "" : "border-right: 1px solid var(--agyis-seg-divider, rgba(0, 0, 0, 0.35));";
                const leftPct = (cell.startFraction * 100).toFixed(4);
                const widthPct = (cell.widthFraction * 100).toFixed(4);
                const stepIdxAttr = (!isUnused && seg.stepIndex !== undefined) ? `data-step-index="${seg.stepIndex}"` : "";
                const itemKeyAttr = (!isUnused && seg.itemKey) ? `data-item-key="${escapeHtml(seg.itemKey)}"` : "";

                return `
                    <button type="button"
                            class="agyis-context-segment ${isUnused ? "context-cell-unused" : ""} ${isSelected ? "context-cell-selected" : ""} ${isHovered ? "context-cell-hovered" : ""}"
                            ${stepIdxAttr}
                            ${itemKeyAttr}
                            data-seg-id="${escapeHtml(isUnused ? "unused" : seg.id)}"
                            data-seg-name="${escapeHtml(isUnused ? "Unused Capacity" : seg.label)}"
                            data-seg-tokens="${isUnused ? cell.sliceTokens : seg.tokens}"
                            data-seg-pct="${Math.min(100, (((isUnused ? cell.sliceTokens : seg.tokens) / p) * 100)).toFixed(1)}"
                            data-tooltip="${isUnused ? "" : escapeHtml(seg.tooltipContent || "")}"
                            aria-label="${escapeHtml(isUnused ? `Unused capacity: ${cell.sliceTokens.toLocaleString()} tokens` : `${seg.label}: ${seg.tokens.toLocaleString()}`)}"
                            style="position: absolute; top: 0; bottom: 0; left: ${leftPct}%; width: ${widthPct}%; ${colorStyle} ${borderRight}">
                    </button>
                `;
            }).join("");

            rowsHtml += `
                <div class="agyis-context-row-wrap">
                    <span class="agyis-context-row-label">${Math.round((rIdx * ROW_CAPACITY) / 1000)}k</span>
                    <div class="agyis-context-row-track" style="height: ${trackHeight}px;">
                        ${cellsHtml}
                    </div>
                </div>
            `;
        });

        return `
            <div class="agyis-context-bar-wrap">
                <div class="agyis-context-header">
                    <div class="agyis-context-title-group">
                        <span class="agyis-context-title">Context Window (${rowCount} row${rowCount > 1 ? "s" : ""})</span>
                        <div class="agyis-checkpoint-ctrl">
                            <button id="agyis-checkpoint-prev" class="agyis-hud-btn" ${activeCpIdx <= 0 ? 'disabled style="opacity:0.4; cursor:default;"' : ""} title="Previous checkpoint">◀ Prev Checkpoint</button>
                            <span class="agyis-checkpoint-label">Checkpoint ${activeCpIdx + 1} of ${Math.max(1, checkpoints.length)} (Steps #${activeCp.start_index}-#${activeCp.end_index})</span>
                            <button id="agyis-checkpoint-next" class="agyis-hud-btn" ${activeCpIdx >= checkpoints.length - 1 ? 'disabled style="opacity:0.4; cursor:default;"' : ""} title="Next checkpoint">Next Checkpoint ▶</button>
                        </div>
                    </div>
                    <div class="agyis-context-stats">
                        <span class="agyis-context-active-summary">Active Context: <b class="agyis-context-active-count">${n.toLocaleString()}</b> / ${p.toLocaleString()} max (${clampedFillPct}%${rawFillPct > 100.05 ? " over" : ""})</span>${estBadge}${cacheHitBadge}${burnBadge}${ttl3pBadge}${forkBadge}
                    </div>
                </div>
                <div class="agyis-context-track" style="display: flex; flex-direction: column; gap: 3px; background: transparent; border: none;">
                    ${rowsHtml}
                </div>
                <div id="agyis-hover-tooltip" class="agyis-context-tooltip" style="display: none;"></div>
                <div class="agyis-context-legend">
                    <div class="agyis-context-legend-items">
                        <span class="agyis-legend-item"><span class="agyis-legend-dot" style="background: #A78BFA;"></span> System Prompt</span>
                        <span class="agyis-legend-item"><span class="agyis-legend-dot" style="background: #2DD4BF;"></span> Tool Defs</span>
                        <span class="agyis-legend-item"><span class="agyis-legend-dot" style="background: #2AD089;"></span> Checkpoint</span>
                        <span class="agyis-legend-item"><span class="agyis-legend-dot" style="background: #60A5FA;"></span> User</span>
                        <span class="agyis-legend-item"><span class="agyis-legend-dot" style="background: #F5B74F;"></span> Model</span>
                        <span class="agyis-legend-item"><span class="agyis-legend-dot" style="background: #2DD4BF;"></span> Tool</span>
                        <span class="agyis-legend-item"><span class="agyis-legend-dot" style="background: #C084FC;"></span> System</span>
                        <span class="agyis-legend-item"><span class="agyis-legend-dot agyis-legend-dot-unused"></span> Unused</span>
                    </div>
                </div>
            </div>
        `;
    }

    /**
     * Binds mouse and click events for the context bar, including bidirectional hover syncing.
     */
    function bindContextBarEvents(hudEl, state, cur, checkpoints, renderCallback, selectStepCallback) {
        stopTtlTimer();
        if (!hudEl) return;

        // Live 1s zero-token 3P 300s-TTL countdown ticker (PSL-INV-007 singleton cleanup)
        const ttlPill = hudEl.querySelector("#agyis-3p-cache-ttl-pill");
        if (ttlPill && typeof setInterval === "function") {
            const pModel = ttlPill.getAttribute("data-model") || "";
            const pLastS = Number(ttlPill.getAttribute("data-last-step-s") || ttlPill.getAttribute("data-last-step-ms") || "0");
            const pTokens = Number(ttlPill.getAttribute("data-context-tokens") || "0");
            const initTtl = compute3pCacheTtl(pModel, pLastS, Date.now() / 1000, pTokens);
            if (initTtl && !initTtl.isCold) {
                global.__agyis_3p_ttl_timer = setInterval(() => {
                    const livePill = hudEl && hudEl.querySelector ? hudEl.querySelector("#agyis-3p-cache-ttl-pill") : null;
                    const isHidden = Boolean(hudEl && hudEl.style && hudEl.style.display === "none");
                    const isDisconnected = !livePill || (
                        typeof livePill.isConnected === "boolean"
                            ? !livePill.isConnected
                            : (typeof document !== "undefined" && document.body && typeof document.body.contains === "function" && !document.body.contains(livePill))
                    );
                    if (isHidden || isDisconnected) {
                        stopTtlTimer();
                        return;
                    }
                    const nextTtl = compute3pCacheTtl(pModel, pLastS, Date.now() / 1000, pTokens);
                    if (!nextTtl) {
                        stopTtlTimer();
                        return;
                    }
                    livePill.textContent = nextTtl.label;
                    const cls = nextTtl.isCold ? "agyis-hud-pill-red" : (nextTtl.state === "warning" ? "agyis-hud-pill-amber" : "agyis-hud-pill-green");
                    livePill.className = `agyis-hud-pill ${cls}`;
                    if (typeof livePill.setAttribute === "function") livePill.setAttribute("data-ttl-state", nextTtl.state);
                    if (nextTtl.isCold) stopTtlTimer();
                }, 1000);
            }
        }

        // Checkpoint navigation
        hudEl.querySelector("#agyis-checkpoint-prev")?.addEventListener("click", () => {
            if (state.activeCheckpointIndex > 0) {
                state.activeCheckpointIndex -= 1;
                if (checkpoints[state.activeCheckpointIndex] && selectStepCallback) {
                    selectStepCallback(checkpoints[state.activeCheckpointIndex].start_index, { preserveCheckpoint: true });
                } else if (renderCallback) {
                    renderCallback();
                }
            }
        });

        hudEl.querySelector("#agyis-checkpoint-next")?.addEventListener("click", () => {
            if (state.activeCheckpointIndex < checkpoints.length - 1) {
                state.activeCheckpointIndex += 1;
                if (checkpoints[state.activeCheckpointIndex] && selectStepCallback) {
                    selectStepCallback(checkpoints[state.activeCheckpointIndex].start_index, { preserveCheckpoint: true });
                } else if (renderCallback) {
                    renderCallback();
                }
            }
        });

        // Hover tooltip & segment clicks
        const tooltipEl = hudEl.querySelector("#agyis-hover-tooltip");
        hudEl.querySelectorAll(".agyis-context-segment").forEach(el => {
            el.addEventListener("mouseenter", () => {
                const sName = el.getAttribute("data-seg-name");
                const sTok = parseInt(el.getAttribute("data-seg-tokens") || "0", 10);
                const sPct = el.getAttribute("data-seg-pct");
                const sTip = el.getAttribute("data-tooltip") || "";
                const itemKey = el.getAttribute("data-item-key");

                if (itemKey) {
                    state.hoveredItemKey = itemKey;
                    // Highlight matching elements across inspector or timeline
                    hudEl.querySelectorAll(`[data-item-key="${cssEscape(itemKey)}"]`).forEach(matchedEl => {
                        matchedEl.classList.add("context-cell-hovered");
                    });
                }

                if (tooltipEl) {
                    tooltipEl.style.display = "block";
                    tooltipEl.textContent = "";
                    const doc = tooltipEl.ownerDocument || (typeof document !== "undefined" ? document : null);
                    if (doc && typeof doc.createElement === "function" && typeof tooltipEl.appendChild === "function") {
                        const titleEl = doc.createElement("strong");
                        titleEl.className = "agyis-tooltip-title";
                        titleEl.textContent = String(sName || "");
                        tooltipEl.appendChild(titleEl);
                        tooltipEl.appendChild(doc.createElement("br"));
                        const metaText = `Tokens: ${sTok.toLocaleString()} (${String(sPct || "0.0")}%)`;
                        if (typeof doc.createTextNode === "function") {
                            tooltipEl.appendChild(doc.createTextNode(metaText));
                        } else {
                            const metaEl = doc.createElement("span");
                            metaEl.textContent = metaText;
                            tooltipEl.appendChild(metaEl);
                        }
                        if (sTip) {
                            tooltipEl.appendChild(doc.createElement("br"));
                            const tipEl = doc.createElement("span");
                            tipEl.className = "agyis-tooltip-detail";
                            tipEl.textContent = String(sTip);
                            tooltipEl.appendChild(tipEl);
                        }
                    } else {
                        tooltipEl.textContent = `${String(sName || "")}\nTokens: ${sTok.toLocaleString()} (${String(sPct || "0.0")}%)${sTip ? `\n${String(sTip)}` : ""}`;
                    }
                }
            });

            el.addEventListener("mouseleave", () => {
                const itemKey = el.getAttribute("data-item-key");
                if (itemKey) {
                    state.hoveredItemKey = null;
                    hudEl.querySelectorAll(`[data-item-key="${cssEscape(itemKey)}"]`).forEach(matchedEl => {
                        matchedEl.classList.remove("context-cell-hovered");
                    });
                }
                if (tooltipEl) {
                    tooltipEl.style.display = "none";
                    tooltipEl.textContent = "";
                }
            });

            el.addEventListener("click", () => {
                const stepIdxAttr = el.getAttribute("data-step-index");
                if (stepIdxAttr !== null && stepIdxAttr !== undefined && stepIdxAttr !== "") {
                    const sIdx = parseInt(stepIdxAttr, 10);
                    if (!isNaN(sIdx) && selectStepCallback) {
                        selectStepCallback(sIdx, { preserveCheckpoint: true });
                    }
                }
            });
        });
    }

    // Export cleanroom sizing helpers strictly under the __agyis_context_bar namespace
    // to prevent colliding with Closure-minified globals (e.g. Antigravity 2.35.2's
    // WebSocket ConnectRPC transport functions xtc/ytc/ztc/Atc).
    global.__agyis_context_bar = {
        xtc, ytc, ztc, Atc,
        compute3pCacheTtl, estimateForkColdPrefill, stopTtlTimer,
    };
    global.extractGranularSegments = extractGranularSegments;
    global.renderContextBar = renderContextBar;
    global.bindContextBarEvents = bindContextBarEvents;

})(typeof window !== "undefined" ? window : globalThis);
