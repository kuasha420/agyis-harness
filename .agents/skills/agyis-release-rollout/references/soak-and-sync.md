<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Tiered Soak Testing, Telemetry Sync & Post-Restart Verification Playbook

## 1. Tiered Soak Matrix

### Fast Soak (Required for Every RC)
1. **Local Parallel & Serial Suite**:
   - `uv run --frozen pytest -n auto --dist loadfile -q` (run **2x back-to-back** whenever concurrency/timing/test code changed; `0` failures)
   - `./agyis test` (`0` failures)
2. **Governance & Packaging Gates**:
   - `uv run --frozen python3 -m harness.cli audit aff --strict-no-baseline --tests` (`100.0/100`, `0` defects)
   - `uv run --frozen python3 -m harness.cli verify --anti-synthetic` (`0` hard rejections, `0` warnings)
   - `uv run --frozen python3 -m harness.cli verify --spec` + `rules --lint` + `agents validate --json`
   - `uv run --frozen python3 -m harness.cli audit sync-check --include-site` (`0` drift)
   - `agy plugin validate . --strict --json` (`findings: []`)
   - `cmp -s install.ps1 website/install.ps1 && cmp -s install.sh website/install.sh` (verify UTF-8 BOM + LF on `.ps1`)
3. **Remote CI**: **4/4 Python 3.14** CI green (`ubuntu-latest`, `archlinux:latest`, `macos-latest`, `windows-latest` incl. default-CP1252 smoke) + zero unaddressed Codex review comments.
4. **Live Fleet Pre-Verify**: `agyis fleet status --json` (`N/N` reachable, all on target tag), `agyis doctor --json` (`0/0/0` across all nodes), Windows default-CP1252 + dual `hooks.json` check, and post-restart `language_server.log` auth/WebRTC proof on every restarted node.

### Deep Soak (Required for GA & Major Releases — Adds to Fast Soak)
1. **Live Ring 3 Fleet Operations**: Run `agyis fleet exec <node> ...`, `agyis fleet recover <node> --json`, and `agyis fleet sync-git <node> --dry-run` across at least one node per OS family (Linux, macOS, Windows).
2. **End-to-End Clean Installer Soak**: Verify fresh wheel install via `install.sh` (Linux/macOS) and `install.ps1` (Windows, with `PYTHONUTF8` unset) against published Release assets & `SHA256SUMS.txt`.
3. **5-Minute Daemon Stability Soak**: Confirm background sync daemons (`systemd` / `launchd` / `schtasks`) stay active with zero crash-loops, stable RSS, and zero unhandled tracebacks in logs over a 5-minute window.

## 2. Operator-Pre-Approved Fleet Telemetry Sync Playbook

Pre-approved to execute automatically across all **already-authenticated** fleet nodes once every node is live on the target release:

1. **Resolve Hub Endpoint on Anchor**:
   ```bash
   agyis auth status --json   # Read configured endpoint dynamically; NEVER print token
   ```
2. **Audit Auth & Service State on Every Node**:
   - Check `agyis auth status --json` and `agyis sync --service status`.
   - **Hard Credential Stop**: If ANY node reports `authenticated: false`, **STOP before copying tokens** and ask the operator to either run interactive `gh auth login` on that host OR explicitly authorize in-memory stdin-piped handoff (`subprocess.run(..., input=token + "\n")` into `agyis auth login --endpoint <hub> --json`, zero printing/logging/argv/disk).
3. **Enable & Verify OS-Native Background Services**:
   - **Linux**: `agyis sync --service install` → verify `agyis-sync.service` `enabled + active` with `--pull-self`.
   - **macOS**: Ensure `SSL_CERT_FILE=/etc/ssl/cert.pem` in shell and `com.agyis.sync.plist` → `agyis sync --service install` → verify `launchd` `com.agyis.sync` running (`PID > 0`, never exited).
   - **Windows**: `$env:USERDOMAIN = $env:COMPUTERNAME; agyis sync --service install` → verify `\Agyis\TelemetrySync` active/running.
4. **Extract & Push All New Sessions (Every Remote Node + Anchor)**:
   - Run `agyis audit extract` first on cold/fresh nodes (initializes `~/.local/share/agyis/telemetry.db` and ingests local Antigravity transcripts), then `agyis sync --push --json`.
   - Verify `agyis sync --push --dry-run --json` reports `0` pending sessions/steps/tool calls.
5. **Pull All Telemetry into Anchor & Verify DB**:
   - On anchor: `agyis sync --pull --all --json` until follow-up `--dry-run` shows `0` pending deltas.
   - Run a read-only SQLite summary query on `~/.local/share/agyis/telemetry.db` (`GROUP BY origin_machine`, `GROUP BY origin_developer`, total sessions/steps/tool calls) to confirm every fleet node's telemetry landed cleanly.

## 3. Post-Restart Verification Checklist (After Operator Restarts Anchor Desktop)

1. `agyis fleet status --json`: confirm `N/N` reachable, all on `v<ver>`, all `LS >= 1`, all `["headless_stream", "visible"]`.
2. Anchor `agyis doctor --json`: confirm `0/0/0` warnings/outdated/missing and `check_in_tree_skills_symlinks: PASS`.
3. Anchor `~/.config/Antigravity/logs/language_server.log`: confirm `has_token=true`, `get_auth_status valid=true`, `RemoteControlEnabled: true`, and updated `v<ver>` plugin hooks/skills loaded cleanly.
4. Anchor `agyis sync --pull --all --dry-run --json` + `agyis sync --service status`: confirm active daemon and `0` pending deltas.
5. Update `walkthrough.md` with observed pre- and post-restart tables and post `[done]` (no `@`) on any active swarm board.
