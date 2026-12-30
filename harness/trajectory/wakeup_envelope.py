# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Atomic CID-Scoped Pre-Compaction Wake-Up Envelope (Wave 3, Issue #162).

Leaf module persisting `.wakeup_<safe_cid>.json` inside `state_dir` (guarded by
a sibling `.wakeup_<safe_cid>.lock` via `fcntl.flock`) so `/compact`, `agyis
checkpoint prep [--note]`, post-compaction re-anchors, and `SessionStart` hooks
restore workspace/plan state and preserve live subagents with zero `/pause`.
"""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, Iterator, List, Optional, Union

from harness.subagents.liveness import (
    SubagentLivenessStatus,
    probe_subagent_liveness,
    resolve_active_root_conversation_id,
)
from harness.trajectory import compaction_checkpoint as _cc
from harness.utils.file_lock import acquire_file_lock, release_file_lock
from harness.utils.state import (
    atomic_write_json,
    get_state_dir,
    sanitize_conv_id,
    utc_now_iso,
)

MAX_WAKEUP_ENVELOPE_BYTES: int = 131_072
MAX_RE_HYDRATION_BYTES: int = 1536
WAKEUP_SCHEMA_VERSION: int = 2
_MAX_RE_WORKING_SET_ITEMS: int = 30
_LIVE_SUBAGENT_STATES: frozenset[str] = frozenset({"ACTIVE", "STALE", "PARKED"})


def get_wakeup_envelope_path(conv_id: str, state_dir: Optional[Path] = None) -> Path:
    """Returns canonical `.wakeup_<safe_cid>.json` path inside `state_dir` or `get_state_dir()`."""
    base = Path(state_dir) if state_dir is not None else get_state_dir()
    return base / f".wakeup_{sanitize_conv_id(conv_id)}.json"


def _get_wakeup_lock_path(conv_id: str, state_dir: Optional[Path] = None) -> Path:
    """Returns sibling `.wakeup_<safe_cid>.lock` path for flock synchronization."""
    base = Path(state_dir) if state_dir is not None else get_state_dir()
    return base / f".wakeup_{sanitize_conv_id(conv_id)}.lock"


@contextmanager
def _wakeup_lock(lock_path: Path) -> Iterator[None]:
    """Acquires an exclusive cross-platform advisory lock on `lock_path`, failing open on OSError."""
    lf = None
    locked = False
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lf = lock_path.open("a+", encoding="utf-8")
        deadline = time.monotonic() + 2.0
        while True:
            try:
                acquire_file_lock(lf.fileno(), nonblocking=True)
                locked = True
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.005)
    except OSError:
        pass
    try:
        yield
    finally:
        if lf is not None:
            if locked:
                try:
                    release_file_lock(lf.fileno())
                except OSError:
                    pass
            try:
                lf.close()
            except OSError:
                pass


def _resolve_conv_id(
    conv_id: Optional[str] = None,
    *,
    brain_dir: Optional[Union[Path, str]] = None,
    fallback_session: bool = False,
) -> Optional[str]:
    """Resolves non-default conversation ID, optionally falling back to 'session'."""
    if conv_id is not None:
        cleaned = str(conv_id).strip()
        if cleaned and cleaned != "default":
            return cleaned
        if not fallback_session:
            return None
    b_path = Path(brain_dir) if brain_dir is not None else None
    resolved = resolve_active_root_conversation_id(brain_dir=b_path)
    if resolved:
        r_clean = str(resolved).strip()
        if r_clean and r_clean != "default":
            return r_clean
    return "session" if fallback_session else None


def _read_bounded_envelope(path: Path) -> Optional[Dict[str, Any]]:
    """Reads `.wakeup_<cid>.json` safely within the 128 KiB bound, failing open on errors."""
    try:
        if not path.is_file():
            return None
        size = path.stat().st_size
        if not (0 < size <= MAX_WAKEUP_ENVELOPE_BYTES):
            return None
        parsed = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return parsed if isinstance(parsed, dict) else None
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return None


def _resolve_subagent_brain_dir(
    brain_dir: Optional[Union[Path, str]],
    eff_cid: str,
) -> Optional[Path]:
    """Normalizes a session-scoped brain_dir back to its parent brain root when needed."""
    if brain_dir is None:
        return None
    b_path = Path(brain_dir)
    if eff_cid and b_path.name == eff_cid:
        return b_path.parent
    return b_path


def _merge_live_subagents(
    ws: Path,
    eff_cid: str,
    brain_dir: Optional[Union[Path, str]] = None,
) -> List[Dict[str, Any]]:
    """Merges SubagentEntry context metrics with SubagentLivenessStatus without altering pause gates."""
    subagent_brain = _resolve_subagent_brain_dir(brain_dir, eff_cid)
    entries_by_cid: Dict[str, Any] = {}
    liveness_by_cid: Dict[str, SubagentLivenessStatus] = {}

    try:
        for entry in _cc.collect_active_subagents(ws, brain_dir=subagent_brain, session_id=eff_cid):
            cid = str(entry.conversation_id or "").strip()
            if cid and cid != eff_cid:
                entries_by_cid[cid] = entry
    except Exception as exc:
        sys.stderr.write(f"[AGYIS WAKEUP] Failed collecting active subagents: {exc}\n")

    try:
        for status in probe_subagent_liveness(workspace_dir=ws, brain_dir=subagent_brain, conv_id=eff_cid):
            cid = str(status.conversation_id or "").strip()
            if cid and cid != eff_cid:
                liveness_by_cid[cid] = status
    except Exception as exc:
        sys.stderr.write(f"[AGYIS WAKEUP] Failed probing subagent liveness: {exc}\n")

    ordered_cids = list(entries_by_cid.keys()) + [
        cid for cid in liveness_by_cid.keys() if cid not in entries_by_cid
    ]
    merged: List[Dict[str, Any]] = []
    for sub_cid in ordered_cids:
        entry = entries_by_cid.get(sub_cid)
        live = liveness_by_cid.get(sub_cid)
        liveness_state = live.liveness_state if live is not None else "ACTIVE"
        if liveness_state not in _LIVE_SUBAGENT_STATES:
            continue
        entry_role = str(entry.role).strip() if entry is not None and entry.role else ""
        live_role = str(live.role).strip() if live is not None and live.role else ""
        if entry_role and (entry_role.lower() != "subagent" or not live_role):
            eff_role = entry_role
        else:
            eff_role = live_role or entry_role or "subagent"

        merged.append({
            "conversation_id": sub_cid,
            "role": eff_role,
            "liveness_state": liveness_state,
            "is_parked": bool(live.is_parked) if live is not None else (liveness_state == "PARKED"),
            "health_zone": entry.health_zone if entry is not None else "HEALTHY",
            "recommendation": entry.recommendation if entry is not None else "REUSE",
            "step_count": int(entry.step_count) if entry is not None else 0,
            "token_count": int(entry.token_count) if entry is not None else 0,
            "heartbeat_age_seconds": float(live.heartbeat_age_seconds) if live is not None else 0.0,
            "last_heartbeat_iso": live.last_heartbeat_iso if live is not None else None,
            "parent_conversation_id": (entry.parent_conversation_id if entry is not None else None) or eff_cid,
            "progress_file": live.progress_file if live is not None else None,
        })
    return merged


def _dirtyroom_has_indexed_artifacts(dr_root: Path) -> bool:
    """Returns True when a dirtyroom contains real Ghidra projects or indexed SQLite RE records."""
    import sqlite3
    from harness.re.scaffold import discover_dirtyroom_dbs
    from harness.utils.sqlite import open_readonly_sqlite

    try:
        ghidra_dir = dr_root / "ghidra"
        if ghidra_dir.is_dir():
            with os.scandir(ghidra_dir) as it:
                if any(e.name.endswith(".gpr") and e.is_file() for e in it):
                    return True
    except OSError:
        pass

    for db_path in discover_dirtyroom_dbs(dr_root):
        conn = None
        try:
            if db_path.stat().st_size < 512:
                continue
            with db_path.open("rb") as fh:
                if fh.read(16) != b"SQLite format 3\x00":
                    continue
            conn = open_readonly_sqlite(db_path, timeout=0.2, row_factory=False)
            tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            for tbl in ("functions", "strings", "rtti_classes", "annotations", "structs", "working_set", "packets"):
                if tbl in tables and conn.execute(f"SELECT 1 FROM {tbl} LIMIT 1").fetchone() is not None:
                    return True
            if "unknowns" in tables and conn.execute(
                "SELECT 1 FROM unknowns WHERE status != 'resolved' LIMIT 1"
            ).fetchone() is not None:
                return True
        except (sqlite3.Error, OSError):
            continue
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
    return False


def _is_workspace_scoped_dirtyroom(ws: Path, dr_root: Path) -> bool:
    """Ensures dirtyroom belongs to `ws` (direct `.dirtyroom`, `dirtyroom` symlink, or inside `ws`)."""
    try:
        ws_res = ws.resolve()
        dr_res = Path(dr_root).resolve()
        if dr_res == ws_res or dr_res.is_relative_to(ws_res):
            return True
        for child_name in (".dirtyroom", "dirtyroom"):
            cand = ws_res / child_name
            if cand.is_dir() and cand.resolve() == dr_res:
                return True
    except OSError:
        return False
    return False


def _collect_re_working_set(
    ws: Path,
    eff_cid: str,
    state_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Fail-open collector for compact Regent RE working-set manifest embedded in wakeup envelopes."""
    try:
        from harness.re.scaffold import get_dirtyroom_root

        dr_root = get_dirtyroom_root(ws)
    except Exception as exc:
        sys.stderr.write(f"[AGYIS WAKEUP] Failed resolving dirtyroom root: {exc}\n")
        return None
    if dr_root is None or not _is_workspace_scoped_dirtyroom(ws, Path(dr_root)):
        return None

    try:
        dr_rel = Path(dr_root).resolve().relative_to(ws).as_posix()
    except ValueError:
        dr_rel = str(dr_root)

    last_open_binary: Optional[str] = None
    try:
        from harness.hooks.rea_autopilot import load_rea_session_state

        sess = load_rea_session_state(conv_id=eff_cid, state_dir=state_dir)
        raw_open = sess.get("last_open_binary") if isinstance(sess, dict) else None
        if isinstance(raw_open, str) and raw_open.strip() and Path(raw_open.strip()).is_file():
            last_open_binary = raw_open.strip()
    except Exception as exc:
        sys.stderr.write(f"[AGYIS WAKEUP] Failed loading REA session state: {exc}\n")

    manifest: Dict[str, Any] = {}
    try:
        from harness.re.knowledge import get_working_set_manifest

        raw_manifest = get_working_set_manifest(
            dr_root,
            session_id=eff_cid,
            limit=_MAX_RE_WORKING_SET_ITEMS,
        )
        if isinstance(raw_manifest, dict):
            manifest = raw_manifest
    except ImportError:
        manifest = {}
    except Exception as exc:
        sys.stderr.write(f"[AGYIS WAKEUP] Failed collecting RE working-set manifest: {exc}\n")
        manifest = {}

    norm_items: List[List[Any]] = []
    raw_items = manifest.get("items")
    if isinstance(raw_items, list):
        for entry in raw_items[:_MAX_RE_WORKING_SET_ITEMS]:
            if not isinstance(entry, (list, tuple)) or not entry:
                continue
            va_hex = str(entry[0] or "").strip()
            if not va_hex:
                continue
            sym = str(entry[1] or "").strip() if len(entry) > 1 else ""
            raw_sum = str(entry[2] or "") if len(entry) > 2 else ""
            short_sum = " ".join(raw_sum.split())[:48]
            has_cache = bool(entry[3]) if len(entry) > 3 else False
            norm_items.append([va_hex, sym, short_sum, has_cache])

    analyzed_total = max(int(manifest.get("analyzed_total") or 0), len(norm_items))
    structs_count = int(manifest.get("structs_count") or 0)
    open_unknowns_count = int(manifest.get("open_unknowns_count") or 0)
    has_meaningful_overlay = bool(
        analyzed_total > 0
        or structs_count > 0
        or open_unknowns_count > 0
        or norm_items
        or last_open_binary is not None
    )
    if not has_meaningful_overlay and not _dirtyroom_has_indexed_artifacts(Path(dr_root)):
        return None

    binary_name = str(manifest.get("binary") or "").strip()
    if not binary_name and last_open_binary:
        binary_name = Path(last_open_binary).name
    if not binary_name:
        binary_name = "unknown"

    return {
        "binary": binary_name,
        "last_open_binary": last_open_binary,
        "dirtyroom_root": dr_rel,
        "analyzed_total": analyzed_total,
        "structs_count": structs_count,
        "open_unknowns_count": open_unknowns_count,
        "items": norm_items,
    }


def _format_re_working_set_block(re_ws: Dict[str, Any]) -> str:
    """Renders compact Regent RE working-set markdown strictly bounded to `<= MAX_RE_HYDRATION_BYTES`."""
    if not isinstance(re_ws, dict) or not re_ws:
        return ""

    binary = str(re_ws.get("binary") or "unknown").strip() or "unknown"
    raw_open = re_ws.get("last_open_binary")
    open_handle = str(raw_open or "none").strip() or "none"
    analyzed_total = int(re_ws.get("analyzed_total") or 0)
    structs_count = int(re_ws.get("structs_count") or 0)
    open_unknowns = int(re_ws.get("open_unknowns_count") or 0)
    raw_items = re_ws.get("items")
    has_open = bool(raw_open and str(raw_open).strip() and str(raw_open).strip().lower() != "none")
    if analyzed_total <= 0 and structs_count <= 0 and open_unknowns <= 0 and not raw_items and not has_open:
        return ""

    header_lines: List[str] = [
        "[REGENT RE WORKING SET]",
        f"Binary: {binary} | Open Handle: {open_handle} | Analyzed: {analyzed_total} | "
        f"Structs: {structs_count} | Open Unknowns: {open_unknowns}",
    ]

    item_lines: List[str] = []
    if isinstance(raw_items, list):
        for entry in raw_items:
            if not isinstance(entry, (list, tuple)) or not entry:
                continue
            va_hex = str(entry[0] or "").strip()
            if not va_hex:
                continue
            sym = str(entry[1] or "").strip() if len(entry) > 1 else ""
            summary = " ".join(str(entry[2] or "").split())[:48] if len(entry) > 2 else ""
            has_cache = bool(entry[3]) if len(entry) > 3 else False
            cache_tag = " [cached]" if has_cache else ""
            if sym and summary:
                item_lines.append(f"  - {va_hex}{cache_tag} {sym} — {summary}")
            elif sym:
                item_lines.append(f"  - {va_hex}{cache_tag} {sym}")
            elif summary:
                item_lines.append(f"  - {va_hex}{cache_tag} — {summary}")
            else:
                item_lines.append(f"  - {va_hex}{cache_tag}")

    total_given = len(item_lines)
    if total_given > 0:
        header_lines.append(
            "Top Analyzed VAs (use `agyis re context` / `.dirtyroom/cache/` before re-decompiling):"
        )

    def _render(kept: List[str]) -> str:
        out = list(header_lines) + kept
        omitted = max(0, max(analyzed_total, total_given) - len(kept))
        if omitted > 0:
            out.append(f"  ... (+{omitted} more; run agyis re context)")
        return "\n".join(out)

    rendered = _render(item_lines)
    while len(rendered.encode("utf-8")) > MAX_RE_HYDRATION_BYTES and item_lines:
        item_lines.pop()
        rendered = _render(item_lines)

    encoded = rendered.encode("utf-8")
    if len(encoded) > MAX_RE_HYDRATION_BYTES:
        rendered = encoded[:MAX_RE_HYDRATION_BYTES].decode("utf-8", errors="ignore")
    return rendered


def write_wakeup_envelope(
    workspace_dir: Union[Path, str],
    conv_id: Optional[str] = None,
    *,
    session_id: Optional[str] = None,
    note: Optional[str] = None,
    preserve_existing_note: bool = False,
    checkpoint_result: Optional[Any] = None,
    state_dir: Optional[Path] = None,
    brain_dir: Optional[Union[Path, str]] = None,
    plan_path: Optional[Union[Path, str]] = None,
    output_path: Optional[Union[Path, str]] = None,
    orchestrator_role: str = "coordinator",
    trigger_tokens: Optional[int] = None,
) -> Dict[str, Any]:
    """Generates/refreshes checkpoint (if needed) and atomically writes `.wakeup_<cid>.json`."""
    ws = Path(workspace_dir).resolve()
    raw_cid = conv_id if conv_id is not None else session_id
    eff_cid = _resolve_conv_id(raw_cid, brain_dir=brain_dir, fallback_session=True) or "session"

    cp_res = checkpoint_result
    if cp_res is None:
        cp_res = _cc.generate_compaction_checkpoint(
            workspace_dir=ws,
            session_id=eff_cid,
            orchestrator_role=orchestrator_role,
            trigger_tokens=trigger_tokens,
            plan_path=plan_path,
            output_path=output_path,
            brain_dir=brain_dir,
        )

    cp_out = getattr(cp_res, "output_path", None)
    cp_latest = getattr(cp_res, "latest_path", None) or cp_out
    if cp_out is not None:
        try:
            cp_rel = Path(cp_out).resolve().relative_to(ws).as_posix()
        except ValueError:
            cp_rel = str(cp_out)
    else:
        cp_rel = f".agents/artifacts/checkpoints/{eff_cid}.md"

    git_state = _cc.inspect_git_state(ws)
    b_path = Path(brain_dir) if brain_dir is not None else None
    active_artifact_brain = (
        b_path / eff_cid
        if (b_path is not None and b_path.name != eff_cid and (b_path / eff_cid).is_dir())
        else b_path
    )
    plan_status = _cc.parse_implementation_plan(
        ws,
        plan_path=plan_path,
        brain_dir=active_artifact_brain,
        conv_id=eff_cid,
    )
    live_subagents = _merge_live_subagents(ws, eff_cid, brain_dir=brain_dir)
    re_ws = _collect_re_working_set(ws, eff_cid, state_dir=state_dir)

    incoming_note = note.strip() if isinstance(note, str) and note.strip() else None
    env_path = get_wakeup_envelope_path(eff_cid, state_dir=state_dir)
    lock_path = _get_wakeup_lock_path(eff_cid, state_dir=state_dir)

    with _wakeup_lock(lock_path):
        existing = _read_bounded_envelope(env_path)
        eff_note = incoming_note
        if preserve_existing_note and existing and not existing.get("consumed"):
            prev_note = existing.get("note")
            if isinstance(prev_note, str) and prev_note.strip():
                eff_note = prev_note.strip()

        now_epoch = time.time()
        now_iso = utc_now_iso()
        keep_created = bool(existing and not existing.get("consumed"))
        created_at = existing.get("created_at", now_epoch) if keep_created and existing else now_epoch
        created_iso = existing.get("created_iso", now_iso) if keep_created and existing else now_iso

        envelope: Dict[str, Any] = {
            "schema_version": WAKEUP_SCHEMA_VERSION,
            "conversation_id": eff_cid,
            "workspace": str(ws),
            "created_at": created_at,
            "created_iso": created_iso,
            "updated_at": now_epoch,
            "updated_iso": now_iso,
            "orchestrator_role": orchestrator_role,
            "note": eff_note,
            "checkpoint_path": cp_rel,
            "checkpoint_latest_path": str(cp_latest) if cp_latest is not None else None,
            "git": {
                "branch": git_state.branch,
                "commit_hash": git_state.commit_hash,
                "commit_short": git_state.commit_short,
                "is_dirty": bool(git_state.is_dirty),
                "modified_files": list(git_state.modified_files[:50]),
                "untracked_files": list(git_state.untracked_files[:50]),
            },
            "plan": {
                "plan_path": plan_status.plan_path,
                "plan_title": plan_status.plan_title,
                "total_tasks": plan_status.total_tasks,
                "completed_tasks": plan_status.completed_tasks,
                "pending_tasks": plan_status.pending_tasks,
                "current_phase": plan_status.current_phase,
                "next_pending_phase": plan_status.next_pending_phase,
                "next_pending_task": plan_status.next_pending_task,
            },
            "live_subagents": live_subagents,
            "preserve_active_subagents": True,
            "consumed": False,
            "consumed_at": None,
            "consumed_iso": None,
            "consumed_by": None,
        }
        if re_ws is not None:
            envelope["re_working_set"] = re_ws
        env_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(env_path, envelope, indent=2)
    return envelope


def read_wakeup_envelope(
    conv_id: Optional[str] = None,
    *,
    state_dir: Optional[Path] = None,
    include_consumed: bool = True,
) -> Optional[Dict[str, Any]]:
    """Reads `.wakeup_<cid>.json` safely under flock, failing open on missing/corrupt/oversized files."""
    eff_cid = _resolve_conv_id(conv_id, fallback_session=False)
    if not eff_cid:
        return None
    env_path = get_wakeup_envelope_path(eff_cid, state_dir=state_dir)
    if not env_path.is_file():
        return None
    with _wakeup_lock(_get_wakeup_lock_path(eff_cid, state_dir=state_dir)):
        data = _read_bounded_envelope(env_path)
    if data is None:
        return None
    if not include_consumed and data.get("consumed"):
        return None
    return data


def consume_wakeup_envelope(
    conv_id: Optional[str] = None,
    *,
    consumed_by: Optional[str] = None,
    state_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Atomically reads and marks `.wakeup_<cid>.json` consumed once inside `fcntl.flock`."""
    eff_cid = _resolve_conv_id(conv_id, fallback_session=False)
    if not eff_cid:
        return None
    env_path = get_wakeup_envelope_path(eff_cid, state_dir=state_dir)
    if not env_path.is_file():
        return None

    with _wakeup_lock(_get_wakeup_lock_path(eff_cid, state_dir=state_dir)):
        data = _read_bounded_envelope(env_path)
        if data is None or data.get("consumed"):
            return None
        updated = dict(data)
        updated["consumed"] = True
        updated["consumed_at"] = time.time()
        updated["consumed_iso"] = utc_now_iso()
        updated["consumed_by"] = consumed_by or eff_cid
        try:
            atomic_write_json(env_path, updated, indent=2)
        except OSError as exc:
            sys.stderr.write(f"[AGYIS WAKEUP] Warning: Failed marking envelope consumed '{env_path}': {exc}\n")
            return None
        return updated


def format_wakeup_prompt_block(envelope: Optional[Dict[str, Any]]) -> str:
    """Formats a consumed wake-up envelope into a compact restoration block for systemMessage injection."""
    if not isinstance(envelope, dict) or not envelope:
        return ""

    cid = str(envelope.get("conversation_id") or "").strip() or "unknown"
    role = str(envelope.get("orchestrator_role") or "").strip() or "coordinator"
    lines: List[str] = [
        "[AGYIS WAKE-UP ENVELOPE]",
        f"Session: {cid} | Role: {role}",
    ]

    note = str(envelope.get("note") or "").strip()
    if note:
        lines.append(f"Operator Note: {note}")

    cp_path = str(envelope.get("checkpoint_path") or "").strip()
    if cp_path:
        lines.append(f"Checkpoint: {cp_path}")

    git_info = envelope.get("git")
    if isinstance(git_info, dict) and (git_info.get("branch") or git_info.get("commit_short")):
        branch = str(git_info.get("branch") or "detached")
        commit_short = str(git_info.get("commit_short") or "unknown")
        if git_info.get("is_dirty"):
            mod_n = len(git_info.get("modified_files") or [])
            unt_n = len(git_info.get("untracked_files") or [])
            git_status = f"DIRTY ({mod_n} modified, {unt_n} untracked)"
        else:
            git_status = "CLEAN"
        lines.append(f"Git: {branch} @ {commit_short} ({git_status})")

    plan_info = envelope.get("plan")
    if isinstance(plan_info, dict) and (
        plan_info.get("plan_path") or plan_info.get("current_phase") or plan_info.get("next_pending_task")
    ):
        p_path = str(plan_info.get("plan_path") or "N/A")
        done = int(plan_info.get("completed_tasks") or 0)
        total = int(plan_info.get("total_tasks") or 0)
        phase = str(plan_info.get("current_phase") or "N/A")
        nxt = str(plan_info.get("next_pending_task") or "N/A")
        lines.append(f"Plan: {p_path} ({done}/{total} tasks) | Phase: {phase} | Next: {nxt}")

    live = envelope.get("live_subagents") or []
    preserve_flag = bool(envelope.get("preserve_active_subagents", True))
    if isinstance(live, list) and live:
        lines.append(
            f"Preserved Live Subagents ({len(live)} | preserve_active_subagents={preserve_flag} | zero /pause — retain CIDs via send_message / manage_subagents):"
        )
        for sub in live[:20]:
            if not isinstance(sub, dict):
                continue
            lines.append(
                f"  - {sub.get('conversation_id')} | role={sub.get('role')} | "
                f"liveness={sub.get('liveness_state')} | health={sub.get('health_zone')} | "
                f"steps={sub.get('step_count')}"
            )
    else:
        lines.append(f"Preserved Live Subagents: none (preserve_active_subagents={preserve_flag}, zero /pause)")

    re_ws = envelope.get("re_working_set")
    if isinstance(re_ws, dict) and re_ws:
        re_block = _format_re_working_set_block(re_ws)
        if re_block:
            lines.append("")
            lines.append(re_block)

    return "\n".join(lines)


__all__ = [
    "MAX_RE_HYDRATION_BYTES",
    "MAX_WAKEUP_ENVELOPE_BYTES",
    "WAKEUP_SCHEMA_VERSION",
    "consume_wakeup_envelope",
    "format_wakeup_prompt_block",
    "get_wakeup_envelope_path",
    "read_wakeup_envelope",
    "write_wakeup_envelope",
]
