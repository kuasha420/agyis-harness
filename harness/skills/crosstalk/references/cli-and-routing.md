<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Crosstalk Extended CLI Recipes & Transport Notes

Extended command examples and transport details supporting `/crosstalk`. For wire schemas and ConnectRPC contracts, see `references/protocol-and-transports.md`.

## 1. Extended CLI Palette
```bash
# Discover & inspect across Desktop + CLI
agyis crosstalk status --json
agyis crosstalk list --project <slug> --surface all --limit 15
agyis crosstalk search "<query>" --include-archived --json
agyis crosstalk inspect <conversation_id> --steps 20

# Render Generative UI widget or CLI fallback
agyis crosstalk widget --kind preflight --title "Handoff" --from-project repo-a --to-project repo-b
agyis crosstalk widget --kind constellation --artifact-dir <artifactDir> --write

# Preflight -> confirm -> dispatch handoff / succession
agyis crosstalk handoff --new --title "Continue milestone" --summary "..." --task "..." --dry-run --json
agyis crosstalk handoff --to <repo> --source-visibility private --target-visibility oss --summary "..." --task "..." --send

# Mid-flight steer & soft archive hygiene
agyis crosstalk send <conversation_id> "Updated schema contract in PR #42" --dry-run
agyis crosstalk archive <conversation_id> [--unarchive]
```

## 2. Transport & Discovery Mechanics
- **Read-Only SQLite + Live RPC**: `list` / `search` query `conversation_summaries.db` read-only (`?mode=ro` + `PRAGMA query_only = ON`, `conversations_fts` FTS5) across both `antigravity` and `antigravity-cli`, merged with `ConversationService.ListConversations`. `inspect` reads `transcript.jsonl` tail and selectively hydrates only `truncated_fields` rows from `transcript_full.jsonl`.
- **Sandbox Awareness**: If loopback HTTP returns `sandbox_blocked` (HTTP 403 / `Port ... not allowed for HTTP`), fall back cleanly to local SQLite discovery and `agy --conversation <id>` hints without retry loops.
- **Steer Priority (`send`)**: Priority 1 is `agentapi` (`language_server agentapi send-message` injecting `CORTEX_STEP_TYPE_SYSTEM_MESSAGE` with `renderInfo.title`); Priority 2 falls back to `exa.language_server_pb.LanguageServerService/SendUserCascadeMessage` (`CORTEX_STEP_TYPE_USER_INPUT`) when LS credentials exist.
- **Shared Transport (`v2.40.0`)**: `ConversationService` and `LanguageServerService` Connect HTTP+JSON helpers live in `harness/utils/conversation_api.py` (re-exported by `harness/crosstalk/crosstalk_db.py`) and fail open offline or on sandbox refusal.
