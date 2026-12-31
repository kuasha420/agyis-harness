+++
slug = "project-immortal-cleanroom-re"
title = "Project Immortal: Cleanroom Reverse Engineering at Scale"
date = "2026-12-15"
author = "Arafat Zahan (@kuasha420)"
badge = "Reverse Engineering"
tags = ["Reverse Engineering", "Architecture"]
read_time = "6 min read"
featured = false
era_lock = "none"
immortal_relic = true
historical_freeze = true
lead = "Try pointing an AI agent at a 66.9 MB binary without leaking a single byte or waiting 15 seconds per lookup. Here is how hard `.dirtyroom/` quarantine, sub-5 ms SQLite indexing, and 31 typed obligations shipped a cleanroom 5-crate Rust engine."
description = "How Agyis quarantined a 66.9 MB 64-bit Unreal Engine 3 binary and reconstructed an acyclic 5-crate Rust engine across 355 sessions, 31 typed obligations, and 249 Rust tests."
og_title = "Project Immortal: Cleanroom Reverse Engineering at Scale | Agyis Field Notes"
og_description = "355 Agyis sessions, 2.74B tokens at 91.50% cache hit, sub-5 ms Ghidra queries, 31 REA 6.9.0 obligations, 14,122/14,131 decoded oracle packets, and 249 Rust tests."
twitter_title = "Project Immortal: Cleanroom Reverse Engineering at Scale | Agyis Field Notes"
twitter_description = "Quarantined 66.9 MB binary, 31 typed obligations, 22 SHA-256 evidence records, and 249 Rust tests across an acyclic 5-crate DAG."
card_excerpt = "Hard physical quarantine for a 66.9 MB binary: sub-5 ms SQLite lookups, 31 typed obligations, and 14,122/14,131 decoded oracle packets across 355 sessions."
card_cta = "Read case study"

[cover]
dark = "assets/studio/regent-forge-dark.webp"
light = "assets/studio/regent-forge-light.webp"
alt_dark = "Crimson-lit engineering forge studio scene representing cleanroom reverse engineering"
alt_light = "Daylight engineering forge studio scene representing cleanroom reverse engineering"
xray_native = false

[immortal_link]
href = "https://github.com/project-immortal"
label = "project-immortal"

[[stats]]
figure = "355"
label = "Agyis sessions"
sub = "91,481 steps · 3.22% error rate"

[[stats]]
figure = "2.74B"
label = "Metered tokens"
sub = "91.50% cache hit across 171 runs"

[[stats]]
figure = "<5 ms"
label = "Tier 1 SQLite query"
sub = "1,986 rea MCP · 0 leaks"

[[stats]]
figure = "249"
label = "Rust tests on HEAD"
sub = "181 commits · clippy -D warnings"

[[crosslinks]]
href = "../regent-990m-field-study/"
title = "990.4M Tokens in 24 Hours →"
desc = "Read the post-Regent 76-hour endurance audit, 36-commit blitz, and v2.1.3 bugfixes."

[[crosslinks]]
href = "../../hud-re/#cleanroom-re"
title = "Cleanroom RE & 26 Commands →"
desc = "Inspect the quarantine boundary, 3-tier SLA, and interactive agyis re palette."

[[crosslinks]]
href = "../../hud-re/#obligation-ledger"
title = "18-Key Obligation Ledger →"
desc = "Explore every strictObject schema constraint governing cleanroom certification."

[[crosslinks]]
href = "../"
title = "All Field Notes →"
desc = "Browse the full engineering series covering self-rehab and production rescue."
+++

## Why ad-hoc reverse engineering breaks in AI sessions {#why-cleanroom-fails}

AI coding agents routinely struggle on large native targets for two reasons: intellectual property leakage and tool latency. When raw dumps, proprietary binary artifacts, or decompiler fragments sit in the same directory tree as target source code, an unguarded model will paste symbols, hardcode magic offsets without proof, or stage sensitive files straight into git.

[Project Immortal](https://github.com/project-immortal) tested Agyis Harness against a real-world scale problem: reconstructing a cleanroom server and world-extraction toolchain for a quarantined 66.9 MB 64-bit Unreal Engine 3 binary. Rather than letting agents poke freely at a live workspace, Agyis enforced a hard physical airgap under `PSL-RE-001`.

Inside `.dirtyroom/`, headless Ghidra pre-analysis indexed ~357k functions, 817k strings, and 848 RTTI classes into a local SQLite store. Across 355 recorded Agyis sessions (91,481 steps, 55,513 tool calls, 596 subagent invocations, and 93 swarm dispatches), cleanroom specs moved into `docs/specs/` and Rust source only after passing typed evidence verification. Even at that scale, tool errors stayed at 3.22%, with 171 metered sessions consuming 2.74B tokens at a 91.50% prompt-cache hit rate.

> Cleanroom speed does not come from cutting verification corners. It comes from indexing once into SQLite and keeping dirty artifacts physically outside git.

## Breaking the Ghidra clone stall with a 3-tier SLA {#three-tier-cache}

Before Agyis patched the bridge, opening a large Ghidra project for every query meant cloning a `.rep/` store exceeding 1.5 GB and absorbing 8 to 15 second JVM stalls on routine lookups. Over hundreds of symbol queries and xrefs, agents burned context waiting on cold starts and retrying timeouts.

Running `agyis re patch-rea --apply` switches Ghidra onto a direct-mount read-only path (`-noanalysis -readOnly`) paired with a persistent bridge daemon and local SQLite index. That turns 1,986 `rea` MCP calls into a predictable three-tier latency ladder:

- **Tier 1 (&lt;5 ms):** Instant local SQLite and disk cache lookups for pre-analyzed functions, strings, RTTI vtables, and cached decompilations via `agyis re find` and `agyis re cache`.
- **Tier 2 (&lt;0.8 s):** Warm queries dispatched through the persistent `rea` supervisor daemon (`agyis re daemon start`), eliminating repeated JVM boot costs.
- **Tier 3 (&lt;6 s):** Cold direct-mount reads that inspect the pre-analyzed repository in read-only mode without creating multi-gigabyte working clones.

Subcommands like `agyis re scan` kept binary pattern, displacement, and RTTI sweeps tightly bounded so agents received crisp structured matches rather than multi-megabyte hex dumps.

## Thirty-one obligations, twenty-two immutable digests {#obligation-proofs}

In cleanroom engineering, guessing how a protocol or physics routine works is indistinguishable from hallucinating. Every behavioral claim in Project Immortal was governed by the typed obligation ledger validated under the 18 REA 6.9.0 `strictObject` schema keys.

Instead of prose tickets, the ledger tracks 31 typed obligations (20 satisfied, 2 partial, 2 in progress, 0 open, 6 planned, and 1 archived). Each active requirement binds to explicit fixture cases and an independent verifier command backed by 22 immutable SHA-256 evidence records spanning six empirical modalities: binary artifacts (`EV-BIN`), network specs (`EV-NET`), runtime logs (`EV-LOG`), Unreal package assets (`EV-UPK`), packet captures (`EV-PCAP`), and live oracle traces (`EV-ORACLE`).

An obligation cannot be marked satisfied while residual unknowns remain non-empty or while any verifier fixture fails. That constraint forced every protocol decoder and simulation rule to pass empirical oracle checks before merging into the Rust workspace.

## What the acyclic 5-crate Rust DAG ships {#cleanroom-outputs}

Across 181 commits and 1,094 `cargo test` runs, the team built a strictly acyclic five-crate Rust architecture: `immortal-core`, `immortal-entities`, `immortal-extract`, `immortal-net`, and `immortal-server`. No crate imports upstream pipelines or dirtyroom state, and every build clears `clippy -D warnings`.

:::figure src="../../assets/ui/hud-real-bars.webp" alt="Real Trajectory HUD context allocation bars showing proportional token usage" width="1344" height="756" loading="lazy"
:::

The cleanroom binaries and test suites verify concrete end-to-end parity without touching proprietary code:

- **World geometry extraction:** Reconstructed 413 world-space Separating Axis Theorem (SAT) convex collision hulls across 6 UPK packages.
- **Wire protocol fidelity:** Decoded 14,122 of 14,131 captured oracle packets (99.94%) with zero leftover bytes across 106 actor channels.
- **Live server simulation:** Replicated player input processing, 12 device channels, combat and damage resolution, shields, mounts, and ultimate ability flows in pure Rust.
- **Verified test discipline:** 249 Rust tests pass on `HEAD` alongside automated architectural fitness gates.

## Without Agyis vs With Agyis {#without-vs-with}

:::compare style="quarantine" aria-label="Without Agyis versus With Agyis comparison"
### Without Agyis
- Unisolated dumps risk leaking offsets or assets near git
- >1.5 GB `.rep/` clones and 8-15 s stalls per cold Ghidra query
- Prose hypotheses with no cryptographic anchor to oracle packets
- Repeated trial-and-error edits burn context on compiler loops
---
### With Agyis
- Physical `.dirtyroom/` quarantine enforced by `PSL-RE-001`
- <5 ms SQLite, <0.8 s daemon, and <6 s read-only direct mount
- 31 typed obligations tied to 22 immutable SHA-256 evidence records
- 249 Rust tests, 14,122/14,131 oracle packets, 3.22% tool error rate
:::
