# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Persistent SQLite WAL Job Ledger for Ring 3 Fleet & Ring 4 Cloud Jobs (v2.2).

Schema is externalized in `harness/fleet/assets/jobs_schema.sql` and loaded
via `importlib.resources` (ADR-014).
"""

from __future__ import annotations

import contextlib
import importlib.resources
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional, Union
import uuid

from harness.telemetry.config import get_data_dir
from harness.utils.sqlite import get_db_connection
from harness.utils.state import utc_now_iso

TERMINAL_JOB_STATUSES = frozenset({"completed", "failed", "cancelled", "blocked"})
VALID_JOB_STATUSES = frozenset({"queued", "running", "completed", "failed", "cancelled", "blocked"})
VALID_RINGS = frozenset({"ring3", "ring4a", "ring4b"})
VALID_HARVEST_VERDICTS = frozenset({"PASS", "FAIL"})


def load_jobs_schema_sql() -> str:
    """Load the externalized fleet jobs SQL schema via importlib.resources."""
    return (
        importlib.resources.files("harness.fleet.assets")
        .joinpath("jobs_schema.sql")
        .read_text(encoding="utf-8")
    )


def resolve_jobs_db_path(db_path: Optional[Union[str, Path]] = None) -> Path:
    """Resolve persistent WAL jobs.db path: explicit > AGYIS_FLEET_JOBS_DB > data_dir/fleet/jobs.db."""
    if db_path is not None and str(db_path).strip():
        return Path(str(db_path).strip()).expanduser().resolve()
    env_db = (os.environ.get("AGYIS_FLEET_JOBS_DB") or "").strip()
    if env_db:
        return Path(env_db).expanduser().resolve()
    return (get_data_dir() / "fleet" / "jobs.db").resolve()


def is_terminal_status(status: str) -> bool:
    """Return True if a fleet job status is terminal."""
    return (status or "").strip().lower() in TERMINAL_JOB_STATUSES


def generate_job_id(prefix: str = "flt") -> str:
    """Generate a compact deterministic-format unique job or group identifier."""
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _row_to_job_dict(row: sqlite3.Row) -> Dict[str, Any]:
    data = dict(row)
    raw_res = data.get("result_json")
    parsed_res: Any = None
    if isinstance(raw_res, str) and raw_res.strip():
        try:
            parsed_res = json.loads(raw_res)
        except json.JSONDecodeError:
            parsed_res = {"raw": raw_res}
    data["result"] = parsed_res
    return data


class FleetJobsDB:
    """WAL-mode SQLite ledger tracking Ring 3 dispatches, fanout barriers, and Ring 4 cloud runs."""

    def __init__(self, db_path: Optional[Union[str, Path]] = None) -> None:
        self.db_path = resolve_jobs_db_path(db_path)
        self.init_schema()

    def _connect(self, *, read_only: bool = False) -> sqlite3.Connection:
        return get_db_connection(
            self.db_path,
            timeout=15.0,
            row_factory=True,
            read_only=read_only,
            wal_mode=not read_only,
        )

    def init_schema(self) -> None:
        """Create the WAL database and fleet_jobs table/indices idempotently."""
        schema_sql = load_jobs_schema_sql()
        with contextlib.closing(self._connect()) as conn:
            with conn:
                conn.executescript(schema_sql)

    def create_job(
        self,
        *,
        ring: str,
        target: str,
        mode: str,
        status: str = "queued",
        prompt_summary: str = "",
        job_id: Optional[str] = None,
        parent_group_id: Optional[str] = None,
        branch_or_pr: Optional[str] = None,
        environment_id: Optional[str] = None,
        token_budget: Optional[int] = None,
        tokens_used: int = 0,
        result: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Insert a new fleet or cloud job row and return its persisted dictionary."""
        norm_ring = (ring or "").strip().lower()
        if norm_ring not in VALID_RINGS:
            raise ValueError(f"Invalid ring {ring!r}; expected one of {sorted(VALID_RINGS)}")
        norm_status = (status or "queued").strip().lower()
        if norm_status not in VALID_JOB_STATUSES:
            raise ValueError(f"Invalid job status {status!r}")

        eff_job_id = (job_id or "").strip() or generate_job_id("flt")
        now = utc_now_iso(strip_microseconds=True)
        summary = (prompt_summary or "").strip()[:400]
        res_json = json.dumps(result, sort_keys=True) if result is not None else None

        with contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO fleet_jobs (
                        job_id, parent_group_id, ring, target, mode, status,
                        prompt_summary, branch_or_pr, environment_id,
                        token_budget, tokens_used, created_at, updated_at, result_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        eff_job_id,
                        parent_group_id,
                        norm_ring,
                        target.strip(),
                        mode.strip(),
                        norm_status,
                        summary,
                        branch_or_pr,
                        environment_id,
                        token_budget,
                        int(tokens_used or 0),
                        now,
                        now,
                        res_json,
                    ),
                )
            row = conn.execute("SELECT * FROM fleet_jobs WHERE job_id = ?", (eff_job_id,)).fetchone()
        return _row_to_job_dict(row) if row is not None else {}

    def update_job(
        self,
        job_id: str,
        *,
        status: Optional[str] = None,
        branch_or_pr: Optional[str] = None,
        environment_id: Optional[str] = None,
        tokens_used: Optional[int] = None,
        result: Optional[Any] = None,
    ) -> Optional[Dict[str, Any]]:
        """Update mutable fields on an existing fleet job and return the refreshed row."""
        sets: List[str] = ["updated_at = ?"]
        params: List[Any] = [utc_now_iso(strip_microseconds=True)]

        if status is not None:
            norm_status = status.strip().lower()
            if norm_status not in VALID_JOB_STATUSES:
                raise ValueError(f"Invalid job status {status!r}")
            sets.append("status = ?")
            params.append(norm_status)
        if branch_or_pr is not None:
            sets.append("branch_or_pr = ?")
            params.append(branch_or_pr)
        if environment_id is not None:
            sets.append("environment_id = ?")
            params.append(environment_id)
        if tokens_used is not None:
            sets.append("tokens_used = ?")
            params.append(int(tokens_used))
        if result is not None:
            sets.append("result_json = ?")
            params.append(json.dumps(result, sort_keys=True))

        params.append(job_id)
        with contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute(f"UPDATE fleet_jobs SET {', '.join(sets)} WHERE job_id = ?", params)
            row = conn.execute("SELECT * FROM fleet_jobs WHERE job_id = ?", (job_id,)).fetchone()
        return _row_to_job_dict(row) if row is not None else None

    def record_harvest_verdict(
        self,
        job_id: str,
        *,
        gate2_verdict: str,
        ledger_path: Optional[Union[str, Path]] = None,
        harvested_at: Optional[str] = None,
        error: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Persist Anchor Gate 2 harvest verdict (`PASS`/`FAIL`), ledger_path, and harvested_at."""
        norm_verdict = (gate2_verdict or "").strip().upper()
        if norm_verdict not in VALID_HARVEST_VERDICTS:
            raise ValueError(
                f"Invalid gate2_verdict {gate2_verdict!r}; expected one of {sorted(VALID_HARVEST_VERDICTS)}"
            )
        existing = self.get_job(job_id)
        if existing is None:
            return None
        existing_res = existing.get("result") if isinstance(existing.get("result"), dict) else {}
        updated_res = dict(existing_res)
        harvest_entry: Dict[str, Any] = {
            "gate2_passed": norm_verdict == "PASS",
            "gate2_verdict": norm_verdict,
            "ledger_path": str(ledger_path) if ledger_path else "",
            "harvested_at": (harvested_at or "").strip() or utc_now_iso(strip_microseconds=True),
        }
        if error:
            harvest_entry["error"] = str(error).strip()[:400]
        updated_res["harvest"] = harvest_entry
        return self.update_job(
            job_id,
            status="completed" if norm_verdict == "PASS" else "failed",
            result=updated_res,
        )

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Fetch a single job by primary job_id."""
        with contextlib.closing(self._connect(read_only=True)) as conn:
            row = conn.execute("SELECT * FROM fleet_jobs WHERE job_id = ?", (job_id,)).fetchone()
        return _row_to_job_dict(row) if row is not None else None

    def list_jobs(
        self,
        *,
        group_id: Optional[str] = None,
        ring: Optional[str] = None,
        status: Optional[str] = None,
        target: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """Query persisted fleet jobs ordered newest-first with bounded limit."""
        clauses: List[str] = []
        params: List[Any] = []
        if group_id is not None:
            clauses.append("parent_group_id = ?")
            params.append(group_id)
        if ring is not None:
            clauses.append("ring = ?")
            params.append(ring.strip().lower())
        if status is not None:
            clauses.append("status = ?")
            params.append(status.strip().lower())
        if target is not None:
            clauses.append("target = ?")
            params.append(target.strip())

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        bounded = max(1, min(int(limit), 500))
        params.append(bounded)
        with contextlib.closing(self._connect(read_only=True)) as conn:
            rows = conn.execute(
                f"SELECT * FROM fleet_jobs {where} ORDER BY updated_at DESC, created_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [_row_to_job_dict(r) for r in rows]

    def get_group_summary(self, group_id: str) -> Dict[str, Any]:
        """Return barrier status counts and child job rows for a fanout group."""
        jobs = self.list_jobs(group_id=group_id, limit=200)
        counts: Dict[str, int] = {}
        total_tokens = 0
        for job in jobs:
            st = str(job.get("status") or "unknown")
            counts[st] = counts.get(st, 0) + 1
            total_tokens += int(job.get("tokens_used") or 0)
        all_terminal = bool(jobs) and all(is_terminal_status(str(j.get("status") or "")) for j in jobs)
        return {
            "group_id": group_id,
            "total": len(jobs),
            "counts": counts,
            "all_terminal": all_terminal,
            "tokens_used": total_tokens,
            "jobs": jobs,
        }


__all__ = [
    "FleetJobsDB",
    "TERMINAL_JOB_STATUSES",
    "VALID_HARVEST_VERDICTS",
    "VALID_JOB_STATUSES",
    "VALID_RINGS",
    "generate_job_id",
    "is_terminal_status",
    "load_jobs_schema_sql",
    "resolve_jobs_db_path",
]
