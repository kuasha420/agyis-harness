<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Test Harmonization Lifecycle & Anti-Synthetic Details

Extended workflow diagrams, safety guarantees, and anti-synthetic gate details supporting `agyis-test-harmonize`.

## 1. Dual-Mode Harmonization Flow

```mermaid
flowchart LR
    A["Audit Manifests\n(package.json, Cargo.toml, pyproject.toml, Makefile)"] --> B{"Execution Mode?"}
    B -->|"--dry-run (Default)"| C["Unified Diff Preview\n• Zero disk side-effects\n• Schema preview"]
    B -->|"--apply / --yes"| D["Pre-Mutation Backup Patch\n.agyis/backups/test_harmonize_<ts>.patch"]
    D --> E["Surgical Script Injection\n(Preserve existing custom scripts)"]
    E --> F["Generate .agyis/test_manifest.json"]
    F --> G["Verify via agyis test --diff"]
```

### Automated Safety Guarantees
1. **Zero Dry-Run Mutation**: Default `agyis harmonize test` / `--dry-run --json` emits unified diffs and gap reports without touching disk.
2. **Pre-Mutation Backup Patch**: `--apply` / `--yes` writes `.agyis/backups/test_harmonize_<timestamp>.patch` prior to editing manifests.
3. **Custom Script Preservation**: Pre-existing custom `test*` scripts are never overwritten; only missing standardized tiers are added, preserving formatting/indentation.

## 2. Anti-Synthetic Issue #88 Smell Rules (`SM001`–`SM006`)
- **`SM001` (enforced) vs. `SM004` / `SM005` (advisory)**: Replace chained `MagicMock()` / `vi.fn().mockReturnValue(...)` stubs with in-memory stateful fakes or `tempfile.TemporaryDirectory()`. System boundary adapters (`socket`, `subprocess`, `docker`, `pty`) receive automatic exemptions. Only `SM001`/`SM003`/`SM006` hard-block; `SM004`/`SM005` emit advisory diagnostics.
- **`SM002` (0% UI Mounting)**: Upgrade React/Vue/Svelte Vitest suites to `'happy-dom'` / `'jsdom'` with `@testing-library/react`. `TSJSTestSmellScanner` distinguishes direct component calls (`Header(props)`) from JSX mounts (`render(<Foo />)`), constructors (`new Foo()`), declarations, and builtins (`Date`, `URL`, `Error`, `Map`, `Set`, `Promise`, `RegExp`).
- **`SM003` (Pixel VRT & A11y, enforced)**: Replace `fs.existsSync('screenshot.png')` with `await expect(page).toHaveScreenshot(...)` (`maxDiffPixelRatio`) and `@axe-core/playwright` (`injectAxe`, `checkA11y`).
- **`SM006` (`ASSERTION_EVASION`, enforced incl. Rust parity)**: `agyis doctor --anti-synthetic`, `agyis verify --anti-synthetic`, and `completion_fence_hook` scan modified Python, JS/TS, and Rust test diff hunks for deleted/relaxed assertions or newly added skips lacking SUT edits (honoring justified `# agyis: no-smell SM006` waivers).
- **Shared blake2b Cache (`A3`)**: `agyis verify --anti-synthetic` and `agyis audit aff --tests` share a blake2b disk cache (reporting per-file/workspace `MDI = mocks / assertions` without double-scanning). `verify --anti-synthetic` is slated for alias deprecation in `v3.0`.
- **Policy v3 Profiles (`.agyis/policy.toml`)**:
  - `external`: auto-selected when `.agyis/` is absent (scoped exit-`0` tests accepted, zero full-suite block, zero mutation).
  - `dev`: default for onboarded repos (`--unit`/affected lane + AFF + cached smells).
  - `strict`: PR/release/risk-path gate (full parallel suite + bounded risk-triggered mutation + `audit certify`).
