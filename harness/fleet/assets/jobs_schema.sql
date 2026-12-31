-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2026 Arafat Zahan (@kuasha420)
-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

-- Persistent WAL Job Ledger for Ring 3 Local Fleet & Ring 4 Cloud Remote Agents (v2.2)

CREATE TABLE IF NOT EXISTS fleet_jobs (
    job_id TEXT PRIMARY KEY,
    parent_group_id TEXT,
    ring TEXT NOT NULL,
    target TEXT NOT NULL,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    prompt_summary TEXT NOT NULL DEFAULT '',
    branch_or_pr TEXT,
    environment_id TEXT,
    token_budget INTEGER,
    tokens_used INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    result_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_fleet_jobs_group
    ON fleet_jobs (parent_group_id);

CREATE INDEX IF NOT EXISTS idx_fleet_jobs_status
    ON fleet_jobs (status);

CREATE INDEX IF NOT EXISTS idx_fleet_jobs_ring
    ON fleet_jobs (ring);

CREATE INDEX IF NOT EXISTS idx_fleet_jobs_updated
    ON fleet_jobs (updated_at DESC);
