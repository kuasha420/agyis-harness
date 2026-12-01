<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Onboarding Gotchas & `permissioned-github` Issue Reporting Reference

Detailed remediation playbook for **Stage 4 (Gotcha Troubleshooting)** and **Stage 5 (`permissioned-github` Issue Reporting Shield)** of `/onboard`.

---

## 1. Common Onboarding Gotchas & Fixes

### 1.1 Node / pnpm `engines` and `packageManager` Mismatches
- **Signal**: `Engine Check (ERROR)` or `Engine Check (WARNING)` in `agyis onboard` / `agyis doctor` output, or `--verify` exits non-zero because local `node` / `pnpm` does not match `package.json`.
- **Remediation**:
  1. Enable Corepack and activate the pinned manager:
     ```bash
     corepack enable
     corepack prepare pnpm@10.0.0 --activate
     ```
  2. Switch Node version if `engines.node` requires a newer major:
     ```bash
     pnpm env use --global 22
     ```
  3. Re-run `agyis onboard . --diagnose` to verify `engine_checks.status == "OK"`.

### 1.2 `npx --no-install` Refusal & `no_test_script` During `--verify`
- **Signal**: `--verify` fails with `npx: could not determine executable to run` (network downloads are blocked via `--no-install` and `NPM_CONFIG_YES=false`), or prints the trailing 500 characters of test stderr/stdout directly to `stderr`.
- **Remediation**:
  - Install project dependencies cleanly (`pnpm install --frozen-lockfile` or `npm ci`) before re-running `--verify`.
  - When `test_manifest.full_command` is `null` (`no_test_script`), `--verify` skips cleanly with `skipped: true, reason: "no_test_script"`. Pass `--no-verify` only when explicitly deferring tests to CI.

### 1.3 Legacy `.agent/`, Maintenance `--refresh`, & Custom Command Preservation
- **Signal**: `duplicate_skills` or rule echoes after migrating a legacy `.agent/` repo, or repeated onboard runs churning `.agyis/test_manifest.json` timestamps.
- **Remediation**:
  - `agyis onboard` archives legacy `.agent/` into `.agents/archive/` (unless `--no-prune`), strips legacy boilerplate while preserving custom `Makefile`/`AGENTS.md` commands, and excludes plugin + standalone global skills before writing.
  - Use `agyis onboard . --refresh --verify --commit --json` for maintenance updates: persisted `.agyis/config.json` `stack`/`role`/`"rea": true` overrides are reused, unchanged `.agyis/test_manifest.json` keeps its timestamp, and `agyis rules --lint` + `agyis project ensure . --update` complete the fast-path.

### 1.4 Dirty Working Trees & Untracked Files
- **Signal**: `Working tree has uncommitted changes. Stash/commit your changes or use --allow-dirty.`
- **Remediation**: Pass `--allow-dirty` to record tracked diffs in `.agents/artifacts/pre_onboard_safety.patch` (empty patches are omitted; harness-managed files `AGENTS.md`, `.agents/{rules,skills,ledger}/` are filtered from untracked warnings). Non-harness untracked files appear in `untracked_warning` and are **not** included in the patch.

### 1.5 Project Registry (`projects/*.json`) Legacy Upgrades & Precedence
- **Signal**: Antigravity Desktop fails to detect `gitFolder` / `defaultBranch` or routes to a multi-root container instead of the dedicated repo project.
- **Remediation**:
  - `agyis onboard . --ensure-project` (and `--update-project`) invokes `ensure_project_registered(..., update=True)`, upgrading bare `folderUri` entries to `gitFolder` and refreshing stale `defaultBranch`.
  - Standalone `agyis project ensure . --update` performs the same upgrade without re-running full onboarding.

### 1.6 Database Port Collisions (`5432`)
- **Signal**: `Database Port (5432): WARN` during `backend` or `fullstack` onboarding.
- **Remediation**: Never kill host services blindly; run:
  ```bash
  python3 harness/skills/db-ops/scripts/detect_port_collision.py --find-free --rebind --env .env
  ```

---

## 2. `permissioned-github` Privacy & Safety Shield Matrix

### 2.1 Fail-Closed Target Visibility Resolution
`detect_target_visibility()` determines visibility before assembling any public issue body:
1. Explicit `--visibility {private,oss}` takes precedence when supplied.
2. Otherwise runs `gh repo view <owner/repo> --json isPrivate`.
3. Fails **closed** to `private` whenever `gh` is missing, offline, returns non-zero, returns malformed JSON, or no GitHub remote slug is present.

### 2.2 Redaction & Cross-Linking Rules

| Crossing Tier | Repo / Remote Handling | Redaction Engine | Cross-Link Metadata |
| :--- | :--- | :--- | :--- |
| **`Private -> OSS` (`private`)** | Scrubs detected `owner/repo` -> `[PRIVATE_REPO]` and remote URLs -> `[PRIVATE_REMOTE]` | `sanitize_crosstalk_payload(..., strict=True)` (secrets, emails, extra assignments, home/workspace paths, `.env`, `*.pem`/`*.key`) | Omitted |
| **`OSS -> OSS` (`oss`)** | Preserves public `owner/repo@<short_sha>`, branch, and `https://github.com/owner/repo` | `sanitize_crosstalk_payload(..., strict=False)` (secrets, home/workspace paths, `.env`, `*.pem`/`*.key`) | `Observed during onboarding of <owner/repo> (<sha>) on <branch>` |

### 2.3 `.dirtyroom/` Quarantine Hard Block (`PSL-RE-001`)
- `collect_onboard_diagnostics()` **never** walks or enumerates `.dirtyroom/` paths.
- If `.dirtyroom/` appears in any attached failure trace, MRE, or diagnostic payload, `build_onboard_report()` and `submit_onboard_issue()` **hard-block** with `error_code="dirtyroom_leakage"` and exit code `1`, never invoking `gh issue create`.

### 2.4 Standalone MRE Synthesis (`--mre`)
`--mre` generates a self-contained Python `tempfile.TemporaryDirectory()` reproduction script reflecting the detected stack, package manager, and `engine_checks` status without referencing proprietary paths, internal remotes, or `.dirtyroom/` artifacts.

### 2.5 Mandatory Dry-Run & Confirmation Gate
- `agyis onboard . --report` runs with `dry_run=True` by default, printing the redacted body, visibility badge (`Private -> OSS` / `OSS -> OSS`), sanitization counters (`secrets_redacted`, `paths_anonymized`, `blocked_refs`), and the exact `gh issue create -R <target_repo> --title ... --body ...` preview command.
- Only pass `--submit-issue` after inspecting the preview (or `--widget` card) and confirming target repo (`kuasha420/agyis-harness` by default) with the operator via `ask_question`.
