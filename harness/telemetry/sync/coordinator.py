# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Telemetry synchronization coordinator (ADR-030).
"""

from __future__ import annotations

import inspect
from pathlib import Path
import sqlite3
import sys
from typing import Any, Callable, Dict, Optional, Union

from harness.telemetry import config
from harness.telemetry.config import resolve_db_path
from harness.telemetry.db import get_db_connection
from harness.telemetry.schema import ensure_sync_columns
from harness.telemetry.sync.constants import PENDING_PUSH_WHERE_SQL
from harness.telemetry.sync.pull import pull_remote_sessions as _pull_remote_sessions
from harness.telemetry.sync.push import push_local_sessions as _push_local_sessions


def sync_telemetry(
    direction: str = "both",
    interactive: bool = False,
    review: bool = False,
    endpoint: Optional[str] = None,
    token: Optional[str] = None,
    db_path: Optional[Union[str, Path]] = None,
    workspace_root: Optional[Union[str, Path]] = None,
    limit: Optional[int] = None,
    dry_run: bool = False,
    on_progress: Optional[Callable[[int, int, Dict[str, Any]], None]] = None,
    input_stream: Optional[Any] = None,
    output_stream: Optional[Any] = None,
    all_developers: bool = False,
    include_self: bool = False,
    developer: Optional[str] = None,
    since: Optional[str] = None,
    retry_backoff: Optional[float] = None,
    machine: Optional[str] = None,
    batch_limit: Optional[int] = None,
    backfill: bool = False,
) -> Dict[str, Any]:
    """Coordinates bi-directional sync (push then pull), push-only, or pull-only.

    Parameters:
        direction: 'both', 'push', or 'pull'
        interactive: If True and direction includes push, prompts for user confirmation before pushing.
        review: If True, prompts for interactive selection of sessions to push.
        endpoint: Telemetry hub URL (default from config/env)
        token: Authentication bearer token (default from credentials/env)
        db_path: Path to local SQLite telemetry database
        workspace_root: Workspace root for config and path anonymization
        limit: Max sessions to push
        dry_run: If True, simulates push without sending or updating DB
        on_progress: Optional progress callback for batch push and pull progress
        input_stream: Optional input stream for interactive review
        output_stream: Optional output stream for interactive review
        all_developers: If True, bypasses anti-echo filter when pulling
        include_self: Include own remote sessions from other machines when pulling
        developer: Optional developer username to filter pulled telemetry
        since: Optional ISO timestamp watermark to pull from
        retry_backoff: Optional sleep duration in seconds between network retries
        machine: Optional origin_machine filter when pulling
        batch_limit: Optional page size limit when pulling
    """
    if direction not in ("both", "push", "pull"):
        raise ValueError(f"Invalid sync direction: '{direction}'. Must be 'both', 'push', or 'pull'.")

    push_result = None
    pull_result = None

    if direction in ("both", "push"):
        if interactive and not dry_run:
            db_file = resolve_db_path(db_path, must_exist=False)
            pending_count = 0
            if db_file.exists():
                conn = get_db_connection(db_file)
                try:
                    ensure_sync_columns(conn)
                    cur = conn.cursor()
                    where_sql = (
                        "(origin_developer = 'local' OR origin_developer IS NULL)"
                        if backfill
                        else PENDING_PUSH_WHERE_SQL
                    )
                    cur.execute(
                        f"SELECT COUNT(*) FROM sessions WHERE {where_sql}"
                    )
                    row = cur.fetchone()
                    pending_count = row[0] if row else 0
                finally:
                    conn.close()

            resolved_endpoint = endpoint or config.get_sync_endpoint(workspace_root=workspace_root)
            print(f"Pending local sessions to push: {pending_count} -> {resolved_endpoint}")
            prompt_res = input(f"Proceed to push {pending_count} session(s)? [y/N]: ").strip().lower()
            if prompt_res not in ("y", "yes"):
                return {
                    "status": "aborted",
                    "direction": direction,
                    "reason": "user_cancelled",
                    "push": None,
                    "pull": None,
                }

        sync_pkg = sys.modules.get("harness.telemetry.sync")
        push_fn = getattr(sync_pkg, "push_local_sessions", _push_local_sessions)

        push_kwargs: Dict[str, Any] = {
            "endpoint": endpoint,
            "token": token,
            "db_path": db_path,
            "workspace_root": workspace_root,
            "limit": limit,
            "dry_run": dry_run,
            "on_progress": on_progress,
            "review": review,
            "input_stream": input_stream,
            "output_stream": output_stream,
            "retry_backoff": retry_backoff,
        }
        if backfill:
            try:
                push_params = inspect.signature(push_fn).parameters
            except (TypeError, ValueError):
                push_params = {}
            push_accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in push_params.values())
            if "backfill" in push_params or push_accepts_var_kw:
                push_kwargs["backfill"] = True

        push_result = push_fn(**push_kwargs)

        if push_result and push_result.get("status") == "aborted":
            return {
                "status": "aborted",
                "direction": direction,
                "reason": push_result.get("reason", "user_cancelled"),
                "push": push_result,
                "pull": None,
            }

    if direction in ("both", "pull"):
        sync_pkg = sys.modules.get("harness.telemetry.sync")
        pull_fn = getattr(sync_pkg, "pull_remote_sessions", _pull_remote_sessions)

        pull_kwargs: Dict[str, Any] = {
            "endpoint": endpoint,
            "token": token,
            "db_path": db_path,
            "since": since,
            "all_developers": all_developers,
            "include_self": include_self,
            "developer": developer,
            "dry_run": dry_run,
            "retry_backoff": retry_backoff,
        }
        try:
            sig_params = inspect.signature(pull_fn).parameters
        except (TypeError, ValueError):
            sig_params = {}
        accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values())
        if "on_progress" in sig_params or accepts_var_kw:
            pull_kwargs["on_progress"] = on_progress
        if machine is not None and ("machine" in sig_params or accepts_var_kw):
            pull_kwargs["machine"] = machine
        if batch_limit is not None and ("batch_limit" in sig_params or accepts_var_kw):
            pull_kwargs["batch_limit"] = batch_limit

        pull_result = pull_fn(**pull_kwargs)

    return {
        "status": "success" if not dry_run else "dry_run",
        "direction": direction,
        "push": push_result,
        "pull": pull_result,
    }
