# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Watchtower v2.2 Live Fleet & Cloud Data Binding (Ring 3 + Ring 4A/4B + 3P TTL).

Pure CPython >=3.12 stdlib, strictly read-only & fail-open (ADR-014, PSL-INV-007):
  - Reads cached `fleet_nodes.json` written atomically by `agyis fleet status`
  - Reads persistent WAL `jobs.db` (`AGYIS_FLEET_JOBS_DB`, never creates missing DBs)
  - Computes live 3P `300s`-TTL countdown & `fork` cold-prefill cost estimates
  - Surfaces Ring 4A visibility (`agy agentview --remote-agent`, cached/fail-open)
  - Aggregates Anchor Operator Ledger Gate 2 harvest outcomes
Never fabricates fake devices or jobs when unconfigured.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import time
from typing import Any, Callable, Mapping, Optional, Sequence

from harness.fleet.board_client import (
    discover_active_broker,
    resolve_broker_file_path,
    resolve_fleet_data_dir,
    resolve_nodes_snapshot_path,
)
from harness.fleet.jobs_db import is_terminal_status, resolve_jobs_db_path
from harness.fleet.subswarm_reader import IDLE_COORDINATOR_MONITOR_SECONDS, list_local_subswarms
from harness.telemetry.redaction import anonymize_paths, strip_secrets
from harness.utils.sqlite import open_readonly_sqlite
from harness.utils.state import get_state_dir
from harness.watchtower.metrics import (
    compute_3p_cache_ttl,
    estimate_fork_cold_prefill,
    parse_iso,
)

FLEET_CLOUD_SCHEMA_VERSION = "watchtower.fleet_cloud.v1"
FLEET_EMPTY_GUIDANCE = "agyis fleet init && agyis fleet status"
SNAPSHOT_STALE_S = 900
DEFAULT_MAX_3P_IDLE_SECONDS = 1800.0
STALE_EMPTY_FLEET_SECONDS = 7200.0
MAX_FLEET_NODES = 32
MAX_FLEET_JOBS = 50
MAX_VIRTUAL_TARGETS = 16
MAX_RING4A_SESSIONS = 20
MAX_ANCHOR_LEDGERS = 10
MAX_THIRD_PARTY_SESSIONS = 5
MAX_SUBSWARMS = 12

Ring4ARunner = Callable[[Sequence[str], float], subprocess.CompletedProcess[str]]

_USAGE_PREFIXES = ("usage:", "flags:", "error:", "unknown flag")
_LEDGER_VERDICT_RE = re.compile(r"Gate 2 Verdict\*\*:\s*\*\*`(PASS|FAIL)`\*\*", re.IGNORECASE)
_LEDGER_GENERATED_RE = re.compile(r"Generated\*\*:\s*`([^`]+)`", re.IGNORECASE)
_LEDGER_SOURCE_RE = re.compile(r"Source\*\*:\s*`([^`]+)`", re.IGNORECASE)


def _scrub(raw: Any, *, home_dir: Path | None = None, max_len: int | None = None) -> str:
    """Strip secrets and anonymize home paths to ~/ for safe Watchtower display."""
    text = str(raw or "").strip()
    if not text:
        return ""
    cleaned = anonymize_paths(strip_secrets(text), home_dir=home_dir, home_replacement="~")
    return cleaned[:max_len].rstrip() if max_len is not None else cleaned


def _scrub_path(raw: Any, *, home_dir: Path | None = None, max_len: int | None = None) -> str:
    """Scrub and normalize a filesystem path for cross-platform `~/...` Watchtower display."""
    cleaned = _scrub(raw, home_dir=home_dir, max_len=None).replace("\\", "/")
    return cleaned[:max_len].rstrip() if max_len is not None else cleaned


def resolve_fleet_nodes_path(
    watchtower_state_dir: Path,
    *,
    explicit_path: str | Path | None = None,
    state_dir_is_explicit: bool = False,
) -> Path:
    """Resolve `fleet_nodes.json` location cleanly without leaking host state into hermetic tests."""
    if explicit_path is not None and str(explicit_path).strip():
        return Path(str(explicit_path).strip()).expanduser()
    direct = watchtower_state_dir / "fleet_nodes.json"
    if direct.is_file():
        return direct
    if watchtower_state_dir.name == "watchtower":
        parent_cand = watchtower_state_dir.parent / "fleet_nodes.json"
        if parent_cand.is_file():
            return parent_cand
    if not state_dir_is_explicit:
        canon_cand = resolve_nodes_snapshot_path(for_write=False)
        if canon_cand.is_file():
            return canon_cand
        state_cand = get_state_dir() / "fleet_nodes.json"
        if state_cand.is_file():
            return state_cand
    return direct


def resolve_watchtower_jobs_db_path(
    *,
    explicit_path: str | Path | None = None,
    home_dir: Path | None = None,
    home_dir_is_explicit: bool = False,
) -> Path:
    """Resolve `jobs.db` honoring explicit path > AGYIS_FLEET_JOBS_DB > hermetic home_dir > default."""
    if explicit_path is not None and str(explicit_path).strip():
        return Path(str(explicit_path).strip()).expanduser().resolve()
    env_db = (os.environ.get("AGYIS_FLEET_JOBS_DB") or "").strip()
    if env_db:
        return resolve_jobs_db_path()
    if home_dir_is_explicit and home_dir is not None:
        return (home_dir / ".local" / "share" / "agyis" / "fleet" / "jobs.db").resolve()
    return resolve_jobs_db_path()


def resolve_watchtower_board_db_path(
    *, explicit_path: str | Path | None = None, home_dir: Path | None = None, home_dir_is_explicit: bool = False,
) -> Path:
    """Resolve `board.db` honoring explicit path > AGYIS_FLEET_BOARD_DB > hermetic home_dir > default."""
    if explicit_path is not None and str(explicit_path).strip():
        return Path(str(explicit_path).strip()).expanduser().resolve()
    env_db = (os.environ.get("AGYIS_FLEET_BOARD_DB") or "").strip()
    if env_db:
        return Path(env_db).expanduser().resolve()
    if home_dir_is_explicit and home_dir is not None:
        return (home_dir / ".local" / "share" / "agyis" / "fleet" / "board.db").resolve()
    return (resolve_fleet_data_dir() / "board.db").resolve()


def resolve_watchtower_broker_path(
    *, explicit_path: str | Path | None = None, home_dir: Path | None = None, home_dir_is_explicit: bool = False,
) -> Path | None:
    """Resolve `broker.json` honoring explicit path > AGYIS_FLEET_BROKER_FILE > hermetic home_dir > default."""
    if explicit_path is not None and str(explicit_path).strip():
        return Path(str(explicit_path).strip()).expanduser().resolve()
    env_broker = (os.environ.get("AGYIS_FLEET_BROKER_FILE") or "").strip()
    if env_broker:
        return Path(env_broker).expanduser().resolve()
    if home_dir_is_explicit:
        return (home_dir / ".local" / "share" / "agyis" / "fleet" / "broker.json").resolve() if home_dir is not None else None
    return resolve_broker_file_path()


def load_live_board_http_url(
    broker_file: str | Path | None = None,
    *,
    home_dir: Path | None = None,
    home_dir_is_explicit: bool = False,
    verify_health: bool = True,
    timeout: float = 0.15,
) -> str | None:
    """Discover credential-free loopback HTTP URL (`http://127.0.0.1:<port>/`) of a live Fleet Board."""
    bpath = resolve_watchtower_broker_path(
        explicit_path=broker_file, home_dir=home_dir, home_dir_is_explicit=home_dir_is_explicit,
    )
    if bpath is None or not bpath.is_file():
        return None
    info = discover_active_broker(bpath, verify_health=verify_health, timeout=timeout, include_operator_token=False)
    url = str(info.get("url") or "").strip() if isinstance(info, Mapping) else ""
    return (url.rstrip("/") + "/") if url else None


def load_fleet_board_summary(
    board_db_path: str | Path | None = None, *, home_dir: Path | None = None, home_dir_is_explicit: bool = False,
    now_ts: float | None = None, stale_empty_seconds: float = STALE_EMPTY_FLEET_SECONDS,
) -> dict[str, Any]:
    """Read-only fail-open summary of persistent WAL `board.db` fleets and active members."""
    empty: dict[str, Any] = {
        "available": False, "active_fleets": 0, "total_fleets": 0, "stale_empty_fleets": 0,
        "working_members": 0, "total_members": 0, "latest_fleet_id": "", "latest_fleet_title": "",
    }
    if (board_db_path is None or not str(board_db_path).strip()) and not (os.environ.get("AGYIS_FLEET_BOARD_DB") or "").strip():
        if home_dir_is_explicit and home_dir is None:
            return empty
    db_path = resolve_watchtower_board_db_path(
        explicit_path=board_db_path, home_dir=home_dir, home_dir_is_explicit=home_dir_is_explicit,
    )
    if not db_path.is_file():
        return empty
    eff_now = time.time() if now_ts is None else float(now_ts)
    eff_stale_s = max(0.0, float(stale_empty_seconds))
    conn: sqlite3.Connection | None = None
    try:
        conn = open_readonly_sqlite(db_path, timeout=0.5, row_factory=True)
        rows = conn.execute(
            "SELECT f.fleet_id, f.title, f.status, f.updated_at, "
            "(SELECT COUNT(*) FROM fleet_messages msg WHERE msg.fleet_id = f.fleet_id) AS msg_count, "
            "(SELECT COUNT(*) FROM fleet_members m WHERE m.fleet_id = f.fleet_id "
            "AND LOWER(COALESCE(m.role, 'worker')) != 'coordinator' AND LOWER(COALESCE(m.name, '')) != 'coordinator') AS non_coord, "
            "(SELECT COUNT(*) FROM fleet_members m WHERE m.fleet_id = f.fleet_id AND LOWER(COALESCE(m.state, '')) != 'killed') AS live_m, "
            "(SELECT COALESCE(SUM(CASE WHEN LOWER(COALESCE(m.state, '')) IN ('working', 'starting') THEN 1 ELSE 0 END), 0) "
            "FROM fleet_members m WHERE m.fleet_id = f.fleet_id AND LOWER(COALESCE(m.state, '')) != 'killed') AS work_m "
            "FROM fleets f"
        ).fetchall()
        active_fleets = stale_empty_fleets = working_members = total_members = 0
        latest_key: tuple[int, float, str] | None = None
        latest_id = latest_title = ""
        for row in rows:
            is_raw_active = str(row["status"] or "").strip().lower() == "active"
            upd_str = str(row["updated_at"] or "")
            upd_ts = parse_iso(upd_str)
            is_stale_empty = (
                is_raw_active and int(row["msg_count"] or 0) == 0 and int(row["non_coord"] or 0) == 0
                and upd_ts is not None and (eff_now - upd_ts) > eff_stale_s
            )
            is_eff_active = is_raw_active and not is_stale_empty
            if is_stale_empty:
                stale_empty_fleets += 1
            elif is_eff_active:
                active_fleets += 1
                working_members += int(row["work_m"] or 0)
                total_members += int(row["live_m"] or 0)
            cand_key = (1 if is_eff_active else 0, upd_ts if upd_ts is not None else -1.0, upd_str)
            if latest_key is None or cand_key > latest_key:
                latest_key = cand_key
                latest_id = str(row["fleet_id"] or "").strip()[:64]
                latest_title = _scrub(row["title"], home_dir=home_dir, max_len=120)
        return {
            "available": True, "active_fleets": active_fleets, "total_fleets": len(rows),
            "stale_empty_fleets": stale_empty_fleets, "working_members": working_members, "total_members": total_members,
            "latest_fleet_id": latest_id, "latest_fleet_title": latest_title,
        }
    except (sqlite3.Error, OSError):
        return empty
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


def load_local_subswarms_summary(
    *, app_data_roots: Sequence[str | Path] | None = None, home_dir: Path | None = None,
    home_dir_is_explicit: bool = False, limit: int = MAX_SUBSWARMS,
    now_ts: float | None = None, idle_threshold_s: float = IDLE_COORDINATOR_MONITOR_SECONDS,
) -> dict[str, Any]:
    """Read-only fail-open summary of local Desktop + CLI `.system_generated/swarm/` rollups."""
    empty: dict[str, Any] = {"available": False, "active_subswarms": 0, "total_subswarms": 0, "active_subworkers": 0, "swarms": []}
    eff_roots: Sequence[str | Path] | None = app_data_roots
    if eff_roots is None and home_dir_is_explicit:
        if home_dir is None:
            return empty
        eff_roots = [c for c in (home_dir / ".gemini" / "antigravity", home_dir / ".gemini" / "antigravity-cli", home_dir) if (c / "brain").is_dir()]
        if not eff_roots:
            return empty
    try:
        raw_swarms = list_local_subswarms(
            app_data_roots=eff_roots, limit=max(1, min(MAX_SUBSWARMS, int(limit))),
            now_ts=now_ts, idle_threshold_s=idle_threshold_s,
        )
    except (OSError, ValueError):
        return empty

    compact: list[dict[str, Any]] = []
    active_subswarms = active_subworkers = 0
    for sw in raw_swarms[:MAX_SUBSWARMS]:
        if not isinstance(sw, Mapping):
            continue
        sw_status = str(sw.get("status", "")).strip().lower()
        act = 0 if sw_status in {"done", "idle", "stopped", "completed"} else max(0, int(sw.get("active_count") or 0))
        tot = max(0, int(sw.get("total_count") or 0))
        if act > 0:
            active_subswarms += 1
            active_subworkers += act
        compact.append({
            "swarm_id": str(sw.get("swarm_id") or "").strip()[:64], "surface": str(sw.get("surface") or "desktop").strip()[:16],
            "title": _scrub(sw.get("title"), home_dir=home_dir, max_len=96), "status": sw_status[:16],
            "active_count": act, "total_count": tot, "head": max(0, int(sw.get("head") or 0)),
        })
    return {
        "available": bool(compact), "active_subswarms": active_subswarms,
        "total_subswarms": len(compact), "active_subworkers": active_subworkers, "swarms": compact,
    }


def _normalize_node(raw: Mapping[str, Any], *, home_dir: Path | None = None) -> dict[str, Any]:
    repos_out: list[dict[str, Any]] = []
    for repo in (raw.get("git_repos") or ())[:6]:
        if not isinstance(repo, Mapping):
            continue
        dirty_cnt = int(repo.get("dirty_count") or 0)
        repos_out.append({
            "path": _scrub_path(repo.get("path"), home_dir=home_dir, max_len=160),
            "branch": str(repo.get("branch") or "unknown")[:64],
            "head": str(repo.get("head") or "")[:16],
            "dirty_count": dirty_cnt,
            "dirty": bool(repo.get("dirty")) or dirty_cnt > 0,
        })
    tags = [str(t).strip()[:32] for t in (raw.get("hardware_tags") or ()) if str(t).strip()][:8]
    ram_used = raw.get("ram_used_mb")
    ram_total = raw.get("ram_total_mb")
    return {
        "alias": str(raw.get("alias") or "").strip()[:64],
        "ssh_host": str(raw.get("ssh_host") or "").strip()[:96],
        "role": str(raw.get("role") or "worker").strip()[:32],
        "hardware_tags": tags,
        "is_local": bool(raw.get("is_local", False)),
        "enabled": bool(raw.get("enabled", True)),
        "reachable": bool(raw.get("reachable", False)),
        "latency_ms": round(float(raw.get("latency_ms") or 0.0), 2),
        "error": _scrub(raw.get("error"), home_dir=home_dir, max_len=180) or None,
        "hostname": str(raw.get("hostname") or "").strip()[:64],
        "cpu_cores": int(raw.get("cpu_cores") or 0),
        "cpu_load": str(raw.get("cpu_load") or "").strip()[:24],
        "ram_used_mb": int(ram_used) if isinstance(ram_used, (int, float)) and not isinstance(ram_used, bool) else None,
        "ram_total_mb": int(ram_total) if isinstance(ram_total, (int, float)) and not isinstance(ram_total, bool) else None,
        "gpu": _scrub(raw.get("gpu") or "none", home_dir=home_dir, max_len=96) or "none",
        "disk_root": str(raw.get("disk_root") or "unknown").strip()[:48],
        "remote_control_daemon": str(raw.get("remote_control_daemon") or "unknown").strip()[:24],
        "active_ls_count": int(raw.get("active_ls_count") or 0),
        "git_repos": repos_out,
    }


def _normalize_quota(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping) or not raw:
        return {
            "available": False, "decision": "unknown", "allowed": True, "remaining_pct": None,
            "soft_warn_pct": 20.0, "hard_floor_pct": 5.0, "downgraded": False, "recommended_effort": None,
            "fail_open": True, "pools": [], "warnings": [], "reason": "",
        }
    rem_raw = raw.get("remaining_pct")
    rem_pct = round(float(rem_raw), 2) if isinstance(rem_raw, (int, float)) and not isinstance(rem_raw, bool) else None
    pools: list[dict[str, Any]] = []
    for p in (raw.get("pools") or ())[:12]:
        if not isinstance(p, Mapping):
            continue
        p_rem = p.get("remaining_pct")
        if isinstance(p_rem, (int, float)) and not isinstance(p_rem, bool):
            pools.append({
                "pool": str(p.get("pool") or "default")[:48],
                "remaining_pct": round(float(p_rem), 2),
                "reset_time": str(p.get("reset_time") or "")[:48] or None,
            })
    warnings = [str(w).strip()[:180] for w in (raw.get("warnings") or ()) if str(w).strip()][:4]
    fail_open = bool(raw.get("fail_open", False))
    return {
        "available": rem_pct is not None and not fail_open,
        "decision": str(raw.get("decision") or ("unknown" if rem_pct is None else "allow"))[:24],
        "allowed": bool(raw.get("allowed", True)), "remaining_pct": rem_pct,
        "soft_warn_pct": float(raw.get("soft_warn_pct") if raw.get("soft_warn_pct") is not None else 20.0),
        "hard_floor_pct": float(raw.get("hard_floor_pct") if raw.get("hard_floor_pct") is not None else 5.0),
        "downgraded": bool(raw.get("downgraded", False)),
        "recommended_effort": str(raw.get("recommended_effort") or "")[:24] or None,
        "fail_open": fail_open, "pools": pools, "warnings": warnings,
        "reason": str(raw.get("reason") or "").strip()[:200],
    }


def load_fleet_nodes_snapshot(
    path: Path,
    *,
    now_ts: float,
    home_dir: Path | None = None,
) -> tuple[bool, dict[str, Any]]:
    """Read and normalize cached `fleet_nodes.json` fail-open without ever inventing fake nodes."""
    if not path.is_file():
        return False, {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return False, {}
    if not isinstance(raw, dict):
        return False, {}

    nodes = [
        _normalize_node(n, home_dir=home_dir)
        for n in (raw.get("nodes") or ())[:MAX_FLEET_NODES]
        if isinstance(n, Mapping) and str(n.get("alias") or "").strip()
    ]
    vtargets: list[dict[str, Any]] = []
    for vt in (raw.get("virtual_targets") or ())[:MAX_VIRTUAL_TARGETS]:
        if not isinstance(vt, Mapping):
            continue
        vtargets.append({
            "target_id": str(vt.get("target_id") or "").strip()[:64],
            "kind": str(vt.get("kind") or "").strip()[:24],
            "surface": str(vt.get("surface") or "").strip()[:32],
            "capabilities": [str(c).strip()[:32] for c in (vt.get("capabilities") or ()) if str(c).strip()][:8],
            "enabled": bool(vt.get("enabled", True)),
        })

    gen_at = str(raw.get("generated_at") or "").strip() or None
    gen_ts = parse_iso(gen_at)
    age_s = int(max(0.0, now_ts - gen_ts)) if gen_ts is not None else None
    embedded_cloud = raw.get("cloud") if isinstance(raw.get("cloud"), Mapping) else {}
    embedded_4a = embedded_cloud.get("surface_4a") if isinstance(embedded_cloud.get("surface_4a"), Mapping) else None

    return True, {
        "generated_at": gen_at,
        "snapshot_age_s": age_s,
        "snapshot_stale": bool(age_s is not None and age_s >= SNAPSHOT_STALE_S),
        "anchor": str(raw.get("anchor") or "").strip()[:64],
        "nodes": nodes,
        "virtual_targets": vtargets,
        "quota": _normalize_quota(raw.get("quota")),
        "embedded_4a": dict(embedded_4a) if embedded_4a is not None else None,
    }


def _normalize_job(row: Mapping[str, Any], *, home_dir: Path | None = None) -> dict[str, Any]:
    ring = str(row.get("ring") or "").strip().lower()
    status = str(row.get("status") or "unknown").strip().lower()
    raw_res = row.get("result_json")
    parsed_res: Any = None
    if isinstance(raw_res, str) and raw_res.strip():
        try:
            parsed_res = json.loads(raw_res)
        except ValueError:
            parsed_res = None
    elif isinstance(raw_res, Mapping):
        parsed_res = raw_res

    harvest_raw = parsed_res.get("harvest") if isinstance(parsed_res, Mapping) else None
    if isinstance(harvest_raw, Mapping):
        g2 = harvest_raw.get("gate2_passed")
        g2_bool = bool(g2) if isinstance(g2, bool) else None
        h_status = "pass" if g2_bool is True else ("fail" if g2_bool is False else "pending")
        harvest = {
            "status": h_status,
            "gate2_passed": g2_bool,
            "ledger_path": _scrub_path(harvest_raw.get("ledger_path"), home_dir=home_dir, max_len=200) or None,
            "harvested_at": str(harvest_raw.get("harvested_at") or "").strip()[:40] or None,
        }
    elif ring in ("ring4a", "ring4b") and status == "completed":
        harvest = {"status": "pending", "gate2_passed": None, "ledger_path": None, "harvested_at": None}
    else:
        harvest = {"status": "none", "gate2_passed": None, "ledger_path": None, "harvested_at": None}

    budget_raw = row.get("token_budget")
    budget = int(budget_raw) if isinstance(budget_raw, (int, float)) and not isinstance(budget_raw, bool) and int(budget_raw) > 0 else None
    used = max(0, int(row.get("tokens_used") or 0))
    tok_pct = round(min(100.0, (used / budget) * 100.0), 1) if budget else None

    return {
        "job_id": str(row.get("job_id") or "").strip()[:64],
        "parent_group_id": str(row.get("parent_group_id") or "").strip()[:64] or None,
        "ring": ring,
        "target": str(row.get("target") or "").strip()[:96],
        "mode": str(row.get("mode") or "").strip()[:32],
        "status": status,
        "terminal": is_terminal_status(status),
        "prompt_summary": _scrub(row.get("prompt_summary"), home_dir=home_dir, max_len=160),
        "branch_or_pr": str(row.get("branch_or_pr") or "").strip()[:120] or None,
        "environment_id": str(row.get("environment_id") or "").strip()[:64] or None,
        "token_budget": budget,
        "tokens_used": used,
        "token_pct": tok_pct,
        "created_at": str(row.get("created_at") or "").strip()[:40],
        "updated_at": str(row.get("updated_at") or "").strip()[:40],
        "harvest": harvest,
    }


def load_fleet_jobs_readonly(
    db_path: Path,
    *,
    limit: int = MAX_FLEET_JOBS,
    home_dir: Path | None = None,
) -> tuple[bool, list[dict[str, Any]]]:
    """Read WAL `jobs.db` strictly read-only, failing open cleanly if absent or unreadable."""
    if not db_path.is_file():
        return False, []
    bounded = max(1, min(int(limit), MAX_FLEET_JOBS))
    conn: sqlite3.Connection | None = None
    try:
        conn = open_readonly_sqlite(db_path, timeout=0.5, row_factory=True)
        rows = conn.execute(
            "SELECT job_id, parent_group_id, ring, target, mode, status, prompt_summary, "
            "branch_or_pr, environment_id, token_budget, tokens_used, created_at, updated_at, result_json "
            "FROM fleet_jobs ORDER BY updated_at DESC, created_at DESC LIMIT ?",
            (bounded,),
        ).fetchall()
    except (sqlite3.Error, OSError):
        return False, []
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    return True, [_normalize_job(dict(r), home_dir=home_dir) for r in rows]


def probe_ring4a_sessions(
    *,
    runner: Optional[Ring4ARunner] = None,
    agy_bin: Optional[str] = None,
    timeout: float = 2.0,
) -> dict[str, Any]:
    """Fail-open, bounded Ring 4A probe (`agy agentview --remote-agent --json`)."""
    out: dict[str, Any] = {"available": False, "source": "live_probe", "sessions": [], "warning": None}
    eff_bin = agy_bin or shutil.which("agy")
    if runner is None and not eff_bin:
        out["warning"] = "agy binary not found; Ring 4A visibility unavailable."
        return out
    cmd = [eff_bin or "agy", "agentview", "--remote-agent", "--json"]
    try:
        if runner is not None:
            proc = runner(cmd, timeout)
        else:
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
    except (FileNotFoundError, OSError, subprocess.SubprocessError) as exc:
        out["warning"] = f"agy agentview --remote-agent unavailable ({exc}); failing open."
        return out

    if proc.returncode != 0:
        out["warning"] = f"agy agentview --remote-agent exited {proc.returncode}; failing open."
        return out

    raw = (proc.stdout or "").strip()
    if not raw:
        out["available"] = True
        return out
    first_low = raw.splitlines()[0].strip().lower()
    if first_low.startswith(_USAGE_PREFIXES):
        out["warning"] = "agy agentview --remote-agent returned interactive usage help; failing open."
        return out

    try:
        parsed = json.loads(raw)
    except ValueError:
        out["warning"] = "agy agentview --remote-agent returned non-JSON output; failing open."
        return out

    raw_sessions: list[Any] = []
    if isinstance(parsed, list):
        raw_sessions = parsed
    elif isinstance(parsed, dict):
        for key in ("sessions", "conversations", "agents", "items"):
            if isinstance(parsed.get(key), list):
                raw_sessions = parsed[key]
                break
        else:
            raw_sessions = [parsed]

    sessions: list[dict[str, Any]] = []
    for entry in raw_sessions[:MAX_RING4A_SESSIONS]:
        if isinstance(entry, Mapping):
            sessions.append({
                "id": str(entry.get("id") or entry.get("conversation_id") or entry.get("session_id") or "")[:64],
                "title": str(entry.get("title") or entry.get("summary") or entry.get("name") or "Remote Agent")[:80],
                "status": str(entry.get("status") or entry.get("state") or "running").lower()[:24],
                "repo": str(entry.get("repo") or entry.get("repository") or "")[:80],
                "branch_or_pr": str(entry.get("branch_or_pr") or entry.get("pr_url") or entry.get("branch") or "")[:120] or None,
            })
    out["available"] = True
    out["sessions"] = sessions
    return out


def _resolve_ring4a(
    embedded_4a: dict[str, Any] | None,
    watchtower_state_dir: Path,
    live_probe_result: dict[str, Any] | None,
) -> dict[str, Any]:
    """Select Ring 4A visibility from live probe > fleet_nodes.json > sidecar cache > empty fail-open."""
    if live_probe_result is not None and (live_probe_result.get("available") or live_probe_result.get("sessions")):
        return {
            "available": bool(live_probe_result.get("available")),
            "source": str(live_probe_result.get("source") or "live_probe"),
            "sessions": list(live_probe_result.get("sessions") or ())[:MAX_RING4A_SESSIONS],
            "warning": live_probe_result.get("warning"),
        }
    if isinstance(embedded_4a, Mapping):
        raw_s = embedded_4a.get("sessions") if isinstance(embedded_4a.get("sessions"), list) else []
        cleaned = [dict(s) for s in raw_s[:MAX_RING4A_SESSIONS] if isinstance(s, Mapping)]
        return {
            "available": bool(embedded_4a.get("available")),
            "source": "fleet_nodes",
            "sessions": cleaned,
            "warning": str(embedded_4a.get("warning") or "")[:180] or None,
        }
    cache_path = watchtower_state_dir / "cloud_4a_cache.json"
    if cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(cached, dict):
                raw_s = cached.get("sessions") if isinstance(cached.get("sessions"), list) else []
                return {
                    "available": bool(cached.get("available", bool(raw_s))),
                    "source": "cache",
                    "sessions": [dict(s) for s in raw_s[:MAX_RING4A_SESSIONS] if isinstance(s, Mapping)],
                    "warning": str(cached.get("warning") or "")[:180] or None,
                }
        except (OSError, ValueError):
            pass
    warn = live_probe_result.get("warning") if isinstance(live_probe_result, Mapping) else None
    return {"available": False, "source": "none", "sessions": [], "warning": warn}


def build_cache_ttl_summary(
    parsed_by_cid: Mapping[str, Mapping[str, Any]], *, now_ts: float,
    max_3p_idle_seconds: float = DEFAULT_MAX_3P_IDLE_SECONDS,
) -> dict[str, Any]:
    """Compute live 3P `300s`-TTL countdown and `fork` cold-prefill cost estimate from active transcripts."""
    cutoff_24h, eff_max_3p_idle = now_ts - 86400.0, max(0.0, float(max_3p_idle_seconds))
    tp_sessions: list[dict[str, Any]] = []
    fork_candidates: list[tuple[float, str, str, str, int]] = []
    for cid, info in parsed_by_cid.items():
        if not isinstance(info, Mapping):
            continue
        model = str(info.get("model") or "").strip()
        ctx_tokens = max(0, int(info.get("latest_context_tokens") or 0))
        step_ts = float(info.get("last_model_ts") or info.get("last_ts") or 0.0)
        if step_ts < cutoff_24h:
            continue
        title = str(info.get("first_title") or cid[:12]).strip()[:64]
        is_stale_3p = False
        if model:
            ttl = compute_3p_cache_ttl(model, step_ts, now_ts, ctx_tokens)
            if ttl is not None:
                if float(ttl.get("elapsed_seconds") or 0.0) <= eff_max_3p_idle:
                    tp_sessions.append({**ttl, "cid": cid, "title": title})
                else:
                    is_stale_3p = True
        if ctx_tokens > 0 and model and not is_stale_3p:
            fork_candidates.append((step_ts, cid, title, model, ctx_tokens))

    tp_sessions.sort(key=lambda item: float(item.get("elapsed_seconds") or 0.0))
    tp_sessions = tp_sessions[:MAX_THIRD_PARTY_SESSIONS]
    primary_tp = tp_sessions[0] if tp_sessions else None
    fork_cold: dict[str, Any] | None = None
    if primary_tp is not None and int(primary_tp.get("context_tokens") or 0) > 0:
        est = estimate_fork_cold_prefill(str(primary_tp.get("model") or ""), int(primary_tp["context_tokens"]))
        fork_cold = {**est, "cid": primary_tp["cid"], "title": primary_tp["title"]}
    elif fork_candidates:
        fork_candidates.sort(key=lambda tup: tup[0], reverse=True)
        _, f_cid, f_title, f_model, f_tok = fork_candidates[0]
        fork_cold = {**estimate_fork_cold_prefill(f_model, f_tok), "cid": f_cid, "title": f_title}
    return {"third_party_ttl": primary_tp, "third_party_sessions": tp_sessions, "fork_cold_prefill": fork_cold}


def scan_anchor_ledgers(
    jobs: Sequence[Mapping[str, Any]],
    *,
    workspace_root: Path | None = None,
    home_dir: Path | None = None,
) -> dict[str, Any]:
    """Aggregate Gate 2 harvest outcomes from `jobs.db` and workspace `.agents/artifacts/fleet/harvest_*.md`."""
    ledgers_by_key: dict[str, dict[str, Any]] = {}
    pending_harvest = 0

    for job in jobs:
        h = job.get("harvest") if isinstance(job.get("harvest"), Mapping) else {}
        h_status = str(h.get("status") or "none")
        if h_status == "pending":
            pending_harvest += 1
        elif h_status in ("pass", "fail"):
            lpath = str(h.get("ledger_path") or "")
            key = lpath or f"job:{job.get('job_id', '')}"
            ledgers_by_key[key] = {
                "job_id": str(job.get("job_id") or ""),
                "target": str(job.get("branch_or_pr") or job.get("target") or ""),
                "gate2_passed": bool(h.get("gate2_passed")),
                "ledger_path": lpath or None,
                "harvested_at": str(h.get("harvested_at") or job.get("updated_at") or ""),
            }

    if workspace_root is not None:
        art_dir = workspace_root / ".agents" / "artifacts" / "fleet"
        if art_dir.is_dir():
            files = sorted(art_dir.glob("harvest_*.md"), key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)
            for md_path in files[:MAX_ANCHOR_LEDGERS]:
                anon_path = _scrub_path(str(md_path), home_dir=home_dir, max_len=200)
                if anon_path in ledgers_by_key:
                    continue
                try:
                    head = md_path.read_text(encoding="utf-8", errors="replace")[:2048]
                except OSError:
                    continue
                m_ver = _LEDGER_VERDICT_RE.search(head)
                if not m_ver:
                    continue
                m_gen = _LEDGER_GENERATED_RE.search(head)
                m_src = _LEDGER_SOURCE_RE.search(head)
                ledgers_by_key[anon_path] = {
                    "job_id": md_path.stem.removeprefix("harvest_"),
                    "target": m_src.group(1) if m_src else md_path.stem,
                    "gate2_passed": m_ver.group(1).upper() == "PASS",
                    "ledger_path": anon_path,
                    "harvested_at": m_gen.group(1) if m_gen else "",
                }

    ledgers = sorted(
        ledgers_by_key.values(),
        key=lambda item: str(item.get("harvested_at") or ""),
        reverse=True,
    )[:MAX_ANCHOR_LEDGERS]
    g2_pass = sum(1 for item in ledgers if item.get("gate2_passed") is True)
    g2_fail = sum(1 for item in ledgers if item.get("gate2_passed") is False)
    return {
        "total_harvests": len(ledgers),
        "gate2_passed": g2_pass,
        "gate2_failed": g2_fail,
        "pending_harvest": pending_harvest,
        "latest": ledgers[0] if ledgers else None,
        "ledgers": ledgers,
    }


def collect_watchtower_fleet_cloud(
    *,
    watchtower_state_dir: Path,
    now_ts: float,
    parsed_by_cid: Mapping[str, Mapping[str, Any]] = (),
    explicit_fleet_nodes_path: str | Path | None = None,
    explicit_jobs_db_path: str | Path | None = None,
    explicit_board_db_path: str | Path | None = None,
    explicit_broker_file_path: str | Path | None = None,
    app_data_roots: Sequence[str | Path] | None = None,
    workspace_root: Path | None = None,
    home_dir: Path | None = None,
    state_dir_is_explicit: bool = False,
    home_dir_is_explicit: bool = False,
    ring4a_probe_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the unified `watchtower.fleet_cloud.v1` live snapshot (strictly fail-open & zero fakes)."""
    nodes_path = resolve_fleet_nodes_path(
        watchtower_state_dir, explicit_path=explicit_fleet_nodes_path, state_dir_is_explicit=state_dir_is_explicit,
    )
    nodes_present, snap = load_fleet_nodes_snapshot(nodes_path, now_ts=now_ts, home_dir=home_dir)
    jobs_path = resolve_watchtower_jobs_db_path(
        explicit_path=explicit_jobs_db_path, home_dir=home_dir, home_dir_is_explicit=home_dir_is_explicit,
    )
    jobs_present, jobs = load_fleet_jobs_readonly(jobs_path, home_dir=home_dir)
    board_summary = load_fleet_board_summary(
        explicit_board_db_path, home_dir=home_dir, home_dir_is_explicit=home_dir_is_explicit, now_ts=now_ts,
    )
    board_http_url = load_live_board_http_url(explicit_broker_file_path, home_dir=home_dir, home_dir_is_explicit=home_dir_is_explicit)
    sub_swarms = load_local_subswarms_summary(
        app_data_roots=app_data_roots, home_dir=home_dir, home_dir_is_explicit=home_dir_is_explicit, now_ts=now_ts,
    )
    ring4a = _resolve_ring4a(snap.get("embedded_4a"), watchtower_state_dir, ring4a_probe_result)
    nodes, vtargets = list(snap.get("nodes") or ()), list(snap.get("virtual_targets") or ())
    quota = snap.get("quota") or _normalize_quota(None)
    cache_ttl = build_cache_ttl_summary(parsed_by_cid if isinstance(parsed_by_cid, Mapping) else {}, now_ts=now_ts)
    anchor_ledger = scan_anchor_ledgers(jobs, workspace_root=workspace_root, home_dir=home_dir)
    reachable_nodes = sum(1 for n in nodes if n.get("reachable"))
    ring4a_sessions = len(ring4a.get("sessions") or ())
    return {
        "schema_version": FLEET_CLOUD_SCHEMA_VERSION,
        "configured": bool(nodes or vtargets or jobs or ring4a_sessions),
        "generated_at": snap.get("generated_at"), "snapshot_age_s": snap.get("snapshot_age_s"),
        "snapshot_stale": bool(snap.get("snapshot_stale", False)), "anchor": str(snap.get("anchor") or ""),
        "sources": {
            "fleet_nodes_present": nodes_present, "jobs_db_present": jobs_present,
            "board_db_present": bool(board_summary.get("available")), "subswarms_present": bool(sub_swarms.get("available")),
            "ring4a_available": bool(ring4a.get("available")), "ring4a_source": str(ring4a.get("source") or "none"),
        },
        "summary": {
            "total_nodes": len(nodes), "reachable_nodes": reachable_nodes, "unreachable_nodes": len(nodes) - reachable_nodes,
            "virtual_targets_enabled": sum(1 for vt in vtargets if vt.get("enabled", True)),
            "total_jobs": len(jobs), "active_jobs": sum(1 for j in jobs if not j.get("terminal")),
            "ring3_jobs": sum(1 for j in jobs if j.get("ring") == "ring3"), "ring4a_sessions": ring4a_sessions,
            "ring4b_jobs": sum(1 for j in jobs if j.get("ring") == "ring4b"),
            "tokens_used_total": sum(int(j.get("tokens_used") or 0) for j in jobs),
            "gate2_passed": anchor_ledger["gate2_passed"], "gate2_failed": anchor_ledger["gate2_failed"],
            "active_fleets": board_summary["active_fleets"], "active_subswarms": sub_swarms["active_subswarms"],
            "active_subworkers": sub_swarms["active_subworkers"],
        },
        "board_http_url": board_http_url,
        "board_summary": board_summary, "sub_swarms": sub_swarms, "nodes": nodes, "virtual_targets": vtargets,
        "jobs": jobs, "ring4a": ring4a, "quota": quota, "cache_ttl": cache_ttl,
        "anchor_ledger": anchor_ledger, "empty_guidance": FLEET_EMPTY_GUIDANCE,
    }


__all__ = [
    "DEFAULT_MAX_3P_IDLE_SECONDS", "FLEET_CLOUD_SCHEMA_VERSION", "FLEET_EMPTY_GUIDANCE", "MAX_ANCHOR_LEDGERS", "MAX_FLEET_JOBS",
    "MAX_FLEET_NODES", "MAX_RING4A_SESSIONS", "MAX_SUBSWARMS", "Ring4ARunner", "STALE_EMPTY_FLEET_SECONDS",
    "build_cache_ttl_summary", "collect_watchtower_fleet_cloud", "load_fleet_board_summary",
    "load_fleet_jobs_readonly", "load_fleet_nodes_snapshot", "load_live_board_http_url", "load_local_subswarms_summary",
    "probe_ring4a_sessions", "resolve_fleet_nodes_path", "resolve_watchtower_board_db_path",
    "resolve_watchtower_broker_path", "resolve_watchtower_jobs_db_path", "scan_anchor_ledgers",
]
