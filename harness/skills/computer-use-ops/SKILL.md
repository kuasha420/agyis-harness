---
name: computer-use-ops
description: >-
  Standardized desktop computer-use QA and GUI automation runbook for cua-driver
  (>= 0.35.2) via Antigravity MCP. Covers platform setup (Linux X11/XWayland + AT-SPI 2,
  macOS TCC, Windows), MCP registration, focused 11+2 desktop QA toolset, background
  non-focus-stealing rules, fresh-snapshot discipline, and Agyis hook guardrails.
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# PSL Computer-Use Operations: Cua Driver Desktop QA Runbook

This skill establishes empirical, guardrail-compliant runbooks for native desktop GUI inspection and QA automation using `cua-driver` (`>= 0.35.2`) over Antigravity MCP. For Wayland display/output probing, KDE `kscreen-doctor`, and XDG portal recovery, see [display-ops](file:///../display-ops/SKILL.md).

## Table of Contents
1. [Toolchain Verification and Platform Setup](#1-toolchain-verification-and-platform-setup)
2. [Antigravity MCP Registration and Permissions](#2-antigravity-mcp-registration-and-permissions)
3. [Focused Desktop QA Toolset](#3-focused-desktop-qa-toolset)
4. [Execution Discipline and Non-Focus-Stealing Rules](#4-execution-discipline-and-non-focus-stealing-rules)
5. [Agyis Hook Guardrails and Role Boundaries](#5-agyis-hook-guardrails-and-role-boundaries)
6. [Tiered Native UX and Surface Adaptation](#6-tiered-native-ux-and-surface-adaptation)

---

## 1. Toolchain Verification and Platform Setup

Run the opt-in CUA diagnostic before starting desktop QA:

```bash
agyis doctor --cua
```

### Platform Prerequisites (`cua-driver >= 0.35.2`)
- **Linux (X11 / XWayland / Wayland)**: Ensure `DISPLAY` or `WAYLAND_DISPLAY` is active, AT-SPI2 (`at-spi`) is running, and `xdg-desktop-portal` is healthy.
  - On Linux Wayland sessions, `agyis doctor --cua --heal` automatically sets `CUA_DRIVER_RS_ENABLE_WAYLAND=1` (`"env": {"CUA_DRIVER_RS_ENABLE_WAYLAND": "1"}`) in `mcp_config.json`, and on `cua-driver >= 0.70` adds `--grant existing-profile` to `args` while preserving custom MCP flags (`--text-only`, `--cursor-theme`, `--socket`).
  - Opt out of Wayland mode via `"CUA_DRIVER_RS_ENABLE_WAYLAND": "0"`, or opt out of the browser grant via `"AGYIS_CUA_EXISTING_PROFILE_GRANT": "0"` in `mcp_config.json` `env` (both preserved by `--heal`).
  - **Security Boundary**: `--grant existing-profile` permits loopback CDP access to live browser cookies/sessions on a trusted workstation; restart the MCP client/server after healing.
  - Note: KWin and compositors without `foreign-toplevel` refuse unsafe global foreground pointer dispatch on native Wayland; prefer AT-SPI semantic actions (`invoke_menu`, `set_value`, element-token `click`) or XWayland for foreground input.
  - On KDE/KWin Wayland, run `cua-driver kwin-capture on` (installs `~/.local/share/applications/ai.cua.driver.desktop`) for exact KWin window discovery and Chrome `window_id` binding.
- **macOS (14+)**: Grant Accessibility and Screen Recording TCC permissions (`cua-driver permissions grant` if prompts were dismissed).
- **Windows**: Ensure background driver autostart is active (`cua-driver autostart kick`).

### Arch Linux / Shell-Wrapper `isolated_new` Recovery
On Arch Linux and wrapper-based distros, `/usr/bin/google-chrome-stable` -> `/opt/google/chrome/google-chrome` is a shell wrapper reading `~/.config/chrome-flags.conf` before `exec`-ing `/opt/google/chrome/chrome`, which can trigger `browser_endpoint_owner_mismatch` in `browser_prepare(allow_launch=true, profile={"mode":"isolated_new"})`:
1. Inspect wrapper vs. ELF binary (`agyis doctor --cua` flags shell wrappers under `[INFO] CUA Browser Wrapper`).
2. Pass the live ELF `pid` to `browser_prepare` (or launch `/opt/google/chrome/chrome` directly).
3. Or use `strategy={"kind":"existing_profile"}` with `--grant existing-profile`.

If `cua-driver` is installed but not yet wired into Antigravity MCP, run zero-sudo auto-healing:

```bash
agyis doctor --cua --heal
```

---

## 2. Antigravity MCP Registration and Permissions

Register `cua-driver` using a stable binary path (preferring `~/.local/bin/cua-driver` or `$(command -v cua-driver)` rather than versioned release directories):

```bash
# Register via Antigravity CLI
agy mcp add cua-driver "$(command -v cua-driver)" mcp

# Or via cua-driver's built-in client configurator
cua-driver mcp-config --client antigravity
```

For headless or CLI tool approval in `~/.gemini/antigravity-cli/settings.json`, ensure `mcp(cua-driver/*)` is permitted in the user's tool policy.

---

## 3. Focused Desktop QA Toolset

Prefer the focused **11+2 desktop QA toolset** instead of spraying raw coordinate clicks:

| Category | Tools | Purpose |
| :--- | :--- | :--- |
| **Discovery & State** | `list_apps`, `list_windows`, `get_window_state` | Enumerate windows and inspect structured UI state (pass `include_screenshot: false` when only accessibility/bounds are needed). |
| **Targeted Actuation** | `click`, `type_text`, `set_value`, `press_key`, `hotkey`, `scroll`, `invoke_menu` | Act on verified element tokens, menus, or coordinates. |
| **Verification** | `verify_state` | Assert expected post-action window/element state. |
| **Batching (2)** | `run_steps`, `run_script` | Execute deterministic multi-step sequences with built-in waits. |

---

## 4. Execution Discipline and Non-Focus-Stealing Rules

1. **Fresh-Snapshot Discipline**: Always re-query `get_window_state` or `verify_state` after any mutating action before issuing subsequent clicks or keystrokes; never act on stale element coordinates.
2. **Non-Focus-Stealing Preference**: Prefer `include_screenshot: false` on `get_window_state` and structured `set_value` / `invoke_menu` actions over global focus-stealing shortcuts when verifying background windows.
3. **Human Supervision & Safety**: Never automate credential entry, payment forms, or destructive OS dialogs; pause and request operator confirmation if an unexpected modal appears.
4. **Never Kill Host GUI**: Never restart or kill the running Antigravity Desktop GUI process during CUA QA.

---

## 5. Agyis Hook Guardrails and Role Boundaries

Agyis PreToolUse hooks (`mcp_normalizer.py` and `anti_loop_hook.py`) enforce strict desktop safety:

- **21 Read-Only Tools Always Allowed**: `list_apps`, `list_windows`, `get_window_state`, `verify_state`, `clipboard_read`, `get_screen_size`, `get_desktop_state`, `get_cursor_position`, `get_agent_cursor_state`, `check_permissions`, `health_report`, `get_config`, `get_accessibility_tree`, `zoom`, `get_browser_state`, `get_recording_state`, `get_session`, `list_sessions`, `get_guide`, `check_for_update`, `parse_visual_regions`.
- **Pause Gate (`pause_gate.json`)**: Mutating `cua-driver` actions are blocked while the workspace is pausing or paused.
- **Plan Mode (`/plan`) & Read-Only Roles**: Mutating `cua-driver` actions (and unknown tools, fail-closed) are blocked in `/plan` mode and for `reviewer`, `planner`, `coordinator`, and `investigator` roles; `builder`, `auditor`, and unpinned interactive sessions are permitted when unpaused.
- **Anti-Loop Observation Budget**: Read-only observation calls (`get_window_state`, `get_desktop_state`, `verify_state`, etc.) allow up to 12 interleaved calls in a 15-call window while still breaking 4+ consecutive identical stuck calls.

---

## 6. Tiered Native UX and Surface Adaptation

| Surface | Primary Status / QA Display | Deep Links & Controls | Command |
| :--- | :--- | :--- | :--- |
| **Antigravity Desktop** | `<agent-embed>` status card & window tree | `conversation://<id>` and `file://` evidence links | `agyis status --widget` |
| **CLI / Headless** | Plain-Unicode `[PASS]`/`[WARN]`/`[INFO]` table | Plain file paths & `agy --conversation <id>` hints | `agyis status --widget --surface cli` |
