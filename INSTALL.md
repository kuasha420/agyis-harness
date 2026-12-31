<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Agyis Harness — Agentic Guided Install Contract (`INSTALL.md`)

> **Turn-1 Prompt**: Paste this into any coding agent (Google Antigravity, Claude Code, Codex, OpenCode):
>
> `Install and set up Agyis Harness from https://github.com/kuasha420/agyis-harness following INSTALL.md.`

Execute these 6 phases in order. Stop and ask the user before running any optional step in **Phase 4** or making destructive edits. Never fabricate tool output; report observed stdout/exit codes verbatim.

---

## Phase 1: Preflight (Read-Only)

Check the host platform and existing tools without modifying disk:

```sh
uname -s; uname -m; echo "SHELL=${SHELL:-unknown}"
for cmd in uv python3 git agy curl; do
  if command -v "$cmd" >/dev/null 2>&1; then
    printf '%s: %s (%s)\n' "$cmd" "$(command -v "$cmd")" "$("$cmd" --version 2>&1 | head -n 1)"
  else
    printf '%s: MISSING\n' "$cmd"
  fi
done
ls -d "$HOME/.gemini" "$HOME/.gemini/config" "$HOME/.local/bin" 2>/dev/null || true
```

- **Supported Platforms**: Linux (`x86_64` / `arm64`), macOS (Apple Silicon `arm64` / Intel `x86_64`), and Windows 10/11 (PowerShell 5.1+ / PowerShell 7+).
- **Python**: CPython `>=3.12` (`3.14` recommended). If system `python3` is older (e.g. macOS 3.9, Ubuntu 22.04 3.10), `uv` automatically provisions hermetic CPython `>=3.12` — do **not** modify system Python.
- If `uv` is missing, confirm with the user before letting `install.sh` bootstrap it (or run `curl -fsSL https://astral.sh/uv/install.sh | sh` yourself). In non-TTY coding-agent shells, `install.sh` aborts (`exit 1`) if `uv` is missing unless `--yes` is passed.

---

## Phase 2: Install Verified CLI

Run the fail-closed POSIX installer (verifies `SHA256SUMS.txt` before installing):

```sh
# Recommended: latest stable release (add --yes in non-TTY agent shells after confirming uv bootstrap)
curl -fsSL --proto '=https' --tlsv1.2 https://kuasha420.github.io/agyis-harness/install.sh | sh
# Non-TTY agent shell when uv is missing (after user confirmation):
# curl -fsSL --proto '=https' --tlsv1.2 https://kuasha420.github.io/agyis-harness/install.sh | sh -s -- --yes

# Or opt into latest release candidate (RC) — add --yes if uv is missing in non-TTY shells
curl -fsSL --proto '=https' --tlsv1.2 https://kuasha420.github.io/agyis-harness/install.sh | sh -s -- --channel rc

# Or pin an exact release tag
curl -fsSL --proto '=https' --tlsv1.2 https://kuasha420.github.io/agyis-harness/install.sh | sh -s -- --version v2.2.0-rc15
```

- **Restricted `curl` fallback**: download the `.whl` and `SHA256SUMS.txt` from [GitHub Releases](https://github.com/kuasha420/agyis-harness/releases), verify the digest locally, and run:
  ```sh
  sh install.sh --archive ./agyis_harness-*.whl --checksums ./SHA256SUMS.txt
  # or directly:
  uv tool install --force --python ">=3.12" ./agyis_harness-*.whl
  ```
- **Dev branch (unverified source checkout)**: `sh install.sh --channel dev` installs `git+https://github.com/kuasha420/agyis-harness.git@develop`.
- Ensure `$HOME/.local/bin` is on `$PATH`:
  ```sh
  export PATH="$HOME/.local/bin:$PATH"
  command -v agyis && agyis --version
  ```
  If `$HOME/.local/bin` is missing from the user's shell rc file, tell them to run `uv tool update-shell` or add `export PATH="$HOME/.local/bin:$PATH"`.

### Windows (PowerShell 5.1+ / PowerShell 7+)

Run the native fail-closed PowerShell installer (`install.ps1`) using download-then-execute — **zero admin rights required**:

```powershell
# Recommended: download and execute latest verified stable release
Invoke-WebRequest -UseBasicParsing https://kuasha420.github.io/agyis-harness/install.ps1 -OutFile "$env:TEMP\agyis-install.ps1"; & "$env:TEMP\agyis-install.ps1"

# Preview planned actions without modifying the system or hitting the network
& "$env:TEMP\agyis-install.ps1" -DryRun

# Opt into latest release candidate (RC) — add -Yes if uv is missing in unattended shells
& "$env:TEMP\agyis-install.ps1" -Channel rc -Yes

# Pin an exact release tag
& "$env:TEMP\agyis-install.ps1" -Version v2.2.0-rc15

# Install from the dev branch (unverified source checkout on @develop)
& "$env:TEMP\agyis-install.ps1" -Channel dev

# Install editable from a local agyis-harness checkout
.\install.ps1 -Dev

# Skip modifying User PATH (leaves %USERPROFILE%\.local\bin unchanged)
& "$env:TEMP\agyis-install.ps1" -SkipPath
```

- **ExecutionPolicy fallback**: If PowerShell blocks script execution, run:
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File "$env:TEMP\agyis-install.ps1"
  ```
- **Copy mode by default**: `install.ps1` runs `agyis install --global --copy --all-surfaces` so no elevated privileges or symlinks are needed on Windows.
- **User-scope PATH only**: `%USERPROFILE%\.local\bin` is appended idempotently to the **User** `PATH` via `[Environment]::SetEnvironmentVariable(..., 'User')` (never touches `Machine`/`HKLM`). Pass `-SkipPath` to skip this step.
- **Optional Developer Mode (`-Symlink`)**: If you prefer live symlinked installs from a local checkout, enable **Settings → System → For developers → Developer Mode** first and pass `-Symlink`.
- **`uv` bootstrap / fallbacks**: If `uv` is missing, `install.ps1` can bootstrap it over HTTPS (pass `-Yes` for unattended runs) or you can install it via `scoop install uv` or `winget install --id=astral-sh.uv -e`. `install.ps1` then ensures CPython `3.14` via `uv`.
- **Safety**: `install.ps1` verifies `SHA256SUMS.txt` over HTTPS, never hand-edits Antigravity `config.json`, and respects `AGYIS_SKIP_CONFIG_JSON_WRITE`.

---

## Phase 3: Global Plugin Registration & Health Check

Register the global Antigravity plugin, hooks, modular skills, themes, sidecar, and MCP entrypoints across surfaces, then run diagnostics:

```sh
agyis install --global --all-surfaces
agyis doctor --json
```

- **Safety guarantee**: `agyis install` performs a non-destructive merge of existing `mcp_config.json`, `hooks.json`, and `AGENTS.md` files, creating `.pre-agyis.<ts>.bak` backups before modifying them (preserving `0600` permissions on `mcp_config.json`).
- **Health check**: inspect the JSON output of `agyis doctor --json`. **Core required** tools are `python >=3.12` (system or hermetic `uv`-managed), `uv`, and `git`; `matrix.json` tools (`node`, `pnpm`, `gh`, `rg`, `fd`, `ssh`) and extras (`rea`, `cua-driver`, `tshark`, etc.) are **optional** unless the user asked for those stacks. If Python/runtime warnings remain, suggest `agyis doctor --heal` (which keeps `agyis-sync.service` opt-in).

---

## Phase 4: Interactive Opt-In Setup (Ask User First)

**Do NOT run these automatically.** Present the 3 options briefly and run only what the user explicitly selects:

1. **Onboard current git repository** (auto-detects stack, purges stale caches, deduplicates skills, writes `.agyis/test_manifest.json`):
   ```sh
   agyis onboard .
   ```
   *(Default is non-rollback. Add `--dry-run` to preview, `--create-branch chore/agyis-onboard` to isolate changes, `--allow-dirty` for dirty trees, or `--verify` for strict clean-HEAD rollback on verification failure.)*

2. **Background local telemetry harvest daemon** (Linux systemd user unit or macOS LaunchAgent `com.agyis.sync` with headless `user/<uid>` fallback — **100% local-only** unless a remote Hub is configured; enables **and starts** immediately):
   ```sh
   agyis sync --service install
   ```

3. **Multi-node LAN/Tailscale fleet** (standalone orchestration across Linux, macOS Apple Silicon, and Windows 11 SSH nodes — zero `knot-mesh` required, fail-open LAN mDNS/Bonjour + SSH diagnostics):
   ```sh
   agyis fleet onboard
   agyis fleet node list
   ```
   *(Manage nodes anytime with `agyis fleet node {discover,add,list,remove,enable,disable,refresh}`.)*

*(Optional daily verified self-upgrade timer — `systemd` on Linux or LaunchAgent `com.agyis.upgrade` on macOS: `agyis upgrade --service install`.)*

---

## Phase 5: Mandatory Activation Step

Tell the user explicitly:

> **Reload Antigravity Desktop** (`Cmd/Ctrl+Shift+P` → **Reload Window**, or restart Antigravity Desktop) so newly installed hooks, skills, themes, sidecar, and MCP tools load.

After reload, verify live readiness:

```sh
agyis status
agyis cockpit status
```

---

## Phase 6: Clean Uninstall Reference

To remove Agyis Harness completely without touching user repositories:

```sh
agyis uninstall
uv tool uninstall agyis-harness
```
