---
name: re-ops
description: Cleanroom reverse engineering, .dirtyroom quarantine, pre-analyzed Ghidra direct-mount, and 4-vector verification (PSL-RE-001).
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

# Agyis Reverse Engineering Operations: Cleanroom & Dirty-Room Runbook (`PSL-RE-001`)

Target-agnostic **Layer 1** runbook implementing **`PSL-RE-001`** (quarantined `.dirtyroom/` workflows, pre-analyzed Ghidra direct-mount acceleration, `rea@6.9.0` obligation ledgers, and 4-vector verification). See [Extended Lifecycle Cookbook & Traps](references/lifecycle-and-methodology.md) for diagrams and extended recipes.

## Table of Contents
1. [Cleanroom Quarantine and Ghidra Direct-Mount](#1-cleanroom-quarantine-and-ghidra-direct-mount)
2. [Complete agyis re Lifecycle Palette](#2-complete-agyis-re-lifecycle-palette)
3. [Universal 4-Vector Cleanroom Verification](#3-universal-4-vector-cleanroom-verification)
4. [5-Step REA Surgical Escalation Ladder](#4-5-step-rea-surgical-escalation-ladder)
5. [Cleanroom Verification Gates and References](#5-cleanroom-verification-gates-and-references)
6. [Tiered Native UX and Surface Adaptation](#6-tiered-native-ux-and-surface-adaptation)

## 1. Cleanroom Quarantine and Ghidra Direct-Mount

- **Quarantine Membrane (`PSL-RE-001 §1`)**: Keep target binaries, raw disassembly/pseudo-code, `.gpr`/`.rep` projects, and captures inside `.gitignore`'d `.dirtyroom/`. Only authored specs (`docs/specs/**`), schemas, hermetic fixtures, and typed ledgers (`.agents/ledger/**`) may enter git. Track unresolved items explicitly (`PSL-INV-002`).
- **Pre-Analysis Invariant (`PSL-RE-001 §2`)**: For binaries `> 10 MB`, always mount a pre-analyzed Ghidra project with `-noanalysis -readOnly` (non-dot `REA_GHIDRA_PROJECT_DIR`); audit JDK 21+, Ghidra 11+, REA, SQLite, `objdump`, and `tshark` via `agyis doctor --rea` (auto-heal via `agyis doctor --rea --heal`).
- **3-Tier Query SLA**:
  - **Tier 1 (Disk Cache, `<5 ms`)**: `agyis re decompile` cache hit (`.dirtyroom/cache/decompile/`, primed via `agyis re prime`).
  - **Tier 2 (Interactive MCP Path, `<0.8 s`)**: Persistent `rea mcp` bridge managed by `agyis re daemon start` for REA MCP calls (`procedure_pseudo_code`, `procedure_assembly`).
  - **Tier 3 (Direct Mount, `<10 s` cold CLI)**: `agyis re decompile` miss / `--no-cache` using `agyis re patch-rea --apply` (`REA_GHIDRA_DIRECT_MOUNT=1`). Abort queries `>10s` and check `agyis re patch-rea --check` / `agyis re status`.

## 2. Complete agyis re Lifecycle Palette

| Subcommand | Purpose & Key Flags |
| :--- | :--- |
| `agyis re init` / `agyis re status` | Scaffold `.dirtyroom/`, SQLite DB, `.gitignore`, `dirtyroom.env` (`--project`); audit health (`--json`). |
| `agyis re patch-rea` | Verify/apply/revert zero-copy `-noanalysis -readOnly` launcher patch (`--check\|--apply\|--revert`). |
| `agyis re pre-analyze` / `agyis re seed` | One-time headless Ghidra pre-analysis (`--project`, `--overwrite`); ingest `.pcap` runs (`--pcap`, `--limit`). |
| `agyis re daemon` / `agyis re prime` | Manage persistent REA MCP bridge (`start\|status\|stop`); pre-warm top symbols (`--top`, `--file`, `--dry-run`). |
| `agyis re find` / `agyis re addr` | Sub-ms SQLite symbol/string/RTTI search (`--type all\|func\|str\|rtti`, `--limit`); VA <-> RVA <-> Offset lookup. |
| `agyis re decompile` / `agyis re disasm` | Accelerated decompilation (auto-resolves interior VAs, `--no-cache`); bounded `objdump` Intel disassembly (`--bytes`, `--limit`). |
| `agyis re scan` / `agyis re xrefs` | Bounded ModRM `--disp`, `--vtable`, `--bytes`/`--pattern` scan; dual-mode SQLite + direct PE32/PE32+ CALL/JMP/pointer xrefs (`--type all\|code\|data`). |
| `agyis re pcap` / `agyis re cache` / `agyis re clean` | Bounded `tshark` summary (`--filter`, `--limit`); cache `status\|clear`; purge stale Ghidra locks, logs & SQLite VACUUM (`--locks --logs --vacuum`). |

## 3. Universal 4-Vector Cleanroom Verification

- **Vector 1: Static Schema Conformance** — Assert field IDs, scalar widths, endianness, and struct layouts against declarative cleanroom JSON schemas in milliseconds before running live targets.
- **Vector 2: Offline Golden Replay Fixtures** — Carve bounded payloads from quarantined captures (`tshark` -> `xxd -r -p`) and prove bit-level framing/codec parity hermetically offline.
- **Vector 3: Branch-Gate State Machine Audits** — Decompose into ordered milestones; locate gating `cmp`/`test`/`je`/`jne` predicates with `agyis re find`, `decompile`, `disasm`, and `xrefs` whenever a state transition stalls.
- **Vector 4: Automated End-to-End Verification** — Run the repo's native automated test suite and bounded non-interactive integration harness asserting exit `0` after Vectors 1–3 pass.

## 4. 5-Step REA Surgical Escalation Ladder

1. **Inspect Watchdog/Execution Logs** — Isolate last completed state transition or drop reason.
2. **Target & Symbol Routing** — Query `agyis re find "<pattern>"` (`<2ms`) or REA `open_binary`.
3. **Branch-Gate & Xref Audit** — Run `agyis re decompile` / `disasm` / `xrefs` / `scan` (MCP `detail: "summary"`) to pinpoint exact guard predicates or struct offsets.
4. **Schema & Golden Fixture Remediation** — Reconcile Vector 1 schema & Vector 2 golden stream; update cleanroom spec, ledger, and codec.
5. **Automated Re-Verification** — Re-run native tests, E2E harness, and `agyis verify`.

### Cleanroom Terminology & Output Safety Hygiene
- Frame queries/specs in neutral software-engineering vocabulary (`Actor`, `Replication`, `Property`, `Gate`, `Patch`, `Device`, `Buffer`) rather than dual-use combat phrasing.
- Keep raw disassembly/decompilation inside specialist subagents (never paste raw hex/disassembly dumps into root coordinators); prefer structured `agyis re find/addr/xrefs/scan` summaries and flush verified notes incrementally to `scratch/`.

## 5. Cleanroom Verification Gates and References

```bash
agyis verify --scaffold   # Generate REA 6.9.0 typed obligation_ledger.json template
agyis verify --spec       # Verify docs/specs/** has zero vendor/executable code leaks
agyis verify              # Validate .agents/ledger/obligation_ledger.json against SHA-256 evidence
```
Bind obligations to `review_evidence_ids`, `manifest.bindings`, and SHA-256 records; track unknowns via `record_unknown` / `list_unknowns` / `verify_unknown_resolution` (`rea verify-reconstruction`, `rea evaluate-coverage`).
- **Companion Docs**: `docs/runbooks/dirtyroom-operations.md`, `docs/official-specs/rea-antigravity-architecture.md`, and dynamic `reverse-engineer-anything` skill (via `agyis doctor --rea --heal`).
- **Extended Reference**: [references/lifecycle-and-methodology.md](references/lifecycle-and-methodology.md).

## 6. Tiered Native UX and Surface Adaptation

Report cleanroom verification coverage via `harness.ux` (never link `.dirtyroom/` paths in outbound pills):

| Surface | Primary View | Deep-Link Pills / CLI Hints | Canonical Command |
| :--- | :--- | :--- | :--- |
| **Desktop App** | Compact `<agent-embed src="file:///.../status_board.html"></agent-embed>` (`<= 450px`) | `[spec](file:///.../docs/specs/...)` + `[Thread (<id>)](conversation://<id>)` | `agyis status --widget --artifact-dir <artifactDir> --write` |
| **CLI / Headless** | Plain-Unicode coverage table (`Obligation \| Status \| Evidence`) | Plain paths & `agy --conversation <id>` (no HTML/`conversation://` noise) | `agyis status --widget --surface cli` |
