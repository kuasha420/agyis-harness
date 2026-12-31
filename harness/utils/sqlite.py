# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Pure-stdlib SQLite connection factory for Agyis Harness.

Leaf module with zero internal harness imports so hooks, trajectory readers,
RE modules, and telemetry DB helpers share consistent WAL/RO connection semantics.
"""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
from typing import Any, Dict, Union

_UNSET: Any = object()


def get_db_connection(
    db_file: Union[str, Path],
    timeout: float = 30.0,
    row_factory: bool = True,
    read_only: bool = False,
    *,
    check_same_thread: bool = True,
    isolation_level: Any = _UNSET,
    wal_mode: bool = True,
) -> sqlite3.Connection:
    """Connect to SQLite database with WAL mode (for writers) or URI ?mode=ro (for readers)."""
    path_str = str(db_file)
    connect_kwargs: Dict[str, Any] = {"timeout": timeout}
    if not check_same_thread:
        connect_kwargs["check_same_thread"] = check_same_thread
    if isolation_level is not _UNSET:
        connect_kwargs["isolation_level"] = isolation_level

    if read_only and path_str != ":memory:":
        resolved = Path(path_str).resolve()
        wal_path = Path(f"{resolved}-wal")
        try:
            has_nonempty_wal = wal_path.stat().st_size > 0
        except OSError:
            has_nonempty_wal = False
        try:
            db_stat = resolved.stat()
        except OSError:
            db_exists = False
            db_unwritable = False
        else:
            db_exists = True
            db_unwritable = (db_stat.st_mode & 0o222) == 0 or not os.access(resolved, os.W_OK)
        dir_unwritable = not os.access(resolved.parent, os.W_OK)
        is_immutable = db_exists and (db_unwritable or dir_unwritable) and not has_nonempty_wal
        query = "?mode=ro&immutable=1" if is_immutable else "?mode=ro"
        uri = f"{resolved.as_uri()}{query}"
        connect_kwargs["uri"] = True
        conn = sqlite3.connect(uri, **connect_kwargs)
        try:
            if row_factory:
                conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only = ON")
            conn.execute(f"PRAGMA busy_timeout = {int(timeout * 1000)}")
        except BaseException:
            conn.close()
            raise
        return conn

    if path_str != ":memory:":
        Path(path_str).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path_str, **connect_kwargs)
    try:
        if row_factory:
            conn.row_factory = sqlite3.Row
        if wal_mode:
            conn.execute("PRAGMA journal_mode = WAL")
        conn.execute(f"PRAGMA busy_timeout = {int(timeout * 1000)}")
        if wal_mode:
            conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA foreign_keys = ON")
    except BaseException:
        conn.close()
        raise
    return conn


def open_readonly_sqlite(
    db_file: Union[str, Path],
    timeout: float = 0.5,
    row_factory: bool = False,
) -> sqlite3.Connection:
    """Open a SQLite database in read-only URI mode with bounded timeout."""
    return get_db_connection(
        db_file,
        timeout=timeout,
        row_factory=row_factory,
        read_only=True,
    )


__all__ = [
    "get_db_connection",
    "open_readonly_sqlite",
]
