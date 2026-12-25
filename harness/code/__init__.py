# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Pure-stdlib SQLite + FTS5 Local Code Intelligence & Opt-In Hash Slice/Patch Package (`agyis code`).
"""

from __future__ import annotations

from harness.code.index import (
    SCHEMA_VERSION,
    SKIP_DIRS,
    default_db_path,
    discover_indexable_files,
    is_code_test_file,
    open_code_index,
    rebuild_index,
    refresh_index,
)
from harness.code.lsp_bridge import LSP_SERVERS_BY_LANG, find_lsp_server, probe_lsp_diagnostics
from harness.code.parsers import (
    ImportRecord,
    LANG_BY_EXT,
    ParsedFile,
    SymbolRecord,
    detect_language,
    is_supported_file,
    parse_file,
    parse_source,
)
from harness.code.queries import (
    query_impacted,
    query_outline,
    query_refs,
    query_symbol,
)
from harness.code.slice_patch import (
    format_slice_text,
    line_hash,
    patch_file,
    slice_file,
)

__all__ = [
    "ImportRecord",
    "LANG_BY_EXT",
    "LSP_SERVERS_BY_LANG",
    "ParsedFile",
    "SCHEMA_VERSION",
    "SKIP_DIRS",
    "SymbolRecord",
    "default_db_path",
    "detect_language",
    "discover_indexable_files",
    "find_lsp_server",
    "format_slice_text",
    "is_code_test_file",
    "is_supported_file",
    "line_hash",
    "open_code_index",
    "parse_file",
    "parse_source",
    "patch_file",
    "probe_lsp_diagnostics",
    "query_impacted",
    "query_outline",
    "query_refs",
    "query_symbol",
    "rebuild_index",
    "refresh_index",
    "slice_file",
]
