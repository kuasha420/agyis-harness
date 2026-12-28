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

- **Supported Platforms**: Linux (`x86_64` / `arm64`) and macOS (Apple Silicon `arm64` / Intel `x86_64`).
- **Python**: CPython `>=3.12` (`3.14` recommended). If system `python3` is older (e.g. macOS 3.9, Ubuntu 22.04 3.10), `uv` automatically provisions hermetic CPython `>=3.12` — do **not** modify system Python.
- If `uv` is missing, `install.sh` will bootstrap it (or run `curl -fsSL https://astral.sh/uv/install.sh | sh` after confirming with the user).

---

## Phase 2: Install Verified CLI

Run the fail-closed POSIX installer (verifies `SHA256SUMS.txt` before installing):

```sh
# Recommended: latest stable release
curl -fsSL --proto '=https' --tlsv1.2 https://kuasha420.github.io/agyis-harness/install.sh | sh

# Or opt into latest release candidate (RC)
curl -fsSL --proto '=https' --tlsv1.2 https://kuasha420.github.io/agyis-harness/install.sh | sh -s -- --channel rc

# Or pin an exact release tag
curl -fsSL --proto '=https' --tlsv1.2 https://kuasha420.github.io/agyis-harness/install.sh | sh -s -- --version v2.2.0-rc5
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

---

## Phase 3: Global Plugin Registration & Health Check

Register the global Antigravity plugin, hooks, modular skills, themes, sidecar, and MCP entrypoints across surfaces, then run diagnostics:

```sh
agyis install --global --all-surfaces
agyis doctor --json
```

- **Safety guarantee**: `agyis install` performs a non-destructive merge of existing `mcp_config.json`, `hooks.json`, and `AGENTS.md` files, creating `.bak` backups before modifying them.
- **Health check**: inspect the JSON output of `agyis doctor --json`. Report any failing **required** checks clearly; optional warnings (`rea`, `cua-driver`, `tshark`, etc.) are informational unless the user asked for those extras. If Python/runtime warnings remain, suggest `agyis doctor --heal`.

---

## Phase 4: Interactive Opt-In Setup (Ask User First)

**Do NOT run these automatically.** Present the 3 options briefly and run only what the user explicitly selects:

1. **Onboard current git repository** (auto-detects stack, purges stale caches, deduplicates skills, writes `.agyis/test_manifest.json`):
   ```sh
   agyis onboard .
   ```
   *(Add `--dry-run` to preview without touching disk, or `--create-branch chore/agyis-onboard` to isolate changes.)*

2. **Background local telemetry harvest daemon** (systemd user timer on Linux / LaunchAgent on macOS — **100% local-only** unless the user explicitly configures a remote Hub):
   ```sh
   agyis sync --service install
   ```

3. **Multi-node LAN/Tailscale fleet** (standalone orchestration across SSH nodes — zero `knot-mesh` required):
   ```sh
   agyis fleet onboard
   ```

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
