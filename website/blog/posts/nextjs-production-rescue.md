+++
slug = "nextjs-production-rescue"
title = "35-Hour Next.js + Prisma Production Rescue"
date = "2026-12-16"
author = "Arafat Zahan (@kuasha420)"
badge = "Rehabilitation"
tags = ["Rehabilitation"]
read_time = "5 min read"
featured = false
era_lock = "none"
immortal_relic = false
historical_freeze = true
lead = "Five months of fast vibecoding left a real e-commerce app with 97 commits, 20,529 lines of code, and zero tests. Here is how we turned it into a staging-verified release candidate in 35 hours without a rewrite."
description = "How Agyis rehabilitated a 5-month, 97-commit vibecoded Next.js and Prisma platform from 0 tests to 43.0% test-to-code ratio, 284 Vitest, 91 Playwright checks, and 0 critical CVEs in 35 hours."
og_description = "From 0 tests to 284 Vitest + 91 Playwright checks, 17 pre-commit bug catches, and 100/100 AFF across 34 atomic commits in 35 hours."
twitter_description = "35 hours to rehabilitate a 5-month vibecoded Next.js + Prisma app to 43.0% test coverage and staging-verified parity."
card_excerpt = "From zero tests and broken payment callbacks to 284 Vitest, 91 Playwright checks, and 17 pre-commit bug catches in 35 hours flat."
card_cta = "Read case study"

[cover]
dark = "assets/studio/rescue-after.webp"
alt_dark = "Clean, orderly production desk representing the rehabilitated Next.js and Prisma storefront"
xray_native = false

[[stats]]
figure = "43.0%"
label = "Test-to-code ratio"

[[stats]]
figure = "375"
label = "Vitest + E2E checks"

[[stats]]
figure = "17"
label = "Pre-commit catches"

[[stats]]
figure = "35h"
label = "34 atomic commits"

[[crosslinks]]
href = "../../telemetry/#rehab-proof"
title = "Inspect Telemetry Ledger"
desc = "Compare the 35h Production Rescue side-by-side with the v2 self-rehab in Proof."

[[crosslinks]]
href = "../../cognitive/#router"
title = "Explore 12 Canonical Routes"
desc = "See how Cockpit Director separates planning, building, review, and Gate 2 audits."

[[crosslinks]]
href = "../self-rehab-v1-to-v2/"
title = "Previous Case Study: v1 to v2 Self-Rehab"
desc = "Read how Agyis burned down 86 god-functions in its own codebase in 7.5 days."

[[crosslinks]]
href = "../"
title = "All Field Notes"
desc = "Return to the full library of v2.0.0 releases and engineering notes."
+++

## Five months of unguarded shipping {#vibecoded-baseline}

When we ran our first scan on this anonymized Next.js and Prisma e-commerce codebase, 136 days and 97 commits of fast AI-assisted iteration had shipped 20,529 lines across 93 source files with zero unit tests, zero end-to-end checks, zero ESLint gates, and zero Zod request validation.

Outdated packages carried high and critical vulnerabilities, 41 stale deployments sat idle, a pre-launch repository had been left public, and core flows suffered from broken domain compatibility logic and inventory corruption.

:::compare style="duo" aria-label="Without Agyis vs With Agyis comparison"
### Without Agyis (97 commits)
0 unit tests, 0 E2E checks, high/critical CVEs, unvalidated API routes, and 20,529 LOC of unguarded checkout and inventory mutations.
---
### With Agyis (+34 commits, 35h 05m)
284 Vitest tests in 2.77s, 91 Playwright checks, Zod validation on all 45 API routes, 0 high/critical prod CVEs, 0 secrets in 127 commits, and 100.0/100 AFF.
:::

## Seventeen catches that unit tests missed {#payment-catches}

Over 35 hours and 5 minutes, Agyis dispatched 158 subagents at a 1.87x verification-to-build ratio (71 verification gates against 38 builds). Independent reviewers rejected 17 diffs before commit, even after Vitest and TypeScript passed cleanly.

In payment hardening alone, reviewers blocked six critical and high flaws before any line touched main: a gateway signature verification bug, an unauthenticated callback order cancellation path, a concurrent paid-state replay race, missing currency and cross-order bindings, an unsigned callback handler, and duplicate checkout orders consuming cash-on-delivery verification codes outside a transaction.

Earlier auth waves also caught shadowed TOTP rate-limit buckets hidden behind a tautological test assertion plus an integer overflow on pagination queries, despite 185 out of 185 Vitest cases reporting green.

:::figure src="../../assets/studio/rescue-before.webp" alt="Chaotic desk representing unvalidated checkout and inventory mutations before rehabilitation" width="1344" height="756" loading="lazy"
:::

> Across 35 hours and 166 conversations totaling 13,541 agent steps, the human operator needed only 36 turns, averaging 376 to 393 steps per turn with 72% fewer interventions than the corpus baseline.

## Deterministic gates that physically say no {#anti-greenwash}

Behavioral hooks enforced discipline when tests looked deceptively green. Across 22 sessions, stop hooks blocked 41 completion attempts, including AST anti-synthetic rejections that flagged zero-state greenwashed tests and forced real behavioral assertions.

Staged mutation testing caught weak coverage too, halting one release phase at 13 of 20 mutants killed until the builder closed every gap to 20 of 20. By the end of the 34-commit campaign, test code stood at 16,886 lines alongside 39,228 lines of application and schema code, a 43.0% test-to-production ratio.

## Steering product, never babysitting crashes {#human-steering}

Of 36 total human turns across the 35-hour marathon, only a single turn corrected an agent mistake. The remaining 35 turns directed security privatization, brand design taste, real regional client feedback (a 64-district delivery selector and accounting views) while returning from a walk under `/goal`, and credential-safe manual browser login.

Tool error rate held at 2.64% across synced telemetry, cache hit rate reached 93.25% across 428.01M prompt and cache tokens, four `/crosstalk` handoffs leaked zero secrets, 53.49 ms checkpoints persisted across HTTP-404 crash recovery and a 3-hour-20-minute pause, and friction during the build surfaced two upstream `agyis-harness v2.0.0` fixes.

## Separate-eye visual and accessibility proof {#visual-staging}

Before declaring a staging-verified deployment candidate, an independent browser agent audited 41 live staging screenshots alongside 68 WCAG 2.1 AA axe accessibility checks across 17 routes and 13 visual baselines, catching mobile clipping, theme-transition desync, and crawl exposure before release.

Crucially, every design change followed the same discipline as backend security: separate reviewers inspected desktop and 390px mobile viewports in both light and dark polarity, verified keyboard focus order, and confirmed zero console errors before sign-off. Paired with Docker secret scanning across all 127 commits and zero-warning TypeScript and ESLint passes, the codebase graduated from fragile prototype to repeatable engineering pipeline.

## What any solo or team repo can copy {#takeaways}

You do not need a rewrite to rescue an overgrown codebase. Start with one pinned verification command, lock schema validation around API boundaries, keep author and reviewer separate, and measure every release candidate with real browser checks before shipping.
