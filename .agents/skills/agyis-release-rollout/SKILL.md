---
name: agyis-release-rollout
description: >-
  Project-scoped end-to-end Agyis Harness release, upgrade, multi-OS fleet rollout,
  onboarding, tiered soak testing, safe Antigravity restart/relaunch, and
  operator-pre-approved telemetry sync runbook. Activate when merging PRs into
  develop/main, cutting RC/GA tags, rolling out upgrades across Linux/macOS/Windows
  fleet nodes, diagnosing cross-OS anomalies, restarting Antigravity across the fleet,
  or running fleet-wide telemetry sync.
license: Apache-2.0
compatibility: Antigravity >=2.34, agyis-harness >=2.2
metadata:
  author: "Purrfect Software Limited"
  version: "1.0.0"
  scope: "project"
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Agyis Harness Release, Fleet Rollout, Soak & Telemetry Sync Runbook

Project-scoped Layer 3 operational runbook for shipping `agyis-harness` releases and rolling them out cleanly across Linux (Arch/KDE Wayland), macOS (`arm64`), and Windows 11 fleet nodes.

- Platform footguns & recovery recipes: [references/cross-os-footguns.md](references/cross-os-footguns.md)
- Tiered Fast/Deep Soak matrices & telemetry sync playbooks: [references/soak-and-sync.md](references/soak-and-sync.md)

## Non-Negotiable Invariants

1. **Merge & Tag Hygiene**: ALWAYS merge PRs with `gh pr merge <num> --merge --delete-branch` (never `--squash`). Never force-move or delete a pushed `v*` tag — fix on `develop` and cut `rcN+1`. Never chain the GitHub plugin `gh` launcher with plain `git` on the same shell line.
2. **Dynamic Config Only (`PSL-INV-008`)**: Discover active nodes from `~/.config/agyis/fleet.json` (`agyis fleet status --json`) and the telemetry hub from `agyis auth status --json`. Never hardcode personal hosts, usernames, private endpoints, or tokens in repo files or logs.
3. **Never Kill the Active Anchor Desktop**: Restart remote fleet Antigravity instances first, verify login & LS health on every remote node, then **pause and wait for the operator** to restart the local anchor Desktop before post-restart verification.
4. **Credential Safety & Pre-Approved Sync Boundary**: Telemetry sync is pre-approved to run automatically across all **already-authenticated** fleet nodes (service enable/restart, extract, push, anchor pull). For any **unauthenticated** node, ALWAYS pause and ask operator authorization before piping tokens via stdin — never print, echo, or log any PAT/token.

## 7-Stage Rollout Procedure

### Stage 1 — Pre-Release Soak & CI Certification
Run the **Fast Soak** (every RC) or **Deep Soak** (GA / major release) matrix in [references/soak-and-sync.md](references/soak-and-sync.md), confirm **4/4 Python 3.14 CI green** (incl. Windows default-CP1252 smoke test), zero raw `win32`/`nt` wall-clock budgets outside `tests/_ci_timing.py`, and all automated Codex review findings resolved.

### Stage 2 — `--merge`, Release Bump, Parity Sweep & Tag Publish
1. Merge PR via `gh pr merge <num> --merge --delete-branch`, then pull `develop` and remove merged local branch.
2. Bump version & compact ledger (`<= 49` lines strictly):
   ```bash
   uv run --frozen python3 -m harness.cli release bump <ver> --apply
   wc -l docs/taxonomy/project-ledger.md   # MUST be < 50
   ```
3. Sweep all **4 release-parity surfaces** (`website/index.html` label, all `website/**/*.html` `?v=<ver>`, `INSTALL.md` pinned examples, `docs/runbooks/*.md` frontmatter `version:`) and verify zero stale hits via `git grep -n '<prev-ver>' -- website/ docs/ README.md roadmap.md INSTALL.md harness/ .github/`.
4. Run `release check --version v<ver> --include-site` + local Fast Soak checks, commit `chore(release): prepare v<ver>`, get independent reviewer PASS, then tag `v<ver>` and push `origin develop v<ver>`.
5. Watch `Release Pipeline` until **5/5 first-try GREEN** and verify `.whl`, `.tar.gz`, and `SHA256SUMS.txt` on GitHub Releases.

### Stage 3 — All-OS Fleet Rollout & Onboarding
Roll out `v<ver>` to every enabled node in `~/.config/agyis/fleet.json` (never re-add intentionally removed nodes):
- **Anchor (Linux symlink)**: verify `develop` @ release SHA, refresh `agyis install --global --symlink --all-surfaces --no-restart`, restart `agyis-sync.service`.
- **Remote Linux copy nodes**: fast-forward clean checkouts (`git pull --ff-only`), upgrade CLI to `v<ver>`, run `agyis install --global --copy --all-surfaces --no-restart`, restart `agyis-sync.service`.
- **Remote macOS symlink nodes**: resolve `readlink ~/.gemini/config/plugins/agyis-harness`, pull `--ff-only`, refresh `agyis install --global --symlink --source-dir <repo> --all-surfaces --no-restart`.
- **Remote Windows copy nodes**: install via raw tag `install.ps1` or verified Release CDN wheel with `PYTHONUTF8` unset; remediate `os error 448` uv junctions if hit (see [references/cross-os-footguns.md](references/cross-os-footguns.md)); verify zero `PYTHONPATH=` in both plugin `hooks.json` paths.
- Run onboarding/capability refresh (`--timeout 10` for Windows nodes) and `agyis fleet status --json` + `agyis fleet recover <node> --json`.

### Stage 4 — Cross-OS Anomaly Diagnosis & Pre-Restart Verification
Resolve all warnings before restarting Antigravity:
- `agyis fleet status --json`: confirm `N/N` reachable, all on `v<ver>`, `LS >= 1`, `["headless_stream", "visible"]`.
- `agyis doctor --json` on every node (use login shell `zsh -lc` on Linux if `~/.local/bin` is login-only; clear `PYTHONUTF8`/`PYTHONIOENCODING` on Windows): confirm **`0/0/0`** (`warning/outdated/missing`).

### Stage 5 — Safe Cross-OS Remote Antigravity Restart & Auth Proof
Restart all **remote** Antigravity instances cleanly without breaking OS keyrings (exact commands in [references/cross-os-footguns.md](references/cross-os-footguns.md)):
- **Linux / KDE Plasma 6 Wayland**: Graceful `SIGTERM` → transient `systemd-run --user --unit=antigravity-desktop --collect /usr/bin/env -u SSH_CLIENT -u SSH_CONNECTION -u SSH_TTY /usr/bin/antigravity` (NEVER launch directly from SSH!).
- **macOS**: Quit via `osascript` → `open -a Antigravity` (`launchd`, zero `SSH_*`) + restart `com.google.antigravity-cli-daemon` if loaded.
- **Windows 11**: Graceful stop → relaunch in **interactive Session 1** via one-shot Scheduled Task (delete temp task immediately after verifying PIDs).
- **Mandatory Auth Proof**: Confirm zero `SSH_*` vars on Linux `/proc/<ls_pid>/environ` and verify `language_server.log` on every restarted node shows `has_token=true`, `get_auth_status valid=true`, `RemoteControlEnabled: true` (zero `SSH session detected`!).

### Stage 6 — Operator-Pre-Approved Fleet Telemetry Sync
Execute the full telemetry sync playbook in [references/soak-and-sync.md](references/soak-and-sync.md):
1. Resolve hub endpoint dynamically via `agyis auth status --json` on anchor.
2. Verify auth on every live node (pause & ask operator if any node is unauthenticated!).
3. Ensure OS-native sync service is installed & active on every node (`systemd` with `--pull-self`, `launchd` with `SSL_CERT_FILE=/etc/ssl/cert.pem`, Windows `schtasks` with `$env:USERDOMAIN = $env:COMPUTERNAME`).
4. On fresh/all nodes: run `agyis audit extract` (initializes `telemetry.db` on cold hosts) then `agyis sync --push --json` until `0` pending.
5. On anchor: run `agyis sync --pull --all --json` until `0` deltas and verify per-machine counts in `~/.local/share/agyis/telemetry.db`.

### Stage 7 — Pause for Anchor Restart & Post-Restart Verification
1. Present the pre-restart verification & telemetry matrix (posting `[done]` with no `@` on active `/swarm` board so `monitor` rests cleanly) and pause for the operator to restart local anchor Antigravity Desktop.
2. After anchor restart, run the post-restart checklist in [references/soak-and-sync.md](references/soak-and-sync.md) (`fleet status`, anchor `doctor`, anchor `language_server.log` + hooks/skills check, `sync --pull --all --dry-run`) and update `walkthrough.md`.
