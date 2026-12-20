---
name: remote-ops
description: Multiplexed SSH execution, login-shell promotion, zero-disk stdin script streaming, and <2KB remote triage for VPS and fleet hosts.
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

# Agyis Skill: Remote Operations, SSH Multiplexing & Cloud/Mesh Troubleshooting (ADR-027)

Deterministic SOP for remote commands, zero-disk script streaming, and compact (`<2KB`) cloud/fleet triage without SSH handshake latency or non-login `$PATH` failures. See [5-Phase SOP & Extended Commands](references/sop-and-commands.md).

## Table of Contents
1. [Core Guarantees and 5-Phase SOP](#1-core-guarantees-and-5-phase-sop)
2. [Command Reference and Guardrails](#2-command-reference-and-guardrails)
3. [Tiered Native UX and Surface Adaptation](#3-tiered-native-ux-and-surface-adaptation)

## 1. Core Guarantees and 5-Phase SOP

- **SSH Multiplexing & Login-Shell Promotion**: Reuses OpenSSH master sockets (`ControlMaster=auto`, `ControlPersist=10m`, `~/.cache/agyis/ssh/cm_%C` `0700`, `<108B` path) and wraps `pm2`/`node`/`pnpm`/`cargo`/`nvm`/`uv` commands in `bash -l -c '...'` automatically.
- **Remote Exit-1 Sanitization & Zero-Disk Streaming**: Sanitizes remote `grep`/`diff`/`pgrep` probes with in-quote `|| [ $? -eq 1 ]`, streams local scripts directly into `python3 -s -` / `node -` / `bash -l -s`, and caps triage reports `<2KB`.
- **5-Phase Triage Ladder**: (1) Pre-flight `agyis remote exec <target> "uname -a && uptime"`, (2) Toolchain audit, (3) `agyis remote triage <target>` (`--profile ports|services|resources|logs`), (4) `agyis remote script <target> <file>`, (5) Local git reconciliation + `agyis remote socket cleanup`.

## 2. Command Reference and Guardrails

| Command | Purpose |
| :--- | :--- |
| `agyis remote exec <target> "<cmd>"` | Multiplexed SSH command with automatic login-shell promotion |
| `agyis remote script <target> <file> [--stage]` | Stream local script via stdin (or `--stage` `/tmp/.agyis_remote_*` with `trap` cleanup) |
| `agyis remote triage <target> [--profile <p>]` | Compact `<2KB` triage (`ports`, `services`, `resources`, `logs --lines 50`) |
| `agyis remote socket {status,cleanup}` | List or remove cached user-space ControlMaster sockets |

- **Guardrails**: Never run unbounded `tail -f` or unconstrained `journalctl`; keep sockets under `~/.cache/agyis/ssh/` (`0700`); use `agyis crosstalk handoff --dry-run` before sharing host findings across threads so paths/tokens redact cleanly.

## 3. Tiered Native UX and Surface Adaptation

Render remote triage reports and socket inventories cleanly across surfaces (`harness.ux`):

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | Compact host-tokenized `<agent-embed src="file:///.../status_board.html"></agent-embed>` (`<= 450px` height) | Clickable `[triage.md](file:///.../triage.md)` + `[Thread (<id>)](conversation://<id>)` pills | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Plain-Unicode host & socket table (`Target \| Status \| Latency`) | Plain `agy --conversation <id>` commands (suppressing HTML/`conversation://` noise) | `agyis status --widget --surface cli` |
