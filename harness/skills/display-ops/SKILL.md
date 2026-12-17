---
name: display-ops
description: Wayland kscreen-doctor display management, graceful XDG portal recovery (no SIGKILL), Electron Ozone/PipeWire flags, and Sunshine KMS.
license: Apache-2.0
compatibility: Antigravity >=2.34, agyis-harness >=2.0
metadata:
  author: "Purrfect Software Limited"
  version: "2.0.0"
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# PSL Display Operations: Wayland, kscreen-doctor, Portals & Capture Runbook

Tool-native runbook for Wayland outputs (`kscreen-doctor`), graceful XDG desktop portal restarts, Electron Ozone/PipeWire flags, and Sunshine KMS capture. For native GUI QA via `cua-driver` MCP, load `computer-use-ops`. See [Portals & Sunshine Hardening](references/portals-and-sunshine.md).

## Table of Contents
1. [Wayland Probing and XDG Portal Recovery](#1-wayland-probing-and-xdg-portal-recovery)
2. [Electron Ozone Flags and Sunshine KMS Capture](#2-electron-ozone-flags-and-sunshine-kms-capture)
3. [Tiered Native UX and Surface Adaptation](#3-tiered-native-ux-and-surface-adaptation)

## 1. Wayland Probing and XDG Portal Recovery

- **Session & Output Probe**: Check `$XDG_SESSION_TYPE` (`wayland`) and `$XDG_CURRENT_DESKTOP`; inspect/reconfigure displays with `kscreen-doctor -o` and `kscreen-doctor output.1.mode.2560x1440@144 output.1.scale.1.0`.
- **Never Send `SIGKILL` (`kill -9`) to Portals**: Killing `xdg-desktop-portal` with `-9` leaves orphaned PipeWire nodes and broken D-Bus sessions. Restart gracefully via user systemd (or `SIGTERM` fallback in [references/portals-and-sunshine.md](references/portals-and-sunshine.md)):
  ```bash
  systemctl --user status xdg-desktop-portal xdg-desktop-portal-kde --no-pager
  systemctl --user restart xdg-desktop-portal-kde xdg-desktop-portal   # or xdg-desktop-portal-wlr on wlroots
  ```

## 2. Electron Ozone Flags and Sunshine KMS Capture

- **Electron / Chromium Wayland & PipeWire**: Avoid XWayland blurry scaling and black screen shares:
  ```bash
  <application-binary> --ozone-platform-hint=auto --enable-features=WaylandWindowDecorations,WebRTCPipeWireCapturer
  ```
  Confirm active portal video nodes via `wpctl status | grep -i portal || [ $? -eq 1 ]` and `pw-top -b -n 1`.
- **Sunshine KMS Capture (`cap_sys_admin`)**: Prefer systemd `AmbientCapabilities=CAP_SYS_ADMIN` (see [references/portals-and-sunshine.md](references/portals-and-sunshine.md)) over disk `sudo setcap cap_sys_admin+ep $(command -v sunshine)` (if using `setcap`, lock ownership `root:root` / `0755`). Verify user belongs to `video` and `render` groups and inspect `/dev/dri/` + `journalctl --user -u sunshine -n 50 --no-pager`.

## 3. Tiered Native UX and Surface Adaptation

Report Wayland output states, portal health, and Sunshine diagnostics via `harness.ux`:

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | Compact host-tokenized `<agent-embed src="file:///.../status_board.html"></agent-embed>` (`<= 450px` height) | Clickable `[config](file:///.../sunshine.conf)` + `[Thread (<id>)](conversation://<id>)` pills | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Plain-Unicode display output table (`Output \| Mode \| Scale`) | Plain paths & `agy --conversation <id>` hints (no HTML/`conversation://` noise) | `agyis status --widget --surface cli` |
