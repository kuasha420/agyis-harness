#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
PSL Harness for Google Antigravity™
Transcript & Telemetry Harvester

Extracts developer telemetry from:
~/.gemini/antigravity/brain/*/transcript.jsonl
into structured SQLite (data/telemetry.db).

Populates:
- sessions
- steps
- tool_calls
- user_interventions
"""

from __future__ import annotations

import argparse
from datetime import datetime
import glob
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import Any, Dict, List, Optional, Tuple


from harness.telemetry.db import get_db_connection
from harness.telemetry.extract_runner import (
    backfill_tool_volumes as _portable_backfill_tool_volumes,
    run_jsonl_extract,
)
from harness.telemetry.extractor import (
    SCHEMA_SQL,
    calculate_duration,
    classify_command,
    classify_intervention,
    ensure_sync_columns,
    ensure_telemetry_schema,
    ensure_volume_columns,
    extract_session,
    parse_iso_ts,
    upsert_session_telemetry,
)


def extract_and_store(paths: List[Path], db_path: Path) -> int:
    """Ingests transcript JSONLs and conversation SQLite DBs into db_path."""
    from pipeline.harvest_conversations import harvest_conversation_db

    conn = get_db_connection(db_path, row_factory=False)
    ensure_telemetry_schema(conn)
    conn.close()

    stored = 0
    for p in paths:
        if p.suffix == ".db":
            res = harvest_conversation_db(p, db_path)
            if res.get("status") == "harvested":
                stored += 1
        elif p.suffix == ".jsonl":
            res = extract_session(p)
            if not res:
                continue
            session_row, step_rows, tool_rows, interv_rows = res
            conn = get_db_connection(db_path, row_factory=False)
            try:
                upsert_session_telemetry(conn, session_row, step_rows, tool_rows, interv_rows)
                stored += 1
            finally:
                conn.close()
    return stored


def backfill_tool_volumes(db_path: Path, verbose: bool = True) -> Dict[str, int]:
    """Backfills volume metrics for existing rows in tool_calls, including `.db` conversation sources."""
    from pipeline.harvest_conversations import extract_conversation_db

    return _portable_backfill_tool_volumes(
        db_path,
        verbose=verbose,
        extra_extractor=extract_conversation_db,
    )


def main(argv: Optional[List[str]] = None) -> None:
    from harness.telemetry.config import resolve_db_path

    parser = argparse.ArgumentParser(description="Harvest Antigravity transcripts into SQLite.")
    parser.add_argument("--db", default=str(resolve_db_path(must_exist=False)), help="Path to SQLite database")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of sessions processed")
    parser.add_argument("--reset", action="store_true", help="Reset/rebuild database tables")
    parser.add_argument("--backfill-volumes", action="store_true", help="Backfill character volume metrics on existing database")
    parser.add_argument(
        "--conv-dir",
        default=None,
        help="Path to conversations directory containing .db files (default: IDE and CLI dirs)",
    )
    args = parser.parse_args(argv)

    db_path = Path(args.db)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    if args.backfill_volumes:
        backfill_tool_volumes(db_path, verbose=True)
        return

    t0 = time.time()
    run_jsonl_extract(
        db_path,
        limit=args.limit,
        reset=args.reset,
        backfill_volumes=False,
        verbose=True,
    )

    from pipeline.harvest_conversations import get_default_conversation_dirs, harvest_all_conversations
    conv_dirs = [Path(args.conv_dir)] if getattr(args, "conv_dir", None) else get_default_conversation_dirs()
    existing_conv_dirs = [d for d in conv_dirs if d.exists() and d.is_dir()]
    if existing_conv_dirs:
        print(f"[*] Harvesting conversation DBs from {', '.join(str(d) for d in existing_conv_dirs)}...")
        conv_cnt = harvest_all_conversations(existing_conv_dirs, db_path)
        print(f"[✓] Harvested {conv_cnt} conversation databases into {db_path}")

    dt = time.time() - t0
    print("=" * 70)
    print(" 🚀 HARVEST COMPLETE")
    print("=" * 70)
    print(f"Database:             {db_path}")
    print(f"Ingestion Duration:   {dt:.2f}s")
    print("=" * 70)


if __name__ == "__main__":
    main()
