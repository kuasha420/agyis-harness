// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Arafat Zahan (@kuasha420)
// Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
// Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

/**
 * hud_theme.js — Phosphor X-Ray default with Crimson Regent & Orbital Aegis palettes.
 * Single Source of Truth (SSOT) for HUD theming across Electron overlay & playback shell.
 */

(function(global) {
    "use strict";

    const PALETTES = {
        xray: {
            bg: "#050B0C",
            surface: "#0D191C",
            inset: "#081113",
            elevated: "#122327",
            border: "#1D3A40",
            borderStrong: "#2A565E",
            ink: "#EAF6F6",
            muted: "#8BB1B6",
            subtle: "#6B9196",
            cobalt: "#0E7C74",
            optical: "#2DD4BF",
            cyan: "#67E8F9",
            accentSoft: "#2DD4BF",
            pass: "#2AD089",
            warn: "#F5B74F",
            fail: "#FF6B6B",
            fontSans: '"Instrument Sans", system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
            fontMono: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace',
        },
        crimson: {
            bg: "#0B0709",
            surface: "#170E13",
            inset: "#120A0E",
            elevated: "#21131A",
            border: "#331B26",
            borderStrong: "#4A2334",
            ink: "#F6EEF0",
            muted: "#B59AA4",
            subtle: "#8C707B",
            cobalt: "#DC143C",
            optical: "#FB7185",
            cyan: "#FDA4AF",
            accentSoft: "#FB7185",
            pass: "#2AD089",
            warn: "#F5B74F",
            fail: "#FF6B6B",
            fontSans: '"Instrument Sans", system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
            fontMono: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace',
        },
        aegis: {
            bg: "#070c17",
            surface: "#0f172a",
            inset: "#0b1120",
            elevated: "#162238",
            border: "#223452",
            borderStrong: "#314970",
            ink: "#eef4ff",
            muted: "#9bb0cc",
            subtle: "#6e84a3",
            cobalt: "#2557ff",
            optical: "#6390ff",
            cyan: "#93b4ff",
            accentSoft: "#6390ff",
            pass: "#2AD089",
            warn: "#F5B74F",
            fail: "#FF6B6B",
            fontSans: '"Instrument Sans", system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
            fontMono: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace',
        },
    };

    const LIGHT_PALETTES = {
        xray: {
            bg: "#F3FAF9",
            surface: "#FFFFFF",
            inset: "#E6F3F1",
            elevated: "#E6F3F1",
            border: "#C4DFDC",
            borderStrong: "#98C4BF",
            ink: "#0A1F22",
            muted: "#43666B",
            subtle: "#43666B",
            cobalt: "#0F766E",
            optical: "#0D6B64",
            cyan: "#0E7490",
            accentSoft: "#0F766E",
            pass: "#0F6A44",
            warn: "#7C4A03",
            fail: "#B4182B",
            fontSans: '"Instrument Sans", system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
            fontMono: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace',
        },
        crimson: {
            bg: "#FAF6F7",
            surface: "#FFFFFF",
            inset: "#F5ECEE",
            elevated: "#F5ECEE",
            border: "#E5D2D8",
            borderStrong: "#CFAEB8",
            ink: "#1E1217",
            muted: "#684C56",
            subtle: "#684C56",
            cobalt: "#C21235",
            optical: "#BE123C",
            cyan: "#9F1239",
            accentSoft: "#BE123C",
            pass: "#0F6A44",
            warn: "#7C4A03",
            fail: "#B4182B",
            fontSans: '"Instrument Sans", system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
            fontMono: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace',
        },
        aegis: {
            bg: "#F4F7FC",
            surface: "#FFFFFF",
            inset: "#EAF0FA",
            elevated: "#EAF0FA",
            border: "#CDD9EE",
            borderStrong: "#9FB7DE",
            ink: "#0F172A",
            muted: "#4B5D7A",
            subtle: "#4B5D7A",
            cobalt: "#1D4ED8",
            optical: "#2563EB",
            cyan: "#1E40AF",
            accentSoft: "#2563EB",
            pass: "#0F6A44",
            warn: "#7C4A03",
            fail: "#B4182B",
            fontSans: '"Instrument Sans", system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
            fontMono: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace',
        },
    };

    const ACTIVE_PALETTE = "xray";
    const TOKENS = Object.assign({}, PALETTES[ACTIVE_PALETTE]);

    const RE_ACCENT = Object.freeze({
        primary: "#DC143C",
        soft: "#FB7185",
        highlight: "#FDA4AF",
    });

    const STEP_TYPE_PALETTE = Object.freeze({
        user: { color: "#60A5FA", bg: "rgba(96, 165, 250, 0.16)", label: "User" },
        planner: { color: "#F5B74F", bg: "rgba(245, 183, 79, 0.16)", label: "Model" },
        tool: { color: "#2DD4BF", bg: "rgba(45, 212, 191, 0.16)", label: "Tool" },
        checkpoint: { color: "#2AD089", bg: "rgba(42, 208, 137, 0.16)", label: "Checkpoint" },
        system: { color: "#A78BFA", bg: "rgba(167, 139, 250, 0.16)", label: "System" },
        thinking: { color: "#818CF8", bg: "rgba(129, 140, 248, 0.16)", label: "Thinking" },
        error: { color: "#FF6B6B", bg: "rgba(255, 107, 107, 0.16)", label: "Error" },
        generic: { color: "#94A3B8", bg: "rgba(148, 163, 184, 0.14)", label: "Step" },
    });

    const PROMPT_PALETTE = {
        identity: "#60A5FA",
        sandbox: "#2DD4BF",
        artifacts: "#A78BFA",
        conversation_transcript: "#2AD089",
        guidelines: "#34D399",
        communication_style: "#FB7185",
        slash_commands: "#F5B74F",
        messaging: "#F59A42",
        mcp_servers: "#14B8A6",
        subagents: "#818CF8",
        user_rules: "#F43F5E",
        skills: "#10B981",
        featured_plugins: "#C084FC",
        user_information: "#93C5FD",
        subagent_reminder: "#2DD4BF",
    };

    function renderShieldMarkSvg(size = 16, idPrefix = "agyis-hud") {
        const edgeId = `${idPrefix}-edge`;
        const bodyId = `${idPrefix}-body`;
        return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="${size}" height="${size}" aria-hidden="true" style="display:inline-block;vertical-align:middle;flex-shrink:0;">`
            + `<defs>`
            + `<linearGradient id="${edgeId}" x1="16" y1="12" x2="112" y2="116" gradientUnits="userSpaceOnUse"><stop offset="0%" stop-color="#DC143C"/><stop offset="52%" stop-color="#FB7185"/><stop offset="100%" stop-color="#FDA4AF"/></linearGradient>`
            + `<linearGradient id="${bodyId}" x1="64" y1="12" x2="64" y2="116" gradientUnits="userSpaceOnUse"><stop offset="0%" stop-color="#21131A"/><stop offset="100%" stop-color="#0B0709"/></linearGradient>`
            + `</defs>`
            + `<path d="M40 12 L88 12 L112 32 L112 74 L64 116 L16 74 L16 32 Z" fill="url(#${bodyId})" stroke="url(#${edgeId})" stroke-width="4" stroke-linejoin="miter"/>`
            + `<path d="M43 19 L85 19 L105 35.5 L105 70.5 L64 106.5 L23 70.5 L23 35.5 Z" fill="none" stroke="#4A2334" stroke-width="1.5"/>`
            + `<polygon points="31,83 52,31 61,31 42,83" fill="#F6EEF0"/>`
            + `<polygon points="97,83 76,31 67,31 86,83" fill="#F6EEF0"/>`
            + `<polygon points="64,47 64,63 53,63" fill="#FECDD3"/><polygon points="64,47 75,63 64,63" fill="#FB7185"/>`
            + `<polygon points="53,63 64,63 64,79" fill="#DC143C"/><polygon points="64,63 75,63 64,79" fill="#FDA4AF"/>`
            + `<path d="M54 91 L64 99.5 L74 91" fill="none" stroke="url(#${edgeId})" stroke-width="3.2" stroke-linecap="square" stroke-linejoin="miter"/>`
            + `</svg>`;
    }

    const SHIELD_MARK_SVG = renderShieldMarkSvg(16, "agyis-hud");

    const ICON_PATHS = {
        refresh: '<path d="M13.5 7A5.5 5.5 0 1 1 12 3.4"/><path d="M13.5 2.5v3h-3"/>',
        split: '<rect x="2" y="3" width="12" height="10" rx="1.5"/><path d="M8 3v10"/>',
        stack: '<rect x="2" y="3" width="12" height="10" rx="1.5"/><path d="M2 8h12"/>',
        maximize: '<path d="M3 6V3h3M10 3h3v3M13 10v3h-3M6 13H3v-3"/>',
        restore: '<path d="M6 3v3H3M10 3v3h3M13 10h-3v3M3 10h3v3"/>',
        close: '<path d="M4 4l8 8M12 4l-8 8"/>',
        copy: '<rect x="5" y="5" width="8" height="9" rx="1.2"/><path d="M3 11V3.5A1.5 1.5 0 0 1 4.5 2H11"/>',
        check: '<path d="M3.5 8.5l3 3 6-6.5"/>',
        info: '<circle cx="8" cy="8" r="6"/><path d="M8 7.5v4M8 5h.01"/>',
        warn: '<path d="M8 2.5l6 11H2l6-11z"/><path d="M8 6.5v3.5M8 11.8h.01"/>',
        tip: '<path d="M6 12h4M6.5 14h3M5.5 9.5A3.5 3.5 0 1 1 10.5 9.5c-.5.6-.8 1.2-.8 2H6.3c0-.8-.3-1.4-.8-2z"/>',
        alert: '<circle cx="8" cy="8" r="6"/><path d="M8 4.8v4M8 11.2h.01"/>',
        caution: '<path d="M5.2 2h5.6L14 5.2v5.6L10.8 14H5.2L2 10.8V5.2L5.2 2z"/><path d="M8 5v3.5M8 11h.01"/>',
        user: '<circle cx="8" cy="5.2" r="2.5"/><path d="M3.2 13.5a4.8 4.8 0 0 1 9.6 0"/>',
        brain: '<path d="M6 3a2.5 2.5 0 0 0-2.5 2.5c0 .5.1.9.3 1.3A2.3 2.3 0 0 0 3 8.5a2.3 2.3 0 0 0 1.2 2A2.5 2.5 0 0 0 8 13V3.5A2 2 0 0 0 6 3zm4 0a2.5 2.5 0 0 1 2.5 2.5c0 .5-.1.9-.3 1.3a2.3 2.3 0 0 1 .8 1.7 2.3 2.3 0 0 1-1.2 2A2.5 2.5 0 0 1 8 13V3.5A2 2 0 0 1 10 3z"/>',
        settings: '<circle cx="8" cy="8" r="2.3"/><path d="M8 2v1.6M8 12.4V14M2 8h1.6M12.4 8H14M3.8 3.8l1.1 1.1M11.1 11.1l1.1 1.1M12.2 3.8l-1.1 1.1M4.9 11.1l-1.1 1.1"/>',
        file: '<path d="M4 2h5.5L13 5.5V14H4V2z"/><path d="M9 2v4h4"/>',
        diff: '<path d="M4 2h5.5L13 5.5V14H4V2z"/><path d="M6.5 8h3M8 6.5v3M6.5 11.5h3"/>',
        bot: '<rect x="3" y="4.5" width="10" height="8" rx="1.8"/><path d="M8 2v2.5M6 8.2h.01M10 8.2h.01M6 10.5h4"/>',
        shield: '<path d="M8 2l5 2v4c0 3.3-2.2 5.4-5 6.5C5.2 13.4 3 11.3 3 8V4l5-2z"/>',
        chart: '<path d="M2.5 13.5h11M4.5 11V8M8 11V4.5M11.5 11V6.5"/>',
        pin: '<path d="M5.5 3h5l-.8 4.2 1.8 1.8v1H4.5v-1l1.8-1.8L5.5 3zM8 10v4"/>',
    };

    function svgIcon(name, size = 13) {
        const body = ICON_PATHS[name] || ICON_PATHS.info;
        return `<svg viewBox="0 0 16 16" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" style="display:inline-block;vertical-align:middle;flex-shrink:0;">${body}</svg>`;
    }

    function bgLum(raw) {
        if (typeof raw !== "string") return null;
        const s = raw.trim().toLowerCase();
        if (!s || s === "transparent" || s === "none") return null;
        if (s.startsWith("#")) {
            const h = s.length === 4 ? (s[1] + s[1] + s[2] + s[2] + s[3] + s[3]) : s.slice(1);
            if (h.length !== 6) return null;
            const r = parseInt(h.slice(0, 2), 16) / 255;
            const g = parseInt(h.slice(2, 4), 16) / 255;
            const b = parseInt(h.slice(4, 6), 16) / 255;
            return Number.isFinite(r + g + b) ? (0.2126 * r + 0.7152 * g + 0.0722 * b) : null;
        }
        const m = s.match(/[\d.]+/g);
        if (!m || m.length < 3) return null;
        if (m.length >= 4 && Number(m[3]) === 0) return null;
        const sc = s.startsWith("color(") ? 1 : 255;
        const lum = 0.2126 * (Number(m[0]) / sc) + 0.7152 * (Number(m[1]) / sc) + 0.0722 * (Number(m[2]) / sc);
        return Number.isFinite(lum) ? lum : null;
    }

    function detectHostTheme(doc, win) {
        const d = doc || (typeof document !== "undefined" ? document : null);
        const w = win || (typeof window !== "undefined" ? window : global);
        const root = d && d.documentElement ? d.documentElement : null;
        const body = d && d.body ? d.body : null;
        const readThemeAttr = (el) => {
            if (!el) return "";
            const val = (el.dataset && el.dataset.theme) || (typeof el.getAttribute === "function" ? el.getAttribute("data-theme") : "") || "";
            const norm = String(val).trim().toLowerCase();
            return (norm === "light" || norm === "dark") ? norm : "";
        };
        const explicit = readThemeAttr(root) || readThemeAttr(body);
        if (explicit) return explicit;
        const hasClass = (el, names) => {
            if (!el) return false;
            if (el.classList && typeof el.classList.contains === "function") {
                return names.some((n) => el.classList.contains(n));
            }
            const cls = ` ${String(el.className || "").toLowerCase()} `;
            return names.some((n) => cls.includes(` ${n} `));
        };
        if (hasClass(root, ["light", "theme-light", "vscode-light"]) || hasClass(body, ["light", "theme-light", "vscode-light"])) {
            return "light";
        }
        if (hasClass(root, ["dark", "theme-dark", "vscode-dark", "vscode-high-contrast"]) || hasClass(body, ["dark", "theme-dark", "vscode-dark", "vscode-high-contrast"])) {
            return "dark";
        }
        if (w && typeof w.getComputedStyle === "function") {
            try {
                const cands = [];
                if (root) {
                    const rcs = w.getComputedStyle(root);
                    if (rcs && typeof rcs.getPropertyValue === "function") {
                        cands.push(rcs.getPropertyValue("--background"), rcs.getPropertyValue("--color-background-primary"), rcs.getPropertyValue("--vscode-editor-background"));
                    }
                    if (rcs && rcs.backgroundColor) cands.push(rcs.backgroundColor);
                }
                if (body) {
                    const bcs = w.getComputedStyle(body);
                    if (bcs && bcs.backgroundColor) cands.push(bcs.backgroundColor);
                }
                for (let i = 0; i < cands.length; i++) {
                    const lum = bgLum(cands[i]);
                    if (lum !== null) return lum >= 0.5 ? "light" : "dark";
                }
            } catch (_) {}
        }
        return "dark";
    }

    global.__agyis_theme = {
        ACTIVE_PALETTE,
        PALETTES,
        LIGHT_PALETTES,
        TOKENS,
        RE_ACCENT,
        STEP_TYPE_PALETTE,
        PROMPT_PALETTE,
        SHIELD_MARK_SVG,
        renderShieldMarkSvg,
        svgIcon,
        bgLum,
        detectHostTheme,
    };
})(typeof window !== "undefined" ? window : globalThis);
