# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Telemetry synchronization CLI command (ADR-014, ADR-030).
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict

from harness.utils import theme


def _sync_watch(args: argparse.Namespace, db_path: Any) -> int:
    """Runs the foreground watch-and-sync loop."""
    from harness.telemetry.sync import watch_and_sync

    interval = getattr(args, "interval", 5.0) or 5.0
    raw_pull_iv = getattr(args, "pull_interval", None)
    pull_interval = 60.0 if raw_pull_iv is None else float(raw_pull_iv)
    no_pull = bool(getattr(args, "no_pull", False))
    endpoint = getattr(args, "remote", None)
    if not getattr(args, "json", False):
        pull_desc = "disabled" if no_pull else f"every {pull_interval}s"
        print(
            theme.badge(
                "BRAND",
                f"Starting background telemetry watch & sync daemon (interval={interval}s, cross-device pull={pull_desc})...",
            )
        )
    watch_kwargs: Dict[str, Any] = {"interval_sec": interval, "db_path": db_path, "endpoint": endpoint}
    if not no_pull:
        watch_kwargs["pull_in_watch"] = True
        watch_kwargs["pull_interval_sec"] = pull_interval
        explicit_self = bool(getattr(args, "include_self", False) or getattr(args, "pull_self", False))
        if explicit_self or not getattr(args, "developer", None):
            watch_kwargs["include_self"] = True
    if getattr(args, "developer", None):
        watch_kwargs["developer"] = args.developer
    if getattr(args, "machine", None):
        watch_kwargs["machine"] = args.machine
    res = watch_and_sync(**watch_kwargs)
    if getattr(args, "json", False):
        print(json.dumps(res, indent=2))
    else:
        print(theme.badge("PASS", f"Watch daemon stopped: {res.get('iterations', 0)} iterations, {res.get('total_sessions_pushed', 0)} sessions pushed."))
    return 0


def _ingest_single_session(session_id: str, db_path: Any) -> None:
    """Extracts and upserts a single session transcript prior to sync."""
    try:
        from harness.telemetry import config
        from harness.telemetry.db import get_db_connection
        from harness.telemetry.extractor import (
            ensure_telemetry_schema,
            extract_session,
            upsert_session_telemetry,
        )
        from harness.trajectory.transcript_reader import find_transcript_path

        t_file, _ = find_transcript_path(session_id)
        if t_file is None or not t_file.is_file():
            from pathlib import Path
            cli_brain = Path.home() / ".gemini" / "antigravity-cli" / "brain"
            if cli_brain.is_dir():
                t_file, _ = find_transcript_path(session_id, brain_dir=cli_brain)
        if t_file and t_file.is_file():
            resolved_db = config.resolve_db_path(db_path)
            conn = get_db_connection(resolved_db)
            try:
                ensure_telemetry_schema(conn)
                res = extract_session(t_file)
                if res:
                    upsert_session_telemetry(conn, *res, commit=True)
            finally:
                conn.close()
    except Exception as exc:
        sys.stderr.write(f"Warning: Session ingestion failed: {exc}\n")


def _emit_sync_error(exc: Exception, endpoint: Any) -> None:
    """Formats and prints actionable telemetry sync error diagnostics to stderr."""
    err_msg = str(exc)
    if "403" in err_msg or "Forbidden" in err_msg:
        sys.stderr.write(
            theme.badge("FAIL", "Telemetry sync authorization failed (HTTP 403: Forbidden).", stream=sys.stderr) + "\n"
            "  • Your GitHub account is not an authorized member of the configured GitHub organization.\n"
            "  • Action: Verify organization membership or contact your team administrator.\n"
        )
    elif "401" in err_msg or "Unauthorized" in err_msg or "Token verification failed" in err_msg:
        sys.stderr.write(
            theme.badge("FAIL", "Telemetry sync authentication failed (HTTP 401: Unauthorized).", stream=sys.stderr) + "\n"
            "  • The telemetry hub rejected the provided authentication credentials.\n"
            "  • Action: Run 'agyis auth login --gh' to refresh your GitHub token or verify org membership in the configured GitHub organization.\n"
        )
    elif isinstance(exc, ConnectionError) or "Failed to connect" in err_msg or "urlopen error" in err_msg:
        resolved_ep = endpoint or "configured endpoint"
        sys.stderr.write(
            theme.badge("FAIL", f"Failed to connect to telemetry hub ({resolved_ep}).", stream=sys.stderr) + "\n"
            "  • Network or DNS resolution failure.\n"
            "  • Action: Check internet connection or verify AGYIS_SYNC_ENDPOINT.\n"
        )
    elif "database is locked" in err_msg or "OperationalError" in err_msg:
        sys.stderr.write(
            theme.badge("FAIL", f"SQLite database error: {exc}", stream=sys.stderr) + "\n"
            "  • The local telemetry database is locked or busy.\n"
            "  • Action: Wait for active background operations to complete or check database file permissions.\n"
        )
    else:
        sys.stderr.write(theme.badge("FAIL", f"Telemetry sync error: {exc}", stream=sys.stderr) + "\n")


def _emit_sync_result(res: Dict[str, Any], dry_run: bool, is_json: bool) -> None:
    """Emits telemetry sync result in JSON or human-readable format."""
    if is_json:
        print(json.dumps(res, indent=2))
        return

    if res.get("status") == "aborted":
        print(theme.badge("FAIL", "Sync aborted by user."))
        return

    mode_str = " (dry run)" if dry_run else ""
    print(theme.badge("PASS", f"Telemetry sync completed successfully{mode_str}:"))
    if res.get("push"):
        p = res["push"]
        if dry_run:
            print(f"  • Pending to push: {p.get('sessions_pushed', 0)} sessions, {p.get('steps_pushed', 0)} steps, {p.get('tool_calls_pushed', 0)} tools")
        else:
            print(f"  • Pushed: {p.get('sessions_pushed', 0)} sessions, {p.get('steps_pushed', 0)} steps, {p.get('tool_calls_pushed', 0)} tools")
    if res.get("pull"):
        pl = res["pull"]
        if dry_run:
            to_pull = pl.get("sessions_to_pull", pl.get("sessions_pulled", 0))
            print(f"  • Pending to pull: {to_pull} sessions")
        else:
            print(f"  • Pulled: {pl.get('sessions_inserted', pl.get('sessions_pulled', 0))} new sessions, {pl.get('steps_inserted', pl.get('steps_pulled', 0))} steps")


def cmd_sync(args: argparse.Namespace) -> int:
    """Synchronizes telemetry with the central hub (push, pull, or bi-directional)."""
    db_path = getattr(args, "db", None)

    if getattr(args, "systemd", False):
        from harness.telemetry.sync import generate_systemd_service
        interval = getattr(args, "interval", 5.0) or 5.0
        raw_pull_iv = getattr(args, "pull_interval", None)
        pull_interval = 60.0 if raw_pull_iv is None else float(raw_pull_iv)
        pull_self = not bool(getattr(args, "no_pull", False))
        unit = generate_systemd_service(
            interval_sec=interval,
            pull_self=pull_self,
            pull_interval_sec=pull_interval,
        )
        print(unit)
        return 0

    service_action = getattr(args, "service", None)
    if service_action:
        from harness.telemetry.sync.systemd import manage_service
        interval = getattr(args, "interval", 5.0) or 5.0
        json_output = getattr(args, "json", False)
        service_kwargs: Dict[str, Any] = {
            "action": service_action,
            "interval": interval,
            "json_output": json_output,
        }
        if getattr(args, "no_pull", False):
            service_kwargs["pull_self"] = False
        raw_pull_iv = getattr(args, "pull_interval", None)
        if raw_pull_iv is not None and float(raw_pull_iv) != 60.0:
            service_kwargs["pull_interval"] = float(raw_pull_iv)
        return manage_service(**service_kwargs)

    if getattr(args, "watch", False):
        return _sync_watch(args, db_path)

    if getattr(args, "session_id", None):
        _ingest_single_session(args.session_id, db_path)

    push_flag = getattr(args, "push", False)
    pull_flag = getattr(args, "pull", False)
    if push_flag and not pull_flag:
        direction = "push"
    elif pull_flag and not push_flag:
        direction = "pull"
    else:
        direction = "both"

    endpoint = getattr(args, "remote", None)
    from harness.telemetry import config as telem_config
    resolved_endpoint = telem_config.get_sync_endpoint(endpoint=endpoint)
    if not resolved_endpoint:
        resolved_db = telem_config.resolve_db_path(db_path)
        db_exists = resolved_db.is_file()
        harvest_ran = False
        if not getattr(args, "dry_run", False) and not getattr(args, "pull", False):
            try:
                from harness.telemetry.extract_runner import run_jsonl_extract
                run_jsonl_extract(resolved_db, quiet=True)
                harvest_ran = True
            except (ImportError, OSError, RuntimeError, TypeError, ValueError):
                harvest_ran = False
        db_exists = resolved_db.is_file()
        if getattr(args, "json", False):
            print(json.dumps({
                "status": "local_only",
                "mode": "local_only",
                "endpoint": "",
                "db_path": str(resolved_db),
                "db_exists": db_exists,
                "local_harvest_ran": harvest_ran,
                "hint": "Run 'agyis auth login --endpoint https://<your-hub>' to enable remote Hub sync.",
            }, indent=2))
        else:
            print(theme.badge("INFO", "Local-only mode: no Telemetry Hub endpoint configured."))
            db_state = f"present ({resolved_db})" if db_exists else f"not initialized yet ({resolved_db})"
            print(f"  • Local DB: {db_state}")
            if harvest_ran:
                print("  • Local transcript harvest completed.")
            print("  • To enable remote Hub sync: agyis auth login --endpoint https://<your-hub>")
        return 0

    interactive = getattr(args, "interactive", False)
    review = getattr(args, "review", False)
    limit = getattr(args, "limit", None)
    dry_run = getattr(args, "dry_run", False)
    on_progress = None
    if not getattr(args, "json", False):
        def on_progress(batch_num: int, total_batches: int, stats: Dict[str, Any]) -> None:
            if stats.get("phase") == "pull":
                print(f"  • Pulling page {batch_num}/{total_batches} ({stats.get('sessions', 0)} sessions, {stats.get('steps', 0)} steps)...")
            elif total_batches > 1:
                print(f"  • Pushing batch {batch_num}/{total_batches} ({stats.get('sessions', 0)} sessions, {stats.get('steps', 0)} steps)...")

    from harness.telemetry.sync import sync_telemetry
    sync_kwargs: Dict[str, Any] = {
        "direction": direction,
        "interactive": interactive,
        "endpoint": endpoint,
        "db_path": db_path,
        "limit": limit,
        "dry_run": dry_run,
        "on_progress": on_progress,
    }
    for attr in ("all_developers", "include_self", "developer", "machine", "since"):
        val = getattr(args, attr, None)
        if val:
            sync_kwargs[attr] = val
    if getattr(args, "batch_limit", None) is not None:
        sync_kwargs["batch_limit"] = args.batch_limit
    if review:
        sync_kwargs["review"] = review
    if getattr(args, "backfill", False):
        sync_kwargs["backfill"] = True

    from harness.telemetry.sync.client import probe_hub_capabilities
    probe = probe_hub_capabilities(endpoint=endpoint)
    if probe.get("reachable") and not probe.get("adr030_ready"):
        ver = probe.get("version") or "unknown"
        sv = probe.get("schema_version")
        sys.stderr.write(
            theme.badge(
                "WARN",
                f"Remote telemetry hub ({probe.get('endpoint')}) is outdated "
                f"(version={ver}, schema_version={sv}; expected schema_version>=2 with server_seq_cursor).",
                stream=sys.stderr,
            ) + "\n"
            "  • Pulled rows may lack ADR-030 metadata (origin_machine, tokens, subagent lineage) and trigger full re-pulls.\n"
            "  • Action: Upgrade/redeploy the telemetry hub, then run 'agyis sync --push --backfill'.\n"
        )

    try:
        res = sync_telemetry(**sync_kwargs)
    except Exception as exc:
        _emit_sync_error(exc, endpoint)
        return 1

    _emit_sync_result(res, dry_run, bool(getattr(args, "json", False)))
    return 0
