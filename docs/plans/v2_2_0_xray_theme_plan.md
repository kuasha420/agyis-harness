<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Agyis Harness v2.2 "X-Ray" — Release-Era Theme Architecture & Polish Plan

**Codename**: **X-Ray** — *Surgical Efficiency and Observability at Scale*  
**Theme Preset**: **Phosphor X-Ray** (`phosphor-xray-dark.json` / `phosphor-xray-light.json`)  
**Governing Decision**: [`ADR-036`](../adr/README.md) (`Release-Era Theme Lifecycle & Permanent Route Locks`)  
**Status**: Shipped in `v2.2.0-rc5` (`2026-12-28`, active default era theme across runtime, plugins, and website)

---

## 1. Release-Era Theme Lifecycle Policy (`ADR-036`)

1. **Baseline Reset Rule (`Orbital Aegis`)**:
   - **Orbital Aegis** (Royal Cobalt `#1B4DFF` / `#6390FF`, Prism Cyan `#26D0CE` on `#070C17` / `#F2F5FB`) is the permanent baseline identity of Agyis Harness.
   - Any release focused on general hardening, maintenance, or platform parity without introducing new frontiers resets the default website theme, active `logo.svg`/OG card, and Watchtower/HUD default palette back to **Orbital Aegis**.
2. **Frontier Era Themes (`Crimson Regent` v2.1, `Phosphor X-Ray` v2.2, and future eras)**:
   - Frontier releases introduce a dedicated paired Dark/Light palette as the active default across the website, runtime HUD/Watchtower/Fleet Board, active `logo.svg`/favicons/OG card, and Desktop plugin themes.
   - All prior era themes remain installed in `themes/` (Antigravity supports up to `32` themes per plugin) and selectable on unlocked runtime/website surfaces.
3. **Permanent Era Route & Surface Locks**:
   - Dedicated era showpieces and their Field Notes never drift when future releases change the default theme:
     - **Crimson Regent** (`v2.1`): permanently locked on `/regent/`, `/blog/regent-v2-1-field-note/`, `/blog/regent-990m-field-study/`, and the **RE Overlay** (`.re-accent-scope`).
     - **Phosphor X-Ray** (`v2.2`): permanently locked on `/xray/` and `/blog/xray-v2-2-field-note/`.
   - Locked routes also bind their own archived era shield mark (`website/brand/svg/agyis-mark-{regent,xray,aegis}.svg`) and `<meta name="theme-color">`.

---

## 2. Phosphor X-Ray Palette Specification (WCAG AA >= 4.5:1)

| Role | Radiograph Obsidian (Dark) | Clinical Lightbox (Light) | Notes |
| :--- | :---: | :---: | :--- |
| **Canvas** | `#050B0C` | `#F3FAF9` | Primary page & app background |
| **Sidebar** | `#081113` | `#E6F3F1` | Navigation & pane chrome |
| **Card** | `#0D191C` | `#FAFEFE` | Elevated panels & prompt surfaces |
| **Primary Ink** | `#EAF6F6` | `#0A1F22` | Body typography (`>15:1` contrast) |
| **Muted / Comment** | `#7FAEB3` | `#4A6B70` | Secondary copy & syntax comments (`>= 5.5:1`) |
| **Primary Control** | `#0E7C74` (`#F0FDFA` fg) | `#0F766E` (`#F2FBFA` fg) | Primary buttons (`>= 4.85:1` text, `>= 3.92:1` vs bg) |
| **Accent / Link** | `#2DD4BF` | `#0D6B64` | Phosphor Teal links & active states |
| **Optical Trace / Code** | `#67E8F9` | `#0E7490` | Surgical Cyan traces & inline code |
| **Runway Warning** | `#F5B74F` | `#965805` | Signal Amber runway & caution tokens |
| **Pass / Error** | `#2AD089` / `#FF6B6B` | `#0E754A` / `#B91C1C` | Semantic status invariants |

---

## 3. Deliverables Before First `v2.2.0-rc0` Cut

1. **Plugin Theme Suite (`themes/`: 6 JSONs, `assets/`: 8 SVG wallpapers, `harness/utils/assets/`: 3 CLI templates)**:
   - `orbital-aegis-{dark,light}.json` (`Orbital Aegis`) + `orbital-aegis-home-{dark,light}.svg`
   - `crimson-regent-{dark,light}.json` (`Crimson Regent`, preserved) + `crimson-regent-home-{dark,light}.svg`
   - `phosphor-xray-{dark,light}.json` (`Phosphor X-Ray`) + `phosphor-xray-home-{dark,light}.svg` + subtle `<6%` opacity stretch-safe `phosphor-xray-chat-col-{dark,light}.svg`
   - Full `pyproject.toml` wheel `force-include` + installer + WCAG AA contrast & `agy plugin validate --strict` verification (`themes: 6`).
2. **Runtime Default Cutover**:
   - Watchtower v2, Trajectory HUD, MCP App HUD, and Fleet Board default to **Phosphor X-Ray** (`Radiograph Obsidian` / `Clinical Lightbox`) while keeping `Orbital Aegis` & `Crimson Regent` switchable and `.re-accent-scope` permanently Crimson Regent.
3. **Full X-Ray Art Suite & Era-Adaptive Brand Marks**:
   - Bespoke dark/light radiographic optical tomography (`art-xray-showcase`) and 4-Ring Fleet beamline (`art-xray-fleet`) plates, translucent X-Ray 3D shield emblem (`brand-emblem-xray-3d`), and `/xray/` 2.5D multi-plane parallax overlays (`art-xray-{mid,near}.svg`).
   - Archived marks `agyis-mark-{aegis,regent,xray}.svg` with active `logo.svg`, favicons, wordmarks, and `og-image.{png,webp}` shifted to Phosphor X-Ray.
4. **Website Multi-Era Launch Surface**:
   - Default site theme switched to `xray`, permanent CSS/JS locks on `/regent/` + Regent Field Notes and `/xray/` + new `website/blog/xray-v2-2-field-note/`, interactive Era Switcher on `/brand/` + unlocked footer, Multi-Era Archive on `/brand/`, and universal `X-Ray` top-nav/footer parity.
5. **Pre-RC Release Hygiene**:
   - `CHANGELOG.md` `[Unreleased]` populated, `ADR-036` codified in `docs/adr/README.md`, `roadmap.md` & `docs/taxonomy/project-ledger.md` reconciled (`<50` lines), visual QA verified across desktop + mobile, and all gates + `agyis audit certify` passing.
