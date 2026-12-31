# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Watchtower v2 strictly read-only scanners for transcripts, Git repos, OpenCode, and host health."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from typing import Any, Iterable

from harness.delivery.projects import _uri_to_local_path, list_registered_projects
from harness.trajectory.transcript_reader import find_transcript_path
from harness.utils.sqlite import open_readonly_sqlite
from harness.watchtower.metrics import TranscriptMetricsCache, aggregate_24h_metrics, fmt_age, parse_iso, safe_mtime

ACTIVE_WIP_GRACE_S, RETIRE_IDLE_S, TELEMETRY_LAG_WARN_S = 45 * 60, 90 * 60, 3600
DISK_MIN_FREE_GB, DISK_MIN_FREE_PCT = 15.0, 8.0
CRITICAL_SYSTEMD_PREFIXES = ("agyis-", "opencode", "antigravity")
_RUNNING_STATES = frozenset({"RUN_STATE_RUNNING", "CASCADE_RUN_STATUS_RUNNING", "RUNNING"})
_CONFLICT_XY = frozenset({"DD", "AU", "UD", "UA", "DU", "AA", "UU"})
_AHEAD_RE = re.compile(r"\[ahead\s+(\d+)")
_MAX_DIRTY_MTIME_PROBES = 64
_MAX_REPO_SCAN_WORKERS = 8
_SQL_IN_CHUNK = 500
SKIP_DIRS = frozenset({
    ".git", "node_modules", ".venv", "venv", "target", "dist",
    "build", ".next", "__pycache__", ".cache", ".dirtyroom",
})


def resolve_watchtower_state_dir(state_dir: str | Path | None = None) -> Path:
    """Resolve Watchtower state directory with env overrides and XDG fallback."""
    if state_dir is not None and str(state_dir).strip():
        return Path(str(state_dir).strip()).expanduser()
    if env_wt := os.environ.get("WATCHTOWER_STATE_DIR", "").strip():
        return Path(env_wt).expanduser()
    if env_state := os.environ.get("AGYIS_HARNESS_STATE_DIR", "").strip():
        return Path(env_state).expanduser() / "watchtower"
    return Path.home() / ".local" / "share" / "agyis" / "watchtower"


def discover_repo_roots(
    repo_roots: Iterable[str | Path] | None = None, config_dir: str | Path | None = None
) -> list[Path]:
    """Discover watched Git repo roots from explicit args or env + registered Antigravity projects."""
    candidates: list[Path] = []
    if repo_roots is not None:
        candidates = [Path(str(item).strip()).expanduser() for item in repo_roots if item is not None and str(item).strip()]
    else:
        if env_raw := os.environ.get("WATCHTOWER_REPO_ROOTS", "").strip():
            candidates.extend(Path(part.strip()).expanduser() for part in env_raw.split(os.pathsep) if part.strip())
        for proj in list_registered_projects(config_dir=config_dir):
            candidates.extend(Path(p) for uri in (proj.get("folder_uris") or ()) if (p := _uri_to_local_path(uri)))

    deduped, seen = [], set()
    for path in candidates:
        try:
            key = str(path.resolve())
        except OSError:
            key = str(path)
        if key not in seen:
            seen.add(key)
            deduped.append(path)
    return deduped


def _anonymize_home_path(raw_path: str, home_dir: Path | None = None) -> str:
    """Replace the active home directory prefix with ~/ for display hygiene."""
    if not raw_path:
        return ""
    norm_raw = raw_path.replace("\\", "/")
    home = home_dir or Path.home()
    prefixes: set[str] = {str(home).replace("\\", "/").rstrip("/")}
    try:
        prefixes.add(str(home.resolve()).replace("\\", "/").rstrip("/"))
    except OSError:
        pass
    is_win = sys.platform == "win32"
    raw_cmp = norm_raw.lower() if is_win else norm_raw
    for pfx in sorted(prefixes, key=len, reverse=True):
        if not pfx:
            continue
        pfx_cmp = pfx.lower() if is_win else pfx
        if raw_cmp == pfx_cmp:
            return "~"
        if raw_cmp.startswith(pfx_cmp + "/"):
            return "~/" + norm_raw[len(pfx) + 1 :]
    return raw_path


def _run_git(repo: str, args: list[str]) -> str:
    """Run a strictly read-only git query with --no-optional-locks and a tight timeout."""
    return subprocess.check_output(
        ["git", "--no-optional-locks", "-C", repo, *args],
        stderr=subprocess.DEVNULL, text=True, timeout=3,
    ).strip()


def _lineage_depth(cid: str, parsed_by_cid: dict[str, dict[str, Any]]) -> int:
    """Compute cycle-safe [CROSSTALK-V1] generation depth capped at 12."""
    depth, seen, cur = 1, {cid}, cid
    while depth < 12:
        info = parsed_by_cid.get(cur)
        src = info.get("crosstalk_from") if info else None
        if not src or src in seen or src not in parsed_by_cid:
            break
        seen.add(src)
        depth += 1
        cur = src
    return depth


def _collect_parsed_transcripts(
    brain_dir: Path | None, tx_cache: TranscriptMetricsCache, now_ts: float,
    ls_convs: dict[str, Any], errors: list[str] | None,
) -> tuple[dict[str, dict[str, Any]], float]:
    """Scan brain_dir transcripts via bounded cache and return (parsed_by_cid, newest_tx_ts)."""
    cut_48h, parsed_by_cid, newest_tx_ts = now_ts - 48 * 3600, {}, 0.0
    if brain_dir is None or not brain_dir.is_dir():
        return parsed_by_cid, newest_tx_ts
    for p in brain_dir.iterdir():
        if not p.is_dir():
            continue
        compact_tf = p / ".system_generated" / "logs" / "transcript.jsonl"
        tf = compact_tf if compact_tf.is_file() else find_transcript_path(p)[0]
        if tf is None or not tf.is_file():
            continue
        try:
            mt = tf.stat().st_mtime
        except OSError:
            continue
        newest_tx_ts = max(newest_tx_ts, mt)
        if mt < cut_48h and p.name not in ls_convs:
            continue
        try:
            parsed_by_cid[p.name] = tx_cache.get_or_parse(p.name, tf, now_ts=now_ts)
        except OSError as exc:
            if errors is not None:
                errors.append(f"tx:{p.name[:8]}:{exc}")
    return parsed_by_cid, newest_tx_ts


def _load_conversation_summaries_db(brain_dir: Path | None, cids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Batch-load canonical titles, parent IDs, and live run status from conversation_summaries.db (RO, fail-open)."""
    if brain_dir is None:
        return {}
    db_path = brain_dir.parent / "conversation_summaries.db"
    cid_list = [c for c in cids if c]
    if not cid_list or not db_path.is_file():
        return {}
    out: dict[str, dict[str, Any]] = {}
    con: sqlite3.Connection | None = None
    try:
        con = open_readonly_sqlite(db_path, timeout=0.5, row_factory=False)
        for start in range(0, len(cid_list), _SQL_IN_CHUNK):
            chunk = cid_list[start : start + _SQL_IN_CHUNK]
            ph = ",".join("?" for _ in chunk)
            sql = (
                "SELECT conversation_id, title, agent_name, parent_conversation_id, step_count, status "
                f"FROM conversation_summaries WHERE conversation_id IN ({ph})"
            )
            for row in con.execute(sql, chunk).fetchall():
                cid = str(row[0] or "").strip()
                if cid:
                    out[cid] = {
                        "title": str(row[1] or "").strip(),
                        "agent_name": str(row[2] or "").strip(),
                        "parent_conversation_id": str(row[3] or "").strip(),
                        "step_count": int(row[4] or 0),
                        "status": str(row[5] or "").strip(),
                    }
    except (sqlite3.Error, OSError, ValueError):
        return out
    finally:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass
    return out


def _is_running_state(raw_state: Any) -> bool:
    return str(raw_state or "").strip().upper() in _RUNNING_STATES


def _classify_thread_item(
    cid: str, info: dict[str, Any] | None, ls_entry: dict[str, Any],
    now_ts: float, gen: int, is_superseded: bool,
    summary_entry: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Classify a single conversation thread into p0/p1/p2/retired triage item."""
    sum_entry = summary_entry or {}
    upd_ts = max(info["last_ts"] if info else 0.0, parse_iso(ls_entry.get("update_time")) or 0.0)
    age = max(0.0, now_ts - upd_ts)
    is_running = _is_running_state(ls_entry.get("run_state")) or _is_running_state(sum_entry.get("status"))
    if age > 36 * 3600 and not is_running:
        return None
    title = str(
        ls_entry.get("title")
        or sum_entry.get("title")
        or (info["first_title"] if info else "")
        or cid[:12]
    ).strip()
    is_recent = is_running or age < RETIRE_IDLE_S
    awaiting = bool(info and info["awaiting_answer"]) and not is_superseded and is_recent
    rec_err = bool(info and info["recent_error"]) and not is_superseded and is_recent
    stalled = is_running and info is not None and (now_ts - info["last_ts"]) >= 900 and not is_superseded
    gen_tag = f"Gen {gen}" if gen > 1 else ""
    steps = max(info["total_steps"] if info else 0, int(sum_entry.get("step_count") or 0))

    if is_superseded:
        tier, badge, sub = "retired", "HANDED OFF", "Superseded via [CROSSTALK-V1] successor"
    elif awaiting or rec_err or stalled:
        reasons = [r for r, flag in (("ASK", awaiting), ("ERR", rec_err), ("STALL", stalled)) if flag]
        tier, badge = "p0", f"P0 · {'/'.join(reasons)}"
        sub = "Operator input or recovery needed" + (f" · {gen_tag}" if gen_tag else "")
    elif is_running or age < 35 * 60:
        tier = "p1"
        badge = "P1 · RUN" if is_running else (f"P1 · {gen_tag}" if gen_tag else "P1 · ACTIVE")
        sub = f"Antigravity · {steps} steps" + (f" · {gen_tag} chain" if gen_tag else "")
    elif age < RETIRE_IDLE_S:
        tier, badge, sub = "p2", "P2 · COOL", f"Cooling · {steps} steps" + (f" · {gen_tag}" if gen_tag else "")
    else:
        tier, badge, sub = "retired", "RETIRED", f"Settled · {steps} steps" + (f" · {gen_tag}" if gen_tag else "")

    return {
        "id": f"thread:{cid}", "kind": "thread", "tier": tier, "badge": badge, "title": title[:64],
        "sub": sub, "age_s": int(age), "age": fmt_age(age), "href": f"conversation://{cid}", "gen": gen, "superseded": is_superseded,
    }


def scan_transcripts_and_lineage(
    brain_dir: Path | None, tx_cache: TranscriptMetricsCache, now_ts: float, ls_catalog: dict[str, Any],
    exclude_cids: set[str] | frozenset[str] | None = None, errors: list[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any], float]:
    """Scan transcripts, build [CROSSTALK-V1] lineage graph, and aggregate 24h metrics."""
    ls_convs = ls_catalog.get("conversations", {}) if isinstance(ls_catalog.get("conversations"), dict) else {}
    parsed_by_cid, newest_tx_ts = _collect_parsed_transcripts(brain_dir, tx_cache, now_ts, ls_convs, errors)
    summaries_by_cid = _load_conversation_summaries_db(brain_dir, set(parsed_by_cid.keys()) | set(ls_convs.keys()))

    children_map: dict[str, list[str]] = {}
    for cid, info in parsed_by_cid.items():
        src = info.get("crosstalk_from")
        if src and src != cid:
            children_map.setdefault(src, []).append(cid)
    superseded_cids = {src for src, kids in children_map.items() if any(k in parsed_by_cid for k in kids)}

    def _is_sub(cid: str, info: dict[str, Any] | None) -> bool:
        if info and info.get("is_subagent"):
            return True
        pid = str((summaries_by_cid.get(cid) or {}).get("parent_conversation_id") or "").strip()
        return bool(pid and pid != cid)

    ls_captured = float(ls_catalog.get("captured_ts") or 0)
    if ls_convs:
        candidate_cids = set(ls_convs.keys()) | {
            cid for cid, info in parsed_by_cid.items()
            if not _is_sub(cid, info) and info.get("first_ts", 0) > ls_captured + 5 and (info["first_title"] or (summaries_by_cid.get(cid) or {}).get("title"))
        }
    else:
        candidate_cids = {
            cid for cid, info in parsed_by_cid.items()
            if not _is_sub(cid, info) and (info["first_title"] or (summaries_by_cid.get(cid) or {}).get("title"))
        }

    excluded, thread_items = set(exclude_cids or ()), []
    for cid in candidate_cids:
        if cid in excluded:
            continue
        info, ls_entry = parsed_by_cid.get(cid), ls_convs.get(cid, {})
        if (not info and not ls_entry) or (_is_sub(cid, info) and cid not in ls_convs):
            continue
        item = _classify_thread_item(
            cid, info, ls_entry, now_ts, _lineage_depth(cid, parsed_by_cid), cid in superseded_cids,
            summary_entry=summaries_by_cid.get(cid),
        )
        if item is not None:
            thread_items.append(item)

    max_gen = max((int(i.get("gen", 1)) for i in thread_items), default=1)
    return thread_items, aggregate_24h_metrics(parsed_by_cid, now_ts, max_gen=max_gen), newest_tx_ts


def _discover_git_repos(repo_roots: Iterable[Path]) -> dict[str, str]:
    """Walk repo roots (depth <= 3) and deduplicate Git repos by common git dir."""
    by_common: dict[str, str] = {}
    for root in repo_roots:
        if not root.is_dir():
            continue
        for dirpath, dirnames, _ in os.walk(root):
            rel_depth = len(Path(dirpath).relative_to(root).parts)
            p = Path(dirpath)
            git_entry = p / ".git"
            if ".git" in dirnames and git_entry.is_dir():
                try:
                    common = os.path.normcase(str(git_entry.resolve()))
                except OSError:
                    common = os.path.normcase(str(git_entry))
                by_common[common] = dirpath
            elif git_entry.is_file():
                try:
                    raw_common = _run_git(dirpath, ["rev-parse", "--path-format=absolute", "--git-common-dir"])
                    if raw_common:
                        try:
                            common = os.path.normcase(str(Path(raw_common).resolve()))
                        except OSError:
                            common = os.path.normcase(raw_common)
                        if common not in by_common:
                            by_common[common] = dirpath
                except (subprocess.SubprocessError, OSError):
                    pass
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and rel_depth < 3]
    return by_common


def _parse_porcelain_path(raw_path: str) -> str:
    """Extract filesystem path from a git status --porcelain line payload."""
    path_str = raw_path.strip()
    if " -> " in path_str:
        path_str = path_str.rsplit(" -> ", 1)[1].strip()
    if len(path_str) >= 2 and path_str[0] == '"' and path_str[-1] == '"':
        path_str = path_str[1:-1]
    return path_str


def _parse_porcelain_v1_branch(raw_status: str) -> tuple[str, int, int, int, int, list[str]]:
    """Parse `git status --porcelain=v1 -b` into (branch, unpushed, conflicts, tracked_dirty, untracked, paths)."""
    branch = ""
    unpushed = 0
    conflicts = 0
    tracked_dirty = 0
    untracked = 0
    dirty_paths: list[str] = []

    for line in raw_status.splitlines():
        if not line:
            continue
        if line.startswith("## "):
            hdr = line[3:].strip()
            m_ahead = _AHEAD_RE.search(hdr)
            if m_ahead:
                unpushed = int(m_ahead.group(1))
            if hdr.startswith("No commits yet on "):
                branch = hdr[len("No commits yet on ") :].strip()
            elif hdr.startswith("HEAD (no branch)"):
                branch = "HEAD"
            else:
                branch = hdr.split("...", 1)[0].split(" ", 1)[0].strip()
            continue
        if len(line) < 3:
            continue
        xy = line[:2]
        if xy in _CONFLICT_XY:
            conflicts += 1
        elif xy == "??":
            untracked += 1
        else:
            tracked_dirty += 1
        if len(dirty_paths) < _MAX_DIRTY_MTIME_PROBES:
            rel = _parse_porcelain_path(line[3:])
            if rel:
                dirty_paths.append(rel)
    return branch, unpushed, conflicts, tracked_dirty, untracked, dirty_paths


def _latest_dirty_mtime(repo: Path, rel_paths: Iterable[str]) -> float:
    """Return newest mtime across dirty/untracked paths inside repo."""
    newest = 0.0
    for rel in rel_paths:
        mt = safe_mtime(repo / rel)
        if mt > newest:
            newest = mt
    return newest


def _count_unmerged_worktrees(repo: str, branch: str, head_sha: str, common_dir: Path) -> tuple[int, float]:
    """Count secondary worktrees with uncommitted changes or unmerged commits, returning (count, newest_mtime)."""
    if not (common_dir / "worktrees").is_dir():
        return 0, 0.0
    wt_paths = [
        ln.split(" ", 1)[1]
        for ln in _run_git(repo, ["worktree", "list", "--porcelain"]).splitlines()
        if ln.startswith("worktree ")
    ]
    base_ref = branch if branch in ("main", "master", "develop") else head_sha
    unmerged = 0
    newest_wt_ts = 0.0
    repo_real = os.path.realpath(repo)
    for wp in wt_paths:
        if os.path.realpath(wp) == repo_real:
            continue
        try:
            st_lines = [ln for ln in _run_git(wp, ["status", "--porcelain"]).splitlines() if ln.strip()]
            wdirty = len(st_lines)
            if wdirty > 0:
                wt_paths_rel = [_parse_porcelain_path(ln[3:]) for ln in st_lines[:_MAX_DIRTY_MTIME_PROBES] if len(ln) >= 3]
                newest_wt_ts = max(newest_wt_ts, safe_mtime(Path(wp)), _latest_dirty_mtime(Path(wp), wt_paths_rel))
            ahead = int(_run_git(wp, ["rev-list", "--count", f"{base_ref}..HEAD"]) or 0) if base_ref else 0
            if wdirty > 0 or ahead > 0:
                unmerged += 1
        except (subprocess.SubprocessError, ValueError):
            unmerged += 1
    return unmerged, newest_wt_ts


def _inspect_single_repo(
    repo: str, now_ts: float, cut_24h: int, home_dir: Path | None, common_dir: str = "",
) -> tuple[dict[str, Any] | None, tuple[str, Path] | None, int]:
    """Inspect one Git repository read-only with Strict P0 / true dirty-file mtime classification."""
    try:
        log_out = _run_git(repo, ["log", "-1", "--format=%h|%H|%ct|%s"])
        head, head_sha, ct_str, subject = log_out.split("|", 3)
        commit_ts = int(ct_str)
        age = max(0.0, now_ts - commit_ts)
        status_raw = _run_git(repo, ["status", "--porcelain=v1", "-b"])
        branch, unpushed, conflicts, tracked_dirty, untracked, dirty_paths = _parse_porcelain_v1_branch(status_raw)
        if not branch:
            branch = _run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"])
        commits_24h = (
            int(_run_git(repo, ["rev-list", "--count", f"--since={cut_24h}", "HEAD"]) or 0)
            if commit_ts >= cut_24h
            else 0
        )
        eff_common = Path(common_dir) if common_dir else (Path(repo) / ".git")
        unmerged_wts, wt_activity_ts = _count_unmerged_worktrees(repo, branch, head_sha, eff_common)
    except (subprocess.SubprocessError, ValueError, OSError):
        return None, None, 0

    repo_path = Path(repo)
    head_log = eff_common / "logs" / "HEAD"
    index_path = eff_common / "index"
    dirty_total = conflicts + tracked_dirty + untracked
    has_tracked_wip = (conflicts > 0 or tracked_dirty > 0 or unpushed > 0 or unmerged_wts > 0)

    dirty_mtime = _latest_dirty_mtime(repo_path, dirty_paths) if dirty_paths else 0.0
    latest_activity_ts = max(
        float(commit_ts),
        safe_mtime(repo_path),
        safe_mtime(head_log),
        safe_mtime(index_path) if dirty_total > 0 else 0.0,
        dirty_mtime,
        wt_activity_ts,
    )
    idle_s = max(0.0, now_ts - latest_activity_ts)

    head_entry = (repo_path.name, head_log) if head_log.is_file() and (age < 72 * 3600 or idle_s < 72 * 3600 or dirty_total > 0) else None
    if conflicts == 0:
        if not has_tracked_wip and untracked == 0 and idle_s > 48 * 3600:
            return None, head_entry, commits_24h
        if idle_s > 72 * 3600:
            return None, head_entry, commits_24h

    short_repo = _anonymize_home_path(repo, home_dir=home_dir)
    bits = [
        b for b in (
            f"{conflicts} conflict" if conflicts else "",
            f"{tracked_dirty} dirty" if tracked_dirty else "",
            f"{untracked} untracked" if untracked else "",
            f"{unpushed} unpushed" if unpushed else "",
            f"{unmerged_wts} unmerged wt" if unmerged_wts else "",
        ) if b
    ]

    if conflicts > 0:
        tier, badge, sub = "p0", "P0 · CONFLICT", f"{branch}@{head} · {', '.join(bits)}"
    elif (tracked_dirty > 0 or unpushed > 0 or unmerged_wts > 0) and idle_s >= ACTIVE_WIP_GRACE_S:
        tier = "p1"
        badge = "P1 · STALE WIP" if (tracked_dirty or unpushed) else "P1 · WT"
        sub = f"{branch}@{head} · {', '.join(bits)}"
    elif tracked_dirty > 0 or unpushed > 0 or unmerged_wts > 0 or (untracked > 0 and idle_s < ACTIVE_WIP_GRACE_S):
        tier, badge, sub = "p1", "P1 · ACTIVE WIP", f"{branch}@{head} · {', '.join(bits)}"
    elif untracked > 0:
        tier, badge, sub = "p2", "P2 · UNTRACKED", f"{branch}@{head} · {', '.join(bits)}"
    elif idle_s < 35 * 60:
        tier, badge, sub = "p1", "P1 · MOVED", f"{branch}@{head} · {subject[:44]}"
    elif idle_s < RETIRE_IDLE_S:
        tier, badge, sub = "p2", "P2 · COOL", f"{branch}@{head} · {subject[:44]}"
    else:
        tier, badge, sub = "retired", "SHIPPED", f"{branch}@{head} · clean · {subject[:40]}"

    item = {
        "id": f"repo:{short_repo}", "kind": "repo", "tier": tier, "badge": badge,
        "title": short_repo, "sub": sub, "age_s": int(idle_s), "age": fmt_age(idle_s), "href": f"file://{repo}",
    }
    return item, head_entry, commits_24h


def scan_repos(repo_roots: Iterable[Path], now_ts: float, *, home_dir: Path | None = None) -> tuple[list[dict[str, Any]], list[tuple[str, Path]], int]:
    """Scan Git repositories across roots read-only in parallel with Strict P0 classification."""
    items, repo_heads, commits_24h_total, cut_24h = [], [], 0, int(now_ts - 24 * 3600)
    discovered = sorted(_discover_git_repos(repo_roots).items(), key=lambda pair: pair[1])
    if not discovered:
        return items, repo_heads, commits_24h_total

    def _probe(pair: tuple[str, str]) -> tuple[dict[str, Any] | None, tuple[str, Path] | None, int]:
        common_dir, repo = pair
        return _inspect_single_repo(repo, now_ts, cut_24h, home_dir, common_dir=common_dir)

    if len(discovered) == 1:
        results = [_probe(discovered[0])]
    else:
        with ThreadPoolExecutor(max_workers=min(_MAX_REPO_SCAN_WORKERS, len(discovered))) as pool:
            results = list(pool.map(_probe, discovered))

    for item, head_entry, c24 in results:
        commits_24h_total += c24
        if head_entry is not None:
            repo_heads.append(head_entry)
        if item is not None:
            items.append(item)
    return items, repo_heads, commits_24h_total


def scan_opencode(opencode_db: Path | None, now_ts: float, errors: list[str], *, home_dir: Path | None = None) -> list[dict[str, Any]]:
    """Optionally read recent OpenCode sessions from SQLite in read-only mode."""
    items: list[dict[str, Any]] = []
    if opencode_db is None or not opencode_db.is_file():
        return items
    try:
        con = open_readonly_sqlite(opencode_db, timeout=0.5, row_factory=False)
        try:
            rows = con.execute(
                "SELECT id, title, directory, time_updated, parent_id FROM session_v2 WHERE time_updated >= ? ORDER BY time_updated DESC LIMIT 20",
                (int((now_ts - 36 * 3600) * 1000),),
            ).fetchall()
        finally:
            con.close()
    except sqlite3.Error as exc:
        if "no such table" not in str(exc).lower():
            errors.append(f"opencode:{exc}")
        return items

    for sid, title, directory, tu_ms, parent_id in rows:
        if parent_id:
            continue
        age = max(0.0, now_ts - ((tu_ms or 0) / 1000.0))
        short_dir = _anonymize_home_path(directory or "", home_dir=home_dir)
        is_non_git = bool(directory and Path(directory).is_dir() and not (Path(directory) / ".git").exists())
        tier, badge = ("p1", "P1 · OC") if age < 35 * 60 else (("p2", "P2 · OC") if age < RETIRE_IDLE_S else ("retired", "OC · IDLE"))
        items.append({
            "id": f"opencode:{sid}", "kind": "opencode", "tier": tier, "badge": badge,
            "title": f"OpenCode: {(title or sid)[:52]}", "sub": f"{short_dir} (non-git)" if is_non_git else short_dir,
            "age_s": int(age), "age": fmt_age(age), "href": f"file://{directory}" if directory else "",
        })
    return items


def _probe_telemetry_db(
    telemetry_db: Path | None, newest_tx_ts: float, default_target_project: str,
    health_info: dict[str, Any], errors: list[str],
) -> dict[str, Any] | None:
    """Check local telemetry.db ingestion lag against the newest transcript mtime."""
    if telemetry_db is None or not telemetry_db.is_file():
        return None
    try:
        con = open_readonly_sqlite(telemetry_db, timeout=0.5, row_factory=False)
        try:
            row = con.execute("SELECT MAX(end_time) FROM sessions").fetchone()
        finally:
            con.close()
    except sqlite3.Error as exc:
        if "no such table" not in str(exc).lower():
            errors.append(f"telemetry_db:{exc}")
        return None
    raw_end = row[0] if row else None
    max_end = float(raw_end) if isinstance(raw_end, (int, float)) else parse_iso(str(raw_end) if raw_end else None)
    if not max_end or newest_tx_ts <= max_end:
        return None
    lag = max(0.0, newest_tx_ts - max_end)
    health_info["telemetry_db_lag_s"] = int(lag)
    if lag < TELEMETRY_LAG_WARN_S:
        return None
    health_info["telemetry_db_ok"], lag_str = False, fmt_age(lag)
    if sys.platform == "darwin":
        service_label = "com.agyis.sync LaunchAgent"
    elif sys.platform == "win32":
        service_label = "agyis telemetry sync task"
    else:
        service_label = "agyis-sync.service"
    return {
        "id": "health:telemetry_db_stall", "kind": "health", "tier": "p0", "badge": "P0 · HEALTH",
        "title": "agyis telemetry.db ingestion stalled", "sub": f"Last session row {lag_str} behind latest transcript",
        "age_s": int(lag), "age": lag_str, "href": f"file://{telemetry_db}",
        "remediation": {
            "eligible": True, "target_project": default_target_project, "role": "investigator",
            "title": "Auto-Heal: agyis telemetry.db ingestion stalled",
            "summary": f"Watchtower v2 detected telemetry.db MAX(end_time) lagging {lag_str} behind active transcripts.",
            "task": f"Investigate why {service_label} is not ingesting recent transcripts into local telemetry.db; preserve dirty WIP and verify fresh ingestion.",
        },
    }


def _probe_systemd_units(default_target_project: str, health_info: dict[str, Any]) -> list[dict[str, Any]]:
    """Inspect failed critical systemd --user service units (Linux) or LaunchAgents (macOS)."""
    items: list[dict[str, Any]] = []
    if sys.platform == "win32":
        return items
    if sys.platform == "darwin":
        from harness.utils.launchd import CRITICAL_LAUNCHD_PREFIXES, list_failed_launchd_agents
        for label, code in list_failed_launchd_agents(CRITICAL_LAUNCHD_PREFIXES):
            health_info["failed_critical_units"].append(label)
            items.append({
                "id": f"env:launchd_failed:{label}", "kind": "env", "tier": "p0", "badge": "P0 · ENV",
                "title": f"launchd agent failed: {label} (exit {code})",
                "sub": "Critical macOS LaunchAgent exited non-zero — auto-heal eligible",
                "age_s": 0, "age": "now", "href": "",
                "remediation": {
                    "eligible": True, "target_project": default_target_project,
                    "role": "investigator", "title": f"Auto-Heal: failed macOS LaunchAgent {label}",
                    "summary": f"Watchtower v2 detected critical LaunchAgent {label} exited with status {code}.",
                    "task": f"Inspect `launchctl print gui/$(id -u)/{label}` and ~/Library/Logs/agyis/, remediate non-destructively, restart and verify healthy state.",
                },
            })
        return items
    try:
        failed_raw = subprocess.check_output(
            ["systemctl", "--user", "list-units", "--type=service", "--state=failed", "--no-pager", "--no-legend"],
            stderr=subprocess.DEVNULL, text=True, timeout=3,
        )
    except (subprocess.SubprocessError, OSError):
        return items
    extra_raw = os.environ.get("WATCHTOWER_CRITICAL_SYSTEMD_PREFIXES", "").strip()
    prefixes = (
        tuple(dict.fromkeys((*CRITICAL_SYSTEMD_PREFIXES, *(p.strip() for p in extra_raw.split(",") if p.strip()))))
        if extra_raw
        else CRITICAL_SYSTEMD_PREFIXES
    )
    for line in failed_raw.splitlines():
        parts = line.split()
        unit = (parts[1] if parts[0] in ("●", "*", "×") and len(parts) > 1 else parts[0]) if parts else ""
        if not unit or not any(unit.startswith(pfx) for pfx in prefixes):
            continue
        health_info["failed_critical_units"].append(unit)
        items.append({
            "id": f"env:systemd_failed:{unit}", "kind": "env", "tier": "p0", "badge": "P0 · ENV",
            "title": f"systemd service failed: {unit}", "sub": "Critical user daemon in failed state — auto-heal eligible",
            "age_s": 0, "age": "now", "href": "",
            "remediation": {
                "eligible": True, "target_project": default_target_project,
                "role": "investigator", "title": f"Auto-Heal: failed user service {unit}",
                "summary": f"Watchtower v2 detected critical systemd --user unit {unit} in failed state.",
                "task": f"Inspect `systemctl --user status {unit}` and journal logs, remediate non-destructively, restart and verify healthy state.",
            },
        })
    return items


def _probe_disk_pressure(home_dir: Path | None, default_target_project: str, health_info: dict[str, Any]) -> dict[str, Any] | None:
    """Check free space on the home filesystem against Watchtower thresholds."""
    try:
        usage = shutil.disk_usage(str(home_dir or Path.home()))
    except OSError:
        return None
    total_b, free_b = usage.total, usage.free
    free_gb, free_pct = round(free_b / (1024**3), 1), (round((free_b / total_b) * 100.0, 1) if total_b else 100.0)
    health_info["disk_free_gb"], health_info["disk_free_pct"] = free_gb, free_pct
    if free_gb >= DISK_MIN_FREE_GB and free_pct >= DISK_MIN_FREE_PCT:
        return None
    if sys.platform == "darwin":
        cache_hint = (
            "Run bounded storage-ops triage (Homebrew cache `brew cleanup`, ~/Library/Caches, docker/podman/build caches) "
            "and perform safe non-destructive cache hygiene."
        )
    elif sys.platform == "win32":
        cache_hint = (
            "Run bounded storage-ops triage (%TEMP%, uv/pip caches, Scoop/npm/build caches) "
            "and perform safe non-destructive cache hygiene."
        )
    else:
        if shutil.which("pacman"):
            pkg_hint = "pacman cache"
        elif shutil.which("apt-get") or shutil.which("apt"):
            pkg_hint = "apt cache"
        elif shutil.which("dnf"):
            pkg_hint = "dnf cache"
        else:
            pkg_hint = "package manager cache"
        cache_hint = (
            f"Run bounded storage-ops triage ({pkg_hint}, journald size, docker/build caches) "
            "and perform safe non-destructive cache hygiene."
        )
    return {
        "id": "env:disk_pressure", "kind": "env", "tier": "p0", "badge": "P0 · ENV",
        "title": f"Low disk space on home ({free_gb} GB / {free_pct}% free)",
        "sub": "Below Watchtower safety threshold (15 GB / 8%) — storage-ops triage eligible",
        "age_s": 0, "age": "now", "href": "",
        "remediation": {
            "eligible": True, "target_project": default_target_project, "role": "investigator",
            "title": f"Auto-Heal: disk space triage ({free_gb} GB free)",
            "summary": f"Watchtower v2 detected low free disk space ({free_gb} GB / {free_pct}% free).",
            "task": cache_hint,
        },
    }


def scan_health(
    now_ts: float, newest_tx_ts: float, telemetry_db: Path | None, errors: list[str], *,
    enable_systemd_probe: bool = True, enable_disk_probe: bool = True,
    home_dir: Path | None = None, default_target_project: str = "",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run telemetry DB freshness, systemd unit, and home disk pressure probes."""
    del now_ts
    health_info: dict[str, Any] = {
        "telemetry_db_lag_s": None, "telemetry_db_ok": True,
        "failed_critical_units": [], "disk_free_gb": None, "disk_free_pct": None,
    }
    items = [it for it in (_probe_telemetry_db(telemetry_db, newest_tx_ts, default_target_project, health_info, errors),) if it]
    if enable_systemd_probe:
        items.extend(_probe_systemd_units(default_target_project, health_info))
    if enable_disk_probe:
        disk_item = _probe_disk_pressure(home_dir, default_target_project, health_info)
        if disk_item is not None:
            items.append(disk_item)
    return items, health_info
