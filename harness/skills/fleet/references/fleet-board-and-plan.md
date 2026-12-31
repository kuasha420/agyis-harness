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

1. **Provision (Spawn)**: The local coordinator pushes `HEAD` over LAN SSH to remote `refs/fleet/<fleet_id>/base` (`--from-origin` fetches `origin` instead) and creates isolated remote worktree `<repo>/.worktrees/fleet-<fleet_id>-<worker>` on branch `fleet/<fleet_id>/<worker>` — never touching the remote host's main checkout.
2. **Land (`fleet_land <worker>`)**: The local coordinator verifies remote cleanliness and commits ahead of base, fetches `refs/heads/fleet/<fleet_id>/<worker>` directly over LAN SSH into `refs/remotes/fleet/<fleet_id>/<worker>`, runs local Gate 2 (`audit aff --strict-no-baseline --tests`, `verify --anti-synthetic`, optional `audit certify`) inside an isolated local review worktree, updates `FLEET_LEDGER.md`, and prints exact GPG-signed merge commands (`git merge --no-ff -S`).
3. **Teardown (`fleet_kill <worker>`)**: Stops the remote driver/process, refuses if unlanded commits remain (unless `--force`), removes `.worktrees/fleet-<fleet_id>-<worker>`, and prunes worktree metadata (never `git reset --hard`).

## 5. Cross-Host Existing-Conversation Steering (`threads`, `send`, `handoff`)

Inspect and steer live Desktop/CLI Antigravity conversations on local or remote Ring 3 nodes through each host's loopback `fleet_board` sidecar without writing temporary files or leaking secrets onto argv:

| Command | Verified Flags & Defaults | Sidecar Route |
| :--- | :--- | :--- |
| `agyis fleet threads <node>` | `--query`/`-q <str>`, `--limit <1..100>` (`25`), `--surface {all,desktop,cli}` (`all`), `--include-archived`, `--manifest`, `--broker-file`, `--timeout` (`15.0`), `--json` | `GET /api/crosstalk/threads` |
| `agyis fleet send <node> <cid> ["<msg>"]` | `--title`, `--cid` (caller lineage), `--from-project`, `--to-project`, `--role`, `--intent` (`fleet_send`), `--artifacts <csv>`, `--include-checkpoint`, `--hop` (`1`), `--max-hops` (`2`, hard cap `3`), `--dry-run`, `--manifest`, `--broker-file`, `--workspace`/`-w`, `--timeout` (`20.0`), `--json` | `POST /api/crosstalk/send` |
| `agyis fleet handoff <node> --to-cid <cid>` | `--to-cid <cid>` (steers existing thread with `intent="fleet_handoff"`, returning `handoff: true, steered_existing: true`), `--cid`, `--brief`/`-b`, `--role`, `--artifacts <csv>`, `--include-checkpoint`, `--mode {auto,visible,headless}` (`auto`), `--force`, `--manifest`, `--broker-file`, `--workspace`/`-w`, `--json` | `POST /api/crosstalk/send` |

- **Example Flow**:
  ```bash
  agyis fleet threads node-a --surface all --limit 25
  agyis fleet send node-a <cid> "Re-run unit tests and post summary" --cid <caller_cid> --dry-run
  agyis fleet handoff node-a --to-cid <cid> --cid <caller_cid> --include-checkpoint --brief "Take over verification"
  ```
- **256-Bit `operator_token` & Loopback Bridge**:
  - Every live `FleetBoardServer` mints a dedicated 256-bit `operator_token` (`secrets.token_urlsafe(32)`) persisted only in `0600` `broker.json` (`0700` parent directory; default `<data_dir>/fleet/broker.json`, overridable via `AGYIS_FLEET_BROKER_FILE` or `--broker-file`).
  - Local coordinator nodes call `http://127.0.0.1:<port>` directly via `discover_active_broker(..., include_operator_token=True)`. Remote nodes stream a single JSON request over ControlMaster SSH `stdin` to stdlib-only `sidecar_crosstalk_bridge.py` (`python3 -s -c`), which opens `broker.json` strictly on the target host (`O_NOFOLLOW`, regular file `<= 64 KiB`, loopback `127.0.0.1` check) and sends `Authorization: Bearer <operator_token>` (verified via constant-time `hmac.compare_digest`). If no live sidecar is present, the bridge exits `42` with `code="SIDECAR_NOT_RUNNING"`.
  - `operator_token` is isolated from per-fleet `AGYIS_FLEET_TOKEN` and UI `X-Sidecar-Token` (`ui_token`) and never traverses CLI argv or leaves the target host.
- **D6 Guards, `.dirtyroom/` Block & Audit Ledger**:
  - Both outbound (`remote_steer.py`) and target-side (`board_server_routes.py`) validate crosstalk hop/loop guards (`validate_crosstalk_guards`) and scrub secrets/paths (`sanitize_crosstalk_payload`) before wrapping messages in `[CROSSTALK-V1]`.
  - Any reference to `.dirtyroom/` is hard-blocked cleanly (`blocked: true`, `code`/`reason: "dirtyroom_leakage"`, HTTP `422`) before delivery.
  - Non-dry-run `send` / `handoff --to-cid` calls record a `ring3` job in `jobs.db` and write a git-excluded audit ledger under `.agents/artifacts/fleet/crosstalk_send_<job_id>.md`.

## 6. Fleet & Swarm (Optional Nested `/swarm`), 4-Tier Topology UI, SSE & Direct Steer

- **Nested Local Swarm Leads (`role="lead"` / `nested_swarm=true`)**:
  - Spawning a worker with `role="lead"` or `nested_swarm=true` (`agyis fleet add <name> --node node-a --role lead --nested-swarm`) sets `metadata.nested_swarm = true` and auto-prefixes `/swarm ` onto Turn 1 (`format_nested_swarm_prompt`) without duplicating `/swarm` or altering the public board brief.
  - For `headless_stream` leads, the stdin bootstrap sets `AGYIS_FLEET_WATCH_SUBSWARM=1` and launches pure-stdlib `subswarm_watcher.py` (detached child bound to `AGYIS_FLEET_PARENT_PID`, zero argv tokens). It watches `<appData>/brain/<cid>/.system_generated/swarm/{swarm.json,members.json,plan.json,board.jsonl}` (`O_NOFOLLOW`, bounded reads `<= 256 KiB` JSON / `512 KiB` board tail, max 64 workers, default `2.0s` interval via `AGYIS_FLEET_WATCH_INTERVAL`) and posts changed rollups to `POST /api/board/activity` (`metadata_patch: {"sub_swarm": ...}`) over the open SSH `-R` loopback tunnel (`Authorization: Bearer <fleet_token>`). Local leads/coordinators are also merged live into `/api/fleet` (`member.sub_swarm` + top-level `sub_swarms[]`).
- **Remote Local Swarm Discovery (`agyis fleet swarms <node>`)**:
  - CLI: `agyis fleet swarms <node> [--cid <cid>] [--active-only] [--limit <1..64>] [--manifest <path>] [--broker-file <path>] [--timeout 15.0] [--json]` (default `--limit 16`).
  - Route: `GET /api/crosstalk/swarms?cid=<cid>&active_only=0|1&limit=<1..64>` (`Authorization: Bearer <operator_token>`).
- **`--visible` Sidecar Creation (`POST /api/crosstalk/create`)**:
  - Ring 3 `visible` (and `auto`) dispatch calls the target host's live sidecar `POST /api/crosstalk/create` (`Authorization: Bearer <operator_token>`) with `{prompt, title, project_id, model, tags}`.
  - Enforces D6 guards + `.dirtyroom/` block (`422`) and creates a visible conversation via `CreateConversation` (`ls_connect`) or fallback `agentapi new-conversation` (`agentapi`). If no live sidecar is reachable, `dispatch.py` falls back to `visible_dispatch.py` and (under `mode="auto"`) to `headless` (`agy -p --output-format stream-json`).
- **4-Tier Animated Topology Live Map (`sidecar://agyis-harness/fleet_board/`)**:
  1. **Ring Columns**: Ring 1 (Coordinator Hub), Ring 3 (LAN Fleet), Ring 4 (Cloud Burst).
  2. **Hosts**: Per-host telemetry bars (`CPU`, `RAM`, `GPU`), transport/latency pill (`local`, `SSH -R`, `cloud`), reachability ping, and inline `Recover` action for unreachable hosts.
  3. **Lead / Member Nodes**: Progress halo, step/token counters, active shimmer strip, and compact hex-dot local swarm macro badge (`active/total`).
  4. **Nested Swarm Workers**: Expand into interactive worker pills and intra-swarm edges when focused or zoomed past LOD (`zoom >= 1.35`, range `0.6..2.2`), with replay scrubbing (`even`/`real` pace) and typed pulse edges (`fleet_wake`, `crosstalk`, `waiting_on`, `intra_swarm`, `broadcast`).
- **Real-Time SSE Stream (`GET /api/events`)**:
  - Pure-stdlib `BoardEventHub` (`text/event-stream; charset=utf-8`, `Cache-Control: no-store`, `X-Accel-Buffering: no`, max `32` concurrent clients -> `503` at capacity, `25s` `: keepalive` heartbeats; requires `X-Sidecar-Token` / `?token=` when `ui_token` is set).
  - Emits `event: hello` on connect and `event: tick` (`id`, `version`, `fleet_id`, `etag`, `head_seq`, `kind`, `ts`) on posts, activity/sub-swarm pushes, and `/api/action` mutations; UI falls back seamlessly to ETag polling if disconnected.
- **Inspector Direct Steer (`POST /api/action`)**:
  - UI-authenticated endpoint (`X-Sidecar-Token` / `?token=`, fail-closed in ephemeral or bearer-active mode) supporting `action`: `"kill" | "land" | "recover" | "steer"`.
  - Steer payload: `{"action": "steer", "fleet_id": "<id>", "node_alias": "node-a", "target_cid": "<cid>", "member_name": "<name>", "message": "<text>", "title": "<opt>", "dry_run": false}`.
  - Resolves `node_alias` and `target_cid` from fleet members, nested swarm workers, or `coordinator_cid`; routes local targets through `handle_crosstalk_send` and remote targets through `send_to_remote_conversation` (`intent: "ui_steer"`), enforcing D6 guards + `.dirtyroom/` blocking (`422`) and publishing an `action:steer` SSE tick.

## 7. `fleet_*` MCP Tool Parameter Summary (`agyis-harness_agyis`)

- `fleet_init_session`: `{title?, fleet_id?, coordinator_cid?, workspace_root?, resume?: true}` -> `{fleet_id, resumed, open_board, fleet_ledger_path}`
- `fleet_plan`: `{fleet_id?, plan?, goal?: {title, line}, tasks?: {...}, threads?: [...]}` -> atomic `plan.json` + regenerated `FLEET_LEDGER.md`
- `fleet_add`: `{fleet_id?, name, brief, node?: "local", role?: "worker"|"verifier"|"monitor"|"lead"|"coordinator", nested_swarm?: false, transport?: "headless_stream"|"visible"|"cloud"|"cloud_4b"|"local", workspace?: "inherit"|"share", provision?: bool, from_origin?: false, n?: 1..16, tasks?: [...], channels?: [...], model?, effort?: "xhigh"|"high"|"medium"|"low", cloud?: false, max_tokens?: >=1000, force?: false}`
  - **`role`**: defaults to `"worker"`; setting `role="lead"` automatically implies `nested_swarm=true`.
  - **`nested_swarm`**: defaults to `false`; when `true` (or `role="lead"`), prefixes Turn 1 with `/swarm `, sets `metadata.nested_swarm=true`, and starts `subswarm_watcher` over `-R` for `headless_stream` workers.
  - **`provision`**: optional boolean; defaults to `true` when `workspace="share"`, `false` otherwise. When `true` with `workspace="share"`, the local coordinator runs `provision_remote_worktree` to push `HEAD` (or fetch `origin` if `from_origin=true`) into `.worktrees/fleet-<fleet_id>-<worker>`; pass `provision=false` (CLI `--no-provision`) to skip automatic worktree provisioning.
  - CLI twin `agyis fleet add <name>` supports matching `--role`, `--nested-swarm`, `--provision`/`--no-provision`, `--launch`/`--no-launch` (default `True`), `--wait`, `--from-origin`, `--workspace {inherit,share,branch}`, `--workspace-path`, `--branch`, `--host-label`, and repeatable `--channel`.
- `fleet_post`: `{fleet_id?, text, agent?: "coordinator", channel?: "main", kind?: "brief"|"post"|"done"|"stall"|"control"|"screenshot"|"error"|"system"}` -> `{seq, wake_targets}`
- `fleet_read`: `{fleet_id?, since?: 0, seqs?, channel?, limit?: 50, status?: false}` -> paginated messages or compact status table
- `fleet_status`: `{fleet_id?, refresh_nodes?: false, include_cloud?: false}` -> roster, hardware telemetry, quota gate, active handles, `open_board`
- `fleet_land`: `{fleet_id?, worker, run_certify?: false, repo_root?, tarball?, pr_or_artifact?, remote?: "origin", base_branch?, keep_worktree?: false, skip_fetch?: false}` -> Gate 2 verdict, ledger path, GPG merge command
- `fleet_kill`: `{fleet_id?, name, force?: false, reason?, cleanup_worktree?: true}` -> teardown status & worktree cleanup summary
