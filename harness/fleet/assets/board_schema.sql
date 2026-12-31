-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2026 Arafat Zahan (@kuasha420)
-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

-- Persistent WAL Fleet Board Schema for Multi-Device /fleet Orchestration (v2.2)

CREATE TABLE IF NOT EXISTS fleets (
    fleet_id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    coordinator_cid TEXT NOT NULL DEFAULT '',
    repo_root TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
);

CREATE TABLE IF NOT EXISTS fleet_channels (
    fleet_id TEXT NOT NULL,
    name TEXT NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    creator TEXT NOT NULL DEFAULT 'coordinator',
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    PRIMARY KEY (fleet_id, name),
    FOREIGN KEY (fleet_id) REFERENCES fleets (fleet_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS fleet_members (
    fleet_id TEXT NOT NULL,
    name TEXT NOT NULL,
    node_alias TEXT NOT NULL DEFAULT '',
    host_label TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'worker',
    transport TEXT NOT NULL DEFAULT 'headless_stream',
    workspace_mode TEXT NOT NULL DEFAULT 'inherit',
    workspace_path TEXT NOT NULL DEFAULT '',
    branch_name TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    requested_model TEXT NOT NULL DEFAULT '',
    effective_model TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'waiting',
    local INTEGER NOT NULL DEFAULT 0,
    conversation_id TEXT NOT NULL DEFAULT '',
    activity TEXT NOT NULL DEFAULT '',
    steps INTEGER NOT NULL DEFAULT 0,
    tokens_used INTEGER NOT NULL DEFAULT 0,
    last_read_seq INTEGER NOT NULL DEFAULT 0,
    last_post_seq INTEGER NOT NULL DEFAULT 0,
    last_seen TEXT NOT NULL DEFAULT '',
    channels_json TEXT NOT NULL DEFAULT '[]',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (fleet_id, name),
    FOREIGN KEY (fleet_id) REFERENCES fleets (fleet_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS fleet_messages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    fleet_id TEXT NOT NULL,
    agent TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT 'main',
    kind TEXT NOT NULL DEFAULT 'post',
    text TEXT NOT NULL,
    mentions_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    delivered_at TEXT NOT NULL DEFAULT '',
    relay_latency_ms REAL,
    FOREIGN KEY (fleet_id) REFERENCES fleets (fleet_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS fleet_plans (
    fleet_id TEXT PRIMARY KEY,
    plan_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    FOREIGN KEY (fleet_id) REFERENCES fleets (fleet_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS fleet_harvests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fleet_id TEXT NOT NULL,
    worker_name TEXT NOT NULL,
    branch_name TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    gate2_verdict TEXT NOT NULL DEFAULT '',
    ledger_path TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (fleet_id) REFERENCES fleets (fleet_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_fleet_messages_fleet_seq
    ON fleet_messages (fleet_id, seq);

CREATE INDEX IF NOT EXISTS idx_fleet_messages_fleet_channel_seq
    ON fleet_messages (fleet_id, channel, seq);

CREATE INDEX IF NOT EXISTS idx_fleet_members_fleet_state
    ON fleet_members (fleet_id, state);

CREATE INDEX IF NOT EXISTS idx_fleet_harvests_fleet_id
    ON fleet_harvests (fleet_id, id DESC);

CREATE INDEX IF NOT EXISTS idx_fleets_status_updated
    ON fleets (status, updated_at DESC);
