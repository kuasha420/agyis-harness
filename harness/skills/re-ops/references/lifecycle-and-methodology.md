<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# RE-Ops Extended Lifecycle Cookbook, Diagrams & Traps (`PSL-RE-001`)

Detailed reference companion for `re-ops` covering quarantine topology, 3-tier query routing diagrams, extended `agyis re` recipes, common binary/wire analysis traps, and obligation ledger evidence contracts.

## 1. Quarantine Air-Gap Membrane

```
+--------------------------------------------------------------------------------+
|                       DIRTY ROOM (Quarantined / .gitignore)                    |
|  [Target Binaries]     [Captured Network Traces]     [Pre-Analyzed Projects]   |
|  REA / Ghidra / objdump       tshark / libpcap        .dirtyroom/symbols/*.db  |
+--------------------------------------------------------------------------------+
                                     | Cleanroom Extraction Boundary
                                     v (Specs, JSON Schemas, Obligation Ledgers)
+--------------------------------------------------------------------------------+
|                       CLEAN ROOM (Version-Controlled Repo)                     |
|  Vector 1: Static Schema Conformance  | Vector 2: Offline Golden Replay        |
|  Vector 3: Branch-Gate State Audits   | Vector 4: Automated E2E + Ledger Gates |
+--------------------------------------------------------------------------------+
```

- **Crosstalk Cleanroom Preflight (`PSL-RE-001`)**: Outbound `/crosstalk` handoffs and steers (`agyis crosstalk handoff` / `send`) block `.dirtyroom/` path leaks, `.dirtyroom/` fenced blocks, `.env`, and `*.pem`/`*.key` paths before transmission.
- **3-Tier Extensibility (Layer 1 vs. Layer 3)**: `re-ops` is the target-agnostic Layer 1 product skill; target-specific protocol constants and workspace CLI extensions belong in project-scoped Layer 3 skills under `<workspace>/.agents/skills/` (ADR-014).

## 2. Three-Tier Acceleration Routing

```
CLI Path: agyis re decompile <procedure>
  -> Tier 1: Disk Cache (.dirtyroom/cache/decompile/*.c) -- Hit (<5ms)
  -> Miss / --no-cache -> Tier 3: Direct-Mount CLI (-noanalysis -readOnly) (<10s cold)

Interactive MCP Path: REA MCP tools (procedure_pseudo_code / assembly)
  -> Tier 2: Persistent REA MCP Bridge (`agyis re daemon start`) (<0.8s)
```

> **Fail-Fast SLA**: Any decompiler query exceeding `10.0s` indicates cache bypass, an unpatched REA launcher cloning `.rep/`, or missing pre-analysis. Abort and inspect `agyis re patch-rea --check`, `agyis re status`, and `agyis re daemon status`.

## 3. Extended `agyis re` Recipes

### Provisioning, Patching & Pre-Analysis
```bash
agyis re init . --project TargetAnalysis
source .dirtyroom/dirtyroom.env
agyis re patch-rea --check && agyis re patch-rea --apply    # revert: --revert
agyis re pre-analyze /path/to/target.bin --project TargetAnalysis [--overwrite]
```

### Seeding, Daemon Warm-Up & Cache Priming
```bash
agyis re seed --pcap .dirtyroom/pcaps/session.pcap --binary target.bin --limit 5000
agyis re daemon start && agyis re daemon status --json
agyis re prime --top 25 --binary target.bin --dry-run
agyis re prime --top 25 --binary target.bin
agyis re prime --file priority_symbols.txt --timeout 45.0
```

### Querying, Scanning & Maintenance
```bash
agyis re status --json
agyis re find "AuthSession" --type all --limit 25           # func | str | rtti
agyis re decompile AuthSession_VerifyToken --binary target.bin [--no-cache --timeout 60.0]
agyis re decompile 0x140001a50 --binary target.bin          # interior VA auto-resolved
agyis re disasm 0x140001a20 --binary target.bin --bytes 128 --limit 50
agyis re scan --disp 0x48 --binary target.bin               # or --vtable / --bytes "48 8B ?? 00"
agyis re xrefs 0x140001a20 --binary target.bin --type all   # all | code | data (PE32/PE32+)
agyis re addr 0x140001a50 --binary target.bin --json        # VA <-> RVA <-> File Offset
agyis re pcap .dirtyroom/pcaps/session.pcap --limit 50 --filter "tcp.port == 8443"
agyis re cache status && agyis re cache clear --type decompile --dry-run
agyis re clean --locks --logs --vacuum [--dry-run]
agyis re daemon stop
```

## 4. Vector 1–2 Extraction Snippets & Common Traps

```bash
# Vector 1: Query declarative schema without flooding context
grep -n -C 4 '"id": <FIELD_ID>' tests/fixtures/protocol_schema.json || [ $? -eq 1 ]

# Vector 2: Carve bounded offline replay fixture from quarantined capture
tshark -r .dirtyroom/pcaps/session.pcap -Y "tcp.port == <PORT>" -T fields -e tcp.payload \
  | tr -d '\n' | xxd -r -p > tests/fixtures/golden_stream.bin
```

1. **Scalar Width / Signedness / Endianness**: Encoding 8-byte fields into 4-byte slots corrupts downstream framing; catch early with Vector 1 schema tests.
2. **Ciphertext Replay in Plaintext**: Verify encryption state before carving Vector 2 golden streams.
3. **Blocking Serial Socket I/O**: Decouple async read/write loops so settle delays never starve heartbeat frames.
4. **Ghidra Leading-Dot & Orphan Locks**: Always resolve a non-dot Ghidra project path (`REA_GHIDRA_PROJECT_DIR`) and clear crashed analyzer locks with `agyis re clean --locks`.
5. **Unbounded Disassembly Context Flood**: Default REA MCP tools to `detail: "summary"`, bound `--limit`, and paginate with `inspect_analysis_view`.

## 5. Obligation Ledger & Residual Unknowns (`PSL-RE-001 §3`)

- Scaffold `.agents/ledger/obligation_ledger.json` via `agyis verify --scaffold`.
- Bind every reviewed obligation to immutable evidence record IDs (`review_evidence_ids`), `manifest.bindings`, provider metadata (`ghidra`, `tshark`, `objdump`), and SHA-256 digests (`evidence_bundle.records`).
- Track unresolved questions via `record_unknown` / `list_unknowns` and close exclusively via `verify_unknown_resolution` backed by cited evidence.
- Verify with `agyis verify --spec`, `agyis verify`, `rea verify-reconstruction`, and `rea evaluate-coverage`.
