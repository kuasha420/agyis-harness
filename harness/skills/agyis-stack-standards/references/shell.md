<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Stack Standards Reference: Shell Scripting, Terminal Hygiene & SSH Multiplexing

Domain standards supporting `agyis-stack-standards` ([SKILL.md](../SKILL.md)). Codifies strict POSIX/bash scripting invariants, ADR-013 pattern probing, and ADR-027 OpenSSH multiplexing patterns.

---

## 1. Core Script & Command Safety Invariants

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

---

## 2. Remote SSH Multiplexing & Stdin Streaming Patterns (ADR-027)

Reuse user-space `0700` sockets (`ControlPath=~/.cache/agyis/ssh/cm_%C`, `<108B` limit), wrap non-login toolchains (`pm2`/`node`/`pnpm`/`cargo`/`uv`) in `bash -l -c '...'`, escape `\$?` inside remote grep/diff quotes, and stream scripts via stdin or enclose `--stage` dirs in an `EXIT` trap:

```bash
# OpenSSH multiplexing flags (user-space 0700 sockets, %C stays <108 bytes)
ssh -o ControlMaster=auto -o ControlPath=~/.cache/agyis/ssh/cm_%C -o ControlPersist=10m \
    -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 host "bash -l -c 'pm2 status'"

# Remote ADR-013 pattern probing (escape \$? so it evaluates remotely!)
ssh host "grep ERROR /var/log/app.log || [ \$? -eq 1 ]"

# Zero-disk stdin streaming
ssh host "python3 -s -" < local_script.py
ssh host "bash -l -s -- arg1 arg2" < local_script.sh

# Staged execution with guaranteed EXIT trap cleanup
ssh host "mkdir -p /tmp/.agyis_remote_xyz && trap 'rm -rf /tmp/.agyis_remote_xyz' EXIT; ..."
```

---

## 3. Operational Verification Checklist

1. [ ] Script begins with `#!/usr/bin/env bash` and `set -euo pipefail`.
2. [ ] Standalone pattern probes (`grep`, `diff`, `pgrep`) append `|| [ $? -eq 1 ]` (never naked `|| true`).
3. [ ] Non-standard binaries verified via `command -v <bin>` before use.
4. [ ] High-volume outputs bounded with `head -n`, `tail -n`, or `--limit`.
5. [ ] Multi-line scripts placed in `scratch/*.sh` using single-quoted `<<'EOF'` heredocs.
6. [ ] Remote commands use OpenSSH multiplexing, `bash -l -c` for toolchains, in-quote `\$?`, and `trap` cleanup if staged.
