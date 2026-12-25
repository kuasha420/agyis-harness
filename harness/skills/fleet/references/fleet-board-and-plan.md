<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Fleet Board Plan, Channels, LAN Worktrees & MCP Reference

Companion reference for `/fleet` (`SKILL.md`). All examples are generic (`ADR-014`) with zero personal paths, hostnames, or credentials.

## 1. `plan.json` Overview Contract (`fleet_plan` / `agyis fleet plan`)

The Fleet Board Overview (`sidecar://agyis-harness/fleet_board/`) builds live thread progress, system alerts, and the screenshot reel deterministically from `plan.json` + `board.db` at `$0` tokens (no narrator LLM):

```json
{
  "goal": {
    "title": "Refactor transport and verify cross-node",
    "line": "Split parser, driver, and UI tests across paired nodes."
  },
  "tasks": {
    "parser": "Implement protocol parser and unit tests",
    "driver": "Wire stream-json SSH pipe and reconnect logic",
    "verifier": "Audit diffs, run strict gates, verify clean merge"
  },
  "threads": [
    {
      "id": "t-core",
      "title": "Protocol & SSH driver",
      "goal": "Zero-leak streaming parser and reconnect tests pass.",
      "tasks": ["parser", "driver", "verifier"]
    }
  ]
}
```

- `goal.title`: 4–8 words; `goal.line`: `<= 12` words.
- `tasks`: maps each member name to a few-word ownership label.
- `threads`: 1–6 outcome-based groups (never one thread per agent); every worker belongs to one.
- Rewrite `plan.json` only when workers are added, ownership shifts, or the goal changes. Never write live status, blockers, or questions into `plan.json` — those derive from the board.

## 2. `Screenshot:` Timeline & Mobile Ledger (`FLEET_LEDGER.md`)

For visual/UI tasks, instruct workers in their brief to emit each milestone screenshot on its own line:

```text
Screenshot: <abs_path> | <caption, at most 10 words>
```

- Save frames under `<appData>/brain/<coord_cid>/fleet_shots/` (`.png`, `.jpg`, `.jpeg`, `.webp`, `<= 8 MiB`, max 24 frames per fleet).
- Keep the same viewport, window size, and theme across shots; full window, no crops or diff images. Skip for backend, infra, or docs work.
- **Mobile Remote Control**: `.agents/artifacts/fleet/FLEET_LEDGER.md` (git-excluded, `< 16 KiB`) is regenerated atomically on milestones, `[done]`, and `fleet_land` harvests so Antigravity Mobile operators can review node health, `#seq` highlights, and Gate 2 verdicts in one tap.

## 3. Addressing, Channels & Wakeup Routing

| Pattern | Behavior | When to Use |
| :--- | :--- | :--- |
| `@<worker>` | Wakes one worker (any channel) | Normal task handoffs, questions, review fixes |
| `@<prefix>` | Wakes all `<prefix>-1..N` copies | Broadcast to a sharded `n`/`tasks` worker pool |
| `@#<channel>` | Wakes all subscribers of `#<channel>` | Cross-area asks (`@#ui is the token schema frozen?`) |
| `@all` | Wakes every live member | Rare fleet-wide rules or interface changes only |
| No `@` | Stored on board; wakes nobody immediately | Final `[done] <summary>` closeout or passive logs |

- Every member sees `main` plus its subscribed channels; `coordinator` and `monitor` see all channels. Keep area chatter inside area channels so `main` stays quiet.

## 4. Cross-Host `workspace: "share"` LAN Git Lifecycle

1. **Provision (Spawn)**: Anchor pushes `HEAD` over LAN SSH to remote `refs/fleet/<fleet_id>/base` (`--from-origin` fetches `origin` instead) and creates isolated remote worktree `<repo>/.worktrees/fleet-<fleet_id>-<worker>` on branch `fleet/<fleet_id>/<worker>` — never touching the remote host's main checkout.
2. **Land (`fleet_land <worker>`)**: Anchor verifies remote cleanliness and commits ahead of base, fetches `refs/heads/fleet/<fleet_id>/<worker>` directly over LAN SSH into `refs/remotes/fleet/<fleet_id>/<worker>`, runs local Gate 2 (`audit aff --strict-no-baseline --tests`, `verify --anti-synthetic`, optional `audit certify`) inside an isolated Anchor worktree, updates `FLEET_LEDGER.md`, and prints exact GPG-signed merge commands (`git merge --no-ff -S`).
3. **Teardown (`fleet_kill <worker>`)**: Stops the remote driver/process, refuses if unlanded commits remain (unless `--force`), removes `.worktrees/fleet-<fleet_id>-<worker>`, and prunes worktree metadata (never `git reset --hard`).

## 5. `fleet_*` MCP Tool Parameter Summary (`agyis-harness_agyis`)

- `fleet_init_session`: `{title, workspace_root?, coordinator_cid?}` -> `{fleet_id, open_board}`
- `fleet_plan`: `{fleet_id, goal: {title, line}, tasks: {...}, threads: [...]}`
- `fleet_add`: `{fleet_id, name, brief, node?, transport?: "headless_stream"|"visible"|"cloud_4b"|"local", workspace?: "inherit"|"share", channels?, model?, effort?, n?, tasks?, cloud?, max_tokens?}`
- `fleet_post`: `{fleet_id, text, channel?: "main", kind?}` -> `{seq, wake_targets}`
- `fleet_read`: `{fleet_id, since?: 0, seqs?, channel?, limit?: 50, status?: false}`
- `fleet_status`: `{fleet_id?}` -> roster, node telemetry, quota gate, active jobs, `open_board`
- `fleet_land`: `{fleet_id, worker, run_certify?: false}` -> Gate 2 verdict, ledger path, GPG merge command
- `fleet_kill`: `{fleet_id, name, force?: false}` -> teardown status & cleanup summary
