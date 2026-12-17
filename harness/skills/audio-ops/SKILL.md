---
name: audio-ops
description: PipeWire/WirePlumber wpctl diagnostics, daemon recovery, Bluetooth audio codecs, EBU R128 loudnorm, and VLC/ffmpeg split-package fixes.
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

# PSL Audio Operations: PipeWire, WirePlumber & Audio Transformation Runbook

Tool-native runbook for PipeWire/WirePlumber audio graphs, user-space daemon recovery, Bluetooth codec negotiation, EBU R128 loudness normalization, and VLC/ffmpeg split-package repair. See [Extended Commands & Two-Pass Loudnorm](references/commands-and-loudnorm.md) for full blocks.

## Table of Contents
1. [PipeWire and WirePlumber Diagnostics and Recovery](#1-pipewire-and-wireplumber-diagnostics-and-recovery)
2. [Bluetooth Audio and Loudness Normalization](#2-bluetooth-audio-and-loudness-normalization)
3. [VLC and ffmpeg Split-Package Resolution](#3-vlc-and-ffmpeg-split-package-resolution)
4. [Tiered Native UX and Surface Adaptation](#4-tiered-native-ux-and-surface-adaptation)

## 1. PipeWire and WirePlumber Diagnostics and Recovery

- **Graph Inspection & Routing**: List endpoints with `wpctl status` (`*` marks active defaults), inspect properties via `wpctl inspect <ID>`, switch defaults via `wpctl set-default <SINK_ID|SOURCE_ID>`, and control gain/mute via `wpctl set-volume -l 1.0 <ID> 5%+` / `wpctl set-mute <ID> toggle`.
- **User-Space Daemon Invariant**: PipeWire and WirePlumber run exclusively under `systemctl --user` — NEVER invoke `sudo systemctl restart pipewire`. Recover with:
  ```bash
  systemctl --user status pipewire pipewire-pulse wireplumber --no-pager
  systemctl --user restart pipewire pipewire-pulse wireplumber
  ```
  If IPC sockets hang, stop all three, remove `/run/user/$(id -u)/pipewire-0*`, and start again (see [references/commands-and-loudnorm.md](references/commands-and-loudnorm.md)).

## 2. Bluetooth Audio and Loudness Normalization

- **Bluetooth Pairing & Codecs**: Verify `systemctl status bluetooth --no-pager` and `rfkill list bluetooth`; pair/trust/connect via `bluetoothctl` (`power on`, `agent on`, `scan on`, `pair`, `trust`, `connect <MAC>`) and confirm A2DP (LDAC/AptX-HD/AAC) vs HFP profile via `wpctl inspect <NODE_ID>`.
- **EBU R128 Normalization (`ffmpeg`)**:
  ```bash
  ffmpeg -y -i input.wav -af "loudnorm=I=-16:TP=-1.5:LRA=11" -c:a libmp3lame -b:a 320k output_normalized.mp3
  ```
  For broadcast two-pass linear normalization (`print_format=json` -> `linear=true`), see [references/commands-and-loudnorm.md](references/commands-and-loudnorm.md#3-two-pass-precision-ebu-r128-normalization-ffmpeg).

## 3. VLC and ffmpeg Split-Package Resolution

When Arch/rolling `ffmpeg` soname bumps break VLC decoding, verify `pacman -Qs vlc` / `pacman -Qs ffmpeg`, install `sudo pacman -S --needed vlc vlc-plugin-ffmpeg ffmpeg`, and rebuild cache via `sudo /usr/lib/vlc/vlc-cache-gen -f /usr/lib/vlc/plugins` (resetting `~/.config/vlc ~/.cache/vlc` if needed).

## 4. Tiered Native UX and Surface Adaptation

Report audio sink diagnostics and loudnorm results via surface-aware `harness.ux` primitives:

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | Compact host-tokenized `<agent-embed src="file:///.../status_board.html"></agent-embed>` (`<= 450px` height) | Clickable `[output](file:///.../normalized.mkv)` + `[Thread (<id>)](conversation://<id>)` pills | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Plain-Unicode sink & LUFS table (`Endpoint \| Codec \| Status`) | Plain paths & `agy --conversation <id>` hints (no HTML/`conversation://` noise) | `agyis status --widget --surface cli` |
