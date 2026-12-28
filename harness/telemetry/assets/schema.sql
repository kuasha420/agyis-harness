CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    start_time TEXT,
    end_time TEXT,
    duration_seconds REAL,
    total_steps INTEGER,
    model TEXT,
    workspace_path TEXT,
    workspace_slug TEXT,
    transcript_path TEXT,
    file_size_bytes INTEGER,
    has_errors INTEGER,
    tool_call_count INTEGER,
    tool_error_count INTEGER,
    intervention_count INTEGER,
    quota_429_count INTEGER DEFAULT 0,
    origin_developer TEXT DEFAULT 'local',
    remote_synced_at TEXT DEFAULT NULL,
    origin_machine TEXT,
    client_surface TEXT,
    source_kind TEXT,
    model_slug TEXT,
    model_display_name TEXT,
    max_context_tokens INTEGER,
    total_input_tokens INTEGER,
    total_cache_read_tokens INTEGER,
    total_output_tokens INTEGER,
    total_thought_tokens INTEGER,
    peak_context_tokens INTEGER,
    server_seq INTEGER,
    local_dirty INTEGER DEFAULT 1,
    parent_conversation_id TEXT,
    is_subagent INTEGER DEFAULT 0,
    nesting_depth INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sync_watermarks (
    scope_key TEXT PRIMARY KEY,
    last_synced_at TEXT,
    last_server_seq INTEGER DEFAULT 0,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    step_index INTEGER,
    step_type TEXT,
    source TEXT,
    status TEXT,
    created_at TEXT,
    content_length INTEGER,
    content_snippet TEXT,
    has_thinking INTEGER,
    thinking_length INTEGER,
    tool_count INTEGER,
    FOREIGN KEY(session_id) REFERENCES sessions(session_id)
);

CREATE TABLE IF NOT EXISTS tool_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    step_index INTEGER,
    result_step_index INTEGER,
    tool_name TEXT,
    arguments_json TEXT,
    arguments_snippet TEXT,
    target_path TEXT,
    command_line TEXT,
    started_at TEXT,
    completed_at TEXT,
    duration_seconds REAL,
    status TEXT, -- 'SUCCESS', 'FAILED', 'ERROR'
    exit_code INTEGER,
    error_snippet TEXT,
    is_loop_candidate INTEGER DEFAULT 0,
    output_length_chars INTEGER,
    output_lines INTEGER,
    arguments_length_chars INTEGER,
    command_category TEXT,
    is_truncated INTEGER DEFAULT 0,
    canonical_args_hash TEXT DEFAULT '',
    FOREIGN KEY(session_id) REFERENCES sessions(session_id)
);

CREATE TABLE IF NOT EXISTS user_interventions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    step_index INTEGER,
    created_at TEXT,
    prompt_text TEXT,
    prompt_length INTEGER,
    preceding_tool_failed INTEGER,
    preceding_tool_name TEXT,
    preceding_error_snippet TEXT,
    intervention_type TEXT, -- 'ERROR_RECOVERY', 'STEERING', 'CONFIRMATION', 'CREDENTIALS', 'CONTINUATION', 'OPERATOR_GUIDANCE'
    FOREIGN KEY(session_id) REFERENCES sessions(session_id)
);

CREATE INDEX IF NOT EXISTS idx_steps_session ON steps(session_id);
CREATE INDEX IF NOT EXISTS idx_tools_session ON tool_calls(session_id);
CREATE INDEX IF NOT EXISTS idx_tools_name ON tool_calls(tool_name);
CREATE INDEX IF NOT EXISTS idx_tools_status ON tool_calls(status);
CREATE INDEX IF NOT EXISTS idx_tools_category ON tool_calls(command_category);
CREATE INDEX IF NOT EXISTS idx_tools_output_len ON tool_calls(output_length_chars);
CREATE INDEX IF NOT EXISTS idx_interventions_session ON user_interventions(session_id);
CREATE INDEX IF NOT EXISTS idx_interventions_type ON user_interventions(intervention_type);
CREATE INDEX IF NOT EXISTS idx_sessions_origin ON sessions(origin_developer);
CREATE INDEX IF NOT EXISTS idx_sessions_synced ON sessions(remote_synced_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_steps_uniq ON steps(session_id, step_index);
CREATE UNIQUE INDEX IF NOT EXISTS idx_interventions_uniq ON user_interventions(session_id, step_index);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tool_calls_uniq
ON tool_calls(
    session_id,
    step_index,
    tool_name,
    COALESCE(result_step_index, -1),
    COALESCE(canonical_args_hash, '')
);
