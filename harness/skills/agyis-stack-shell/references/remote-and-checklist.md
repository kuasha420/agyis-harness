<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Shell Scripting Remote Execution & Verification Checklist

Extended SSH multiplexing, stdin streaming patterns, and pre-flight checklist supporting `agyis-stack-shell`.

## 1. Remote SSH & Stdin Streaming Patterns (ADR-027)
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

## 2. Operational Verification Checklist
1. [ ] Script begins with `#!/usr/bin/env bash` and `set -euo pipefail`.
2. [ ] Standalone pattern probes (`grep`, `diff`, `pgrep`) append `|| [ $? -eq 1 ]` (never naked `|| true`).
3. [ ] Non-standard binaries verified via `command -v <bin>` before use.
4. [ ] High-volume outputs bounded with `head -n`, `tail -n`, or `--limit`.
5. [ ] Multi-line scripts placed in `scratch/*.sh` using single-quoted `<<'EOF'` heredocs.
6. [ ] Remote commands use OpenSSH multiplexing, `bash -l -c` for toolchains, in-quote `\$?`, and `trap` cleanup if staged.
