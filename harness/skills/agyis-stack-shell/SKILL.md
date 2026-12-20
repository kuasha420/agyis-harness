---
name: agyis-stack-shell
description: Strict POSIX/bash scripting standards (set -euo pipefail, grep/diff exit-1 handling, bounded output, SSH multiplexing, stdin streaming).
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

# Agyis Stack Skill: Shell Scripting & Terminal Command Hygiene

Empirical bash/POSIX scripting invariants and safe terminal patterns for Agyis Harness. See [Remote Execution & Verification Checklist](references/remote-and-checklist.md) for SSH recipes and pre-flight audit checks.

## Table of Contents
1. [Core Script and Command Safety Invariants](#1-core-script-and-command-safety-invariants)
2. [Remote Execution and Verification Checklist](#2-remote-execution-and-verification-checklist)

## 1. Core Script and Command Safety Invariants

- **Mandatory Strict Header**: Begin every script with `#!/usr/bin/env bash` and `set -euo pipefail`.
- **ADR-013 Pattern Probing Exit-1 Exception**: Standalone `grep`, `diff`, and `pgrep` probes return exit code `1` on empty matches — handle explicitly with `|| [ $? -eq 1 ]` (NEVER naked `|| true`, which masks syntax error `2` and missing binary `127`):
  ```bash
  grep "PATTERN" file.txt || [ $? -eq 1 ]
  diff -u old.txt new.txt || [ $? -eq 1 ]
  ```
- **Binary Pre-Flight (`Exit 127`)**: Verify external tools before invocation:
  ```bash
  command -v rg >/dev/null 2>&1 || { echo "Error: rg not found" >&2; exit 127; }
  ```
- **Context Flood & Multi-Line Hygiene**: Always bound noisy commands (`head -n 50`, `tail -n 100`, `git log -n 10 --oneline`, `grep -c`). Place multi-line logic in `scratch/*.sh` via single-quoted `<<'EOF'` heredocs instead of brittle escaped `bash -c` strings.

## 2. Remote Execution and Verification Checklist

- **OpenSSH Multiplexing (`ADR-027`)**: Reuse user-space `0700` sockets (`ControlPath=~/.cache/agyis/ssh/cm_%C`, `<108B` limit), wrap non-login toolchains (`pm2`/`node`/`pnpm`/`cargo`/`uv`) in `bash -l -c '...'`, escape `\$?` inside remote grep/diff quotes, and stream scripts via stdin (`ssh host "python3 -s -" < script.py`) or enclose `--stage` dirs in an `EXIT` trap.
- **Pre-Flight Audit**: Confirm `set -euo pipefail`, `|| [ $? -eq 1 ]` probes, `command -v` guards, bounded outputs, `scratch/` scripts, and remote SSH safety via [references/remote-and-checklist.md](references/remote-and-checklist.md).
