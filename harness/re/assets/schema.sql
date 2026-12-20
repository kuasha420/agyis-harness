CREATE TABLE IF NOT EXISTS binaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    sha256 TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    architecture TEXT,
    format TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS functions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    binary_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    address INTEGER NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    signature TEXT,
    is_exported INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY(binary_id) REFERENCES binaries(id)
);

CREATE TABLE IF NOT EXISTS strings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    binary_id INTEGER NOT NULL,
    value TEXT NOT NULL,
    address INTEGER,
    length INTEGER NOT NULL DEFAULT 0,
    encoding TEXT DEFAULT 'utf-8',
    FOREIGN KEY(binary_id) REFERENCES binaries(id)
);

CREATE TABLE IF NOT EXISTS rtti_classes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    binary_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    vtable_address INTEGER,
    base_classes TEXT,
    FOREIGN KEY(binary_id) REFERENCES binaries(id)
);

CREATE TABLE IF NOT EXISTS packets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pcap_name TEXT NOT NULL,
    frame_number INTEGER NOT NULL,
    timestamp REAL,
    proto TEXT,
    src_ip TEXT,
    dst_ip TEXT,
    src_port INTEGER,
    dst_port INTEGER,
    payload_len INTEGER,
    summary TEXT,
    binary_id INTEGER,
    run_id INTEGER,
    FOREIGN KEY(binary_id) REFERENCES binaries(id),
    FOREIGN KEY(run_id) REFERENCES runs(id)
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    command TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    exit_code INTEGER,
    log_path TEXT,
    binary_id INTEGER,
    FOREIGN KEY(binary_id) REFERENCES binaries(id)
);

CREATE INDEX IF NOT EXISTS idx_functions_name ON functions(name);
CREATE INDEX IF NOT EXISTS idx_functions_address ON functions(address);
CREATE INDEX IF NOT EXISTS idx_strings_value ON strings(value);
CREATE INDEX IF NOT EXISTS idx_strings_address ON strings(address);
CREATE INDEX IF NOT EXISTS idx_rtti_name ON rtti_classes(name);
CREATE INDEX IF NOT EXISTS idx_packets_pcap ON packets(pcap_name);
CREATE INDEX IF NOT EXISTS idx_packets_binary ON packets(binary_id);
CREATE INDEX IF NOT EXISTS idx_packets_run ON packets(run_id);

-- ============================================================================
-- Agyis Regent RE Knowledge Overlay & Cross-Reference Schema v2 (ADR-028)
-- Strictly quarantined inside .gitignore'd .dirtyroom/symbols/dirtyroom.db
-- ============================================================================

CREATE TABLE IF NOT EXISTS xrefs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    binary_id INTEGER NOT NULL,
    from_addr INTEGER NOT NULL,
    to_addr INTEGER NOT NULL,
    xref_type TEXT NOT NULL DEFAULT 'unknown',
    FOREIGN KEY(binary_id) REFERENCES binaries(id),
    UNIQUE(binary_id, from_addr, to_addr, xref_type)
);

CREATE TABLE IF NOT EXISTS annotations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    binary_name TEXT NOT NULL,
    va INTEGER NOT NULL,
    symbol_name TEXT,
    signature TEXT,
    summary TEXT,
    confidence TEXT NOT NULL DEFAULT 'inferred'
        CHECK(confidence IN ('inferred', 'derived', 'observed', 'verified')),
    evidence_ref TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE(binary_name, va)
);

CREATE TABLE IF NOT EXISTS structs (
    name TEXT PRIMARY KEY,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    notes TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS struct_fields (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    struct_name TEXT NOT NULL,
    offset INTEGER NOT NULL,
    field_name TEXT NOT NULL,
    field_type TEXT NOT NULL,
    verified_by TEXT,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(struct_name) REFERENCES structs(name) ON DELETE CASCADE,
    UNIQUE(struct_name, offset)
);

CREATE TABLE IF NOT EXISTS unknowns (
    id TEXT PRIMARY KEY,
    binary_name TEXT NOT NULL,
    va INTEGER,
    question TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK(status IN ('open', 'investigating', 'blocked', 'contradicted', 'resolved')),
    resolution TEXT,
    evidence_ref TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS working_set (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    binary_name TEXT NOT NULL,
    va INTEGER NOT NULL,
    tool TEXT NOT NULL,
    cache_path TEXT,
    summary TEXT,
    step_idx INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    UNIQUE(session_id, binary_name, va, tool)
);

CREATE INDEX IF NOT EXISTS idx_xrefs_to_addr ON xrefs(binary_id, to_addr);
CREATE INDEX IF NOT EXISTS idx_xrefs_from_addr ON xrefs(binary_id, from_addr);
CREATE INDEX IF NOT EXISTS idx_annotations_bin_va ON annotations(binary_name, va);
CREATE INDEX IF NOT EXISTS idx_annotations_symbol ON annotations(symbol_name);
CREATE INDEX IF NOT EXISTS idx_struct_fields_name ON struct_fields(struct_name, offset);
CREATE INDEX IF NOT EXISTS idx_unknowns_status ON unknowns(status, binary_name);
CREATE INDEX IF NOT EXISTS idx_working_set_session ON working_set(session_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_working_set_va ON working_set(binary_name, va);
