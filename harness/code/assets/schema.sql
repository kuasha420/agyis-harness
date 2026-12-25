-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2026 Arafat Zahan (@kuasha420)
-- Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
-- Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

-- ============================================================================
-- Agyis Code Index Schema v1 (Lazy SQLite + FTS5 Local Code Intelligence)
-- Stored lazily on-demand in <workspace>/.agyis/code_index.db
-- ============================================================================

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    lang TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    size_bytes INTEGER NOT NULL,
    line_count INTEGER NOT NULL,
    sha256 TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS symbols (
    id INTEGER PRIMARY KEY,
    file_path TEXT NOT NULL REFERENCES files(path) ON DELETE CASCADE,
    name TEXT NOT NULL,
    qualified_name TEXT NOT NULL,
    kind TEXT NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    signature TEXT NOT NULL DEFAULT '',
    doc_summary TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS imports (
    id INTEGER PRIMARY KEY,
    file_path TEXT NOT NULL REFERENCES files(path) ON DELETE CASCADE,
    imported_module TEXT NOT NULL,
    imported_name TEXT NOT NULL DEFAULT '',
    line_no INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS test_map (
    source_path TEXT NOT NULL,
    test_path TEXT NOT NULL,
    relation TEXT NOT NULL,
    PRIMARY KEY(source_path, test_path)
);

CREATE VIRTUAL TABLE IF NOT EXISTS symbols_fts USING fts5(
    name,
    qualified_name,
    signature,
    file_path,
    content='symbols',
    content_rowid='id',
    tokenize='unicode61'
);

CREATE TRIGGER IF NOT EXISTS symbols_ai AFTER INSERT ON symbols BEGIN
    INSERT INTO symbols_fts(rowid, name, qualified_name, signature, file_path)
    VALUES (new.id, new.name, new.qualified_name, new.signature, new.file_path);
END;

CREATE TRIGGER IF NOT EXISTS symbols_ad AFTER DELETE ON symbols BEGIN
    INSERT INTO symbols_fts(symbols_fts, rowid, name, qualified_name, signature, file_path)
    VALUES ('delete', old.id, old.name, old.qualified_name, old.signature, old.file_path);
END;

CREATE TRIGGER IF NOT EXISTS symbols_au AFTER UPDATE ON symbols BEGIN
    INSERT INTO symbols_fts(symbols_fts, rowid, name, qualified_name, signature, file_path)
    VALUES ('delete', old.id, old.name, old.qualified_name, old.signature, old.file_path);
    INSERT INTO symbols_fts(rowid, name, qualified_name, signature, file_path)
    VALUES (new.id, new.name, new.qualified_name, new.signature, new.file_path);
END;

CREATE INDEX IF NOT EXISTS idx_symbols_file_path ON symbols(file_path, start_line);
CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbols(name);
CREATE INDEX IF NOT EXISTS idx_symbols_name_nocase ON symbols(name COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_symbols_qualified_name ON symbols(qualified_name);
CREATE INDEX IF NOT EXISTS idx_symbols_qname_nocase ON symbols(qualified_name COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_imports_file_path ON imports(file_path);
CREATE INDEX IF NOT EXISTS idx_imports_module ON imports(imported_module);
CREATE INDEX IF NOT EXISTS idx_test_map_source ON test_map(source_path);
CREATE INDEX IF NOT EXISTS idx_test_map_test ON test_map(test_path);
