---
name: agyis-test-contracts
description: Opt-in language test runner contracts pack covering Cargo/Rust, Go, Node.js/TypeScript (Vitest/Jest), and Python (unittest/pytest) hermetic benchmarks.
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

# Agyis Test Contracts: Opt-In Language Runner Pack

Consolidated language test runner contracts pack (`v2.2 D3`). Read ONLY the runner reference matching the active language toolchain. For diff-aware harmonization (`test:diff`/`affected`/`pkg`/`full`), DOM mounting upgrades, anti-synthetic gates, and `.agyis/test_manifest.json`, load `agyis-test-harmonize`.

## Table of Contents
1. [Language Runner Reference Catalog](#1-language-runner-reference-catalog)
2. [Universal Hermetic Runner Invariants](#2-universal-hermetic-runner-invariants)

## 1. Language Runner Reference Catalog

| Language / Toolchain | Reference File | Primary Commands & Contracts |
| :--- | :--- | :--- |
| **Rust / Cargo** | [references/cargo.md](references/cargo.md) | `cargo test --quiet`, `cargo test --test <name> -- --nocapture`, `CARGO_TARGET_DIR`, `cargo clippy --all-targets -- -D warnings`, `tempfile` crate teardown |
| **Go** | [references/go.md](references/go.md) | `go test ./...`, `go test -race ./...`, `go test -v ./pkg/...`, `t.TempDir()`, `t.Cleanup()`, `t.Fatalf`/`t.Errorf`, channel signaling |
| **Node.js / TypeScript** | [references/node.md](references/node.md) | `pnpm`/`yarn`/`npm test`, Vitest (`vitest run --reporter=verbose`), Jest (`--runInBand --colors=false`), `set -euo pipefail`, mock teardown (`vi`/`jest`) |
| **Python (`>=3.12`)** | [references/python.md](references/python.md) | `agyis test`, `python3 -m unittest discover`, `pytest -q`, Sub-Second Benchmark Invariant (`<1.0s`/module), `tempfile.TemporaryDirectory()`, zero bare `except:` |

## 2. Universal Hermetic Runner Invariants

- **Sub-Second Component Benchmark (ADR-015)**: Keep unit and contract test modules under `<1.0s` using in-memory mocks, deterministic loops, and zero real `time.sleep()` or external network calls.
- **Clean-Room Isolation**: Isolate all filesystem state in ephemeral directories (`tempfile`, `t.TempDir()`, `TemporaryDirectory()`) with guaranteed teardown; never mutate repo working trees or shared user config.
- **Failure Transparency (PSL-INV-001 / PSL-INV-003)**: Exit non-zero immediately on failure; never mask runner exit codes in pipelines (`| cat` without `pipefail`) or swallow exceptions; test black-box outcomes without duplicating production logic.
- **Diff-Aware Index Integration**: Combine `agyis code impacted` and `agyis test --diff --use-index` for sub-second affected test runs during active edits, then run the full suite before handoff.
