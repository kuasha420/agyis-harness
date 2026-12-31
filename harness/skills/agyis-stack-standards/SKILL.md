---
name: agyis-stack-standards
description: Opt-in domain engineering standards reference pack covering Backend, Python, Shell, Systems/Wayland, and TypeScript invariants.
license: Apache-2.0
compatibility: Antigravity >=2.34, agyis-harness >=2.2
metadata:
  author: "Purrfect Software Limited"
  version: "2.2.0"
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Agyis Stack Standards: Opt-In Domain Reference Pack

Consolidated stack engineering standards pack (`v2.2 D3`). Read ONLY the domain reference file matching the active language or architectural layer to keep Turn-0 context lean without losing domain invariants.

## Table of Contents
1. [Domain Reference Catalog](#1-domain-reference-catalog)
2. [Cross-Stack Quick Invariants](#2-cross-stack-quick-invariants)

## 1. Domain Reference Catalog

| Stack / Layer | Reference File | Core Invariants Covered |
| :--- | :--- | :--- |
| **Backend & Data Layer** | [references/backend.md](references/backend.md) | Mandatory `tenant_id` scoping, auth at the gate, expand-contract zero-downtime migrations, `CREATE INDEX CONCURRENTLY`, Controller-Service-Repository separation, null normalization |
| **Python (`>=3.12`)** | [references/python.md](references/python.md) | Hermetic CPython `>=3.12` (`3.14` recommended via `uv`), zero bare `except:`, `tempfile.TemporaryDirectory()` isolation, `<1.0s` component test benchmark, standalone scripts over nested `python3 -c` |
| **POSIX / Bash Shell** | [references/shell.md](references/shell.md) | `#!/usr/bin/env bash` + `set -euo pipefail`, ADR-013 `grep`/`diff`/`pgrep` `\|\| [ $? -eq 1 ]` (never naked `\|\| true`), `command -v` pre-flight, bounded output, ADR-027 OpenSSH ControlMaster multiplexing & stdin streaming |
| **Linux Systems & Wayland** | [references/systems.md](references/systems.md) | Non-destructive Wayland/KDE automation (no `kill -9` on compositors), zero-`sudo` XDG user-space isolation, case-preserving INI (`optionxform = str`), atomic `os.replace`, bounded SSH/curl timeouts |
| **TypeScript & Node ESM** | [references/typescript.md](references/typescript.md) | Absolute ban on `any`, `unknown` + Zod boundary validation (`z.infer` DTO SSOT), `strict`/`noImplicitAny`/`noUncheckedIndexedAccess`, cross-domain sovereignty, ESM `"type": "module"` vs explicit `.cjs` |

## 2. Cross-Stack Quick Invariants

- **Failure Transparency**: Never swallow errors with bare `except:`, naked `|| true`, or unsafe `as any` casts; fail loudly with actionable context and non-zero exit codes.
- **Boundary Isolation**: Enforce explicit tenancy/schema validation at every external boundary and isolate test/runtime state in user-space or ephemeral temporary directories.
- **Bounded Execution**: Bound terminal outputs, batch sizes, and network/SSH timeouts (`ConnectTimeout`, `--max-time`); keep scripts hermetic in `scratch/` rather than brittle inline shell strings.
- **Companion Testing Pack**: Load `agyis-test-contracts` for language-specific runner contracts (`cargo`, `go`, `node`, `python`) or `agyis-test-harmonize` for diff-aware test suite harmonization.
