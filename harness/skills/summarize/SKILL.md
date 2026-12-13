---
name: summarize
description: >-
  Ranged streaming checkpoint and step summarizer (/summarize). Use when summarizing
  specific checkpoints, step ranges (start..end), or compacted sessions from SQLite,
  .pb, or transcript.jsonl with selective transcript_full.jsonl hydration, secret/path
  redaction, and surface-adaptive Desktop (<agent-embed> + pills) or CLI output.
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2026 Arafat Zahan (@kuasha420) -->
<!-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL) -->
<!-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework) -->

# Ranged Streaming Checkpoint Summarizer (`/summarize`)

`/summarize` (`agyis summarize`) produces bounded, streaming summaries of Antigravity conversations across **checkpoint epochs** (`--checkpoint N|latest|all`) and **step ranges** (`--range start..end`) without loading large histories into memory.

## Table of Contents
1. [When to Trigger](#1-when-to-trigger)
2. [Streaming & Selective Hydration Pipeline](#2-streaming--selective-hydration-pipeline)
3. [Ranged CLI Usage & Formats](#3-ranged-cli-usage--formats)
4. [Tiered Native UX & Surface Adaptation](#4-tiered-native-ux--surface-adaptation)
5. [Redaction & Cleanroom Hygiene](#5-redaction--cleanroom-hygiene)

---

## 1. When to Trigger

Invoke `/summarize` when:
- Reviewing what happened before or after a native compaction boundary (`CHECKPOINT`, `step_type = 23`).
- Inspecting a targeted slice of a long trajectory (`--range 40..120` or `--checkpoint 1`) before handoff or debugging.
- Catching up on another Desktop or CLI conversation (`--cid <conversation_id>`) without re-reading raw transcripts.

---

## 2. Streaming & Selective Hydration Pipeline

`harness.trajectory.checkpoint_summarizer` streams conversation records with bounded memory:
- **SQLite Read-Only (`?mode=ro` + `PRAGMA query_only = ON`)**: Queries `conversation_summaries.db` for metadata and streams `<cid>.db` `steps` in batches using `harness.trajectory.sqlite_step_parser`.
- **Transcript Streaming + Selective Hydration**: Streams `transcript.jsonl` line-by-line within the requested range/checkpoint and opens `transcript_full.jsonl` **only** for in-range rows with non-empty `truncated_fields`, stopping as soon as all matching indices are hydrated.
- **Protobuf Fallback**: Extracts compaction prose and token metadata from `<cid>.pb` when neither transcript nor SQLite `steps` are present.

---

## 3. Ranged CLI Usage & Formats

```bash
# Summarize all checkpoints for a conversation (default: summary, max 4000 chars)
agyis summarize --cid <conversation_id>

# Summarize a specific checkpoint epoch (0-indexed) or only the latest epoch
agyis summarize --cid <conversation_id> --checkpoint 1
agyis summarize --cid <conversation_id> --checkpoint latest

# Summarize an exact step range in timeline or brief mode
agyis summarize --cid <conversation_id> --range 25..80 --format timeline --max-chars 2500
agyis summarize --cid <conversation_id> --format brief --json

# Redact secrets, tokens, and workspace/home paths before sharing
agyis summarize --cid <conversation_id> --redact
```

| Flag | Values / Default | Purpose |
| :--- | :--- | :--- |
| `--cid` | `<id>` or path (default: active/latest) | Target conversation ID, `.db`, `.jsonl`, or `.pb` |
| `--checkpoint` | `all` (default), `latest`, `0..N` | Select one checkpoint epoch or roll up all |
| `--range` | `start..end`, `start..`, `..end`, `N` | Filter steps by inclusive index bounds |
| `--format` | `summary` (default), `timeline`, `brief` | Output density and structure |
| `--max-chars` | `4000` (min `80`) | Hard character ceiling with explicit truncation notice |
| `--redact` | flag | Scrub secrets, credentials, and host paths |
| `--json` | flag | Emit structured JSON (`checkpoints`, `timeline`, `summary_text`) |

---

## 4. Tiered Native UX & Surface Adaptation

`agyis summarize` adapts output to the active runtime surface (`--surface {auto,desktop,cli}`):

- **Desktop App (`--surface desktop`)**:
  - Inline references use clickable `[Title](conversation://<cid>)` deep-link pills.
  - Passing `--widget --artifact-dir <artifactDir>` renders a compact monochrome `<agent-embed>` card (`<= 450px` height) backed by `harness.ux` and outputs the `<agent-embed src="file://...">` tag plus `conversation://<cid>` pill strip.
- **Headless / Terminal CLI (`--surface cli`)**:
  - Suppresses `<agent-embed>` HTML and raw `conversation://` noise.
  - Prints crisp plain-Unicode summary sections alongside `agy --conversation <id>` jump hints.

```bash
# Desktop widget card + conversation:// pill
agyis summarize --cid <conversation_id> --widget --surface desktop --artifact-dir <artifact_dir>

# Headless terminal plain-Unicode fallback
agyis summarize --cid <conversation_id> --widget --surface cli
```

---

## 5. Redaction & Cleanroom Hygiene

- Pass `--redact` whenever summaries cross threads, repositories, or external reports.
- Redaction reuses `harness.telemetry.redaction` to scrub API keys, Bearer/CSRF tokens, private keys, home directories (`[USER_HOME]`), workspace roots (`[WORKSPACE_ROOT]`), `.env` references, and `.dirtyroom/` paths, reporting exact `secrets_redacted` and `paths_anonymized` counts.
- **Live RPC Enrichment (`v2.40.0`)**: When Language Server credentials are active (without isolated test overrides), `summarize_conversation()` optionally enriches `title`, `run_state`, `tags`, and `parent_conversation_id` via `harness/utils/conversation_api.py` (`get_live_conversation_metadata`), failing open offline or on sandbox refusal.
