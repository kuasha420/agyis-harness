# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Zero-RAM Worker Suspend/Revive (`agy --resume`), Model Switching, Idle Sweep,
and Event-Driven Supervisor Loop (`harness/fleet/board_revive.py`).

Clean leaf module (ZERO imports from `board_driver.py`) keeping `board_driver.py`
within AFF structural thresholds while maintaining a strictly acyclic DAG.
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from harness.fleet.auto_resume import is_exempt_worker
from harness.fleet.board_mentions import resolve_wake_targets
from harness.fleet.board_waiter import _read_wake_sentinel as read_wake_sentinel
from harness.fleet.quota import UsageRunner, evaluate_quota_gate
from harness.policy.models import AgyisPolicy
from harness.utils.state import utc_now_iso

AGYIS_FLEET_WORKER_SETTINGS_ENV = "AGYIS_FLEET_WORKER_SETTINGS"
DEFAULT_IDLE_SUSPEND_SECONDS = 300.0
SUPERVISOR_SENTINEL_POLL_S = 0.04
SUPERVISOR_FALLBACK_INTERVAL_S = 0.25
EXEMPT_IDLE_ROLES = frozenset({"coordinator", "monitor"})

_CONTROL_DIRECTIVE_RE = re.compile(
    r"\[control:(kill|suspend|model)(?::([^\s\]]+))?\]",
    re.IGNORECASE,
)
_PAREN_REASON_RE = re.compile(r"\(([^()]{1,240})\)\s*$")
_KV_MODEL_RE = re.compile(r"\bmodel=([^\s()]+)", re.IGNORECASE)
_KV_EFFORT_RE = re.compile(r"\beffort=([^\s()]+)", re.IGNORECASE)
_FORCE_FLAG_RE = re.compile(r"(?:--force|\bforce=(?:1|true|yes)\b)", re.IGNORECASE)
_MENTION_TOKEN_RE = re.compile(r"@[A-Za-z0-9#][A-Za-z0-9_-]*")


def resolve_worker_settings_json(
    settings_json: str = "",
    *,
    env: Optional[Mapping[str, str]] = None,
) -> str:
    """Resolve optional `--settings` value: explicit argument > AGYIS_FLEET_WORKER_SETTINGS env."""
    explicit = str(settings_json or "").strip()
    if explicit:
        return explicit
    env_map = os.environ if env is None else env
    return str(env_map.get(AGYIS_FLEET_WORKER_SETTINGS_ENV) or "").strip()


def _parse_iso_epoch(raw: Any) -> Optional[float]:
    """Parse an ISO-8601 timestamp or numeric epoch into a POSIX float."""
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    text = str(raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _resolve_handle_activity_epoch(handle: Any, member: Optional[Mapping[str, Any]]) -> Optional[float]:
    """Compute effective last-activity epoch: `handle.last_activity_at` > DB `last_seen` > `last_event_at`."""
    h_ts = _parse_iso_epoch(getattr(handle, "last_activity_at", None))
    if h_ts is not None:
        return h_ts
    if member is not None:
        db_ts = _parse_iso_epoch(member.get("last_seen"))
        if db_ts is not None:
            return db_ts
    return _parse_iso_epoch(getattr(handle, "last_event_at", None))


def suspend_worker_impl(
    driver: Any,
    fleet_id: str,
    worker_name: str,
    *,
    reason: str = "idle_suspend",
) -> Dict[str, Any]:
    """Release OS/SSH/MCP RAM for a worker while preserving conversation_id & worktree on disk."""
    fid, w = str(fleet_id or "").strip(), str(worker_name or "").strip()
    eff_reason = str(reason or "idle_suspend").strip() or "idle_suspend"
    if not fid or not w:
        return {"ok": False, "fleet_id": fid, "worker_name": w, "error": "fleet_id and worker_name are required."}

    mem = driver.board_db.get_member(fid, w)
    if mem is not None and str(mem.get("state") or "").strip().lower() == "killed":
        return {"ok": False, "fleet_id": fid, "worker_name": w, "error": f"Worker {w!r} is killed and cannot be suspended."}

    handle = driver.registry.get(fid, w)
    if mem is None and handle is None:
        return {"ok": False, "fleet_id": fid, "worker_name": w, "error": f"Worker {w!r} not found in fleet {fid!r}."}

    cid = str(
        (getattr(handle, "remote_conversation_id", "") if handle is not None else "")
        or (mem.get("conversation_id") if mem is not None else "")
        or ""
    ).strip()

    driver.stop_worker(fid, w)
    note = f"Suspended ({eff_reason}); revivable via --resume"
    if mem is not None:
        driver.board_db.update_member_activity(
            fid,
            w,
            state="stopped",
            activity=note,
            conversation_id=cid or None,
            metadata_patch={
                "suspended": True,
                "suspend_reason": eff_reason,
                "suspended_at": utc_now_iso(strip_microseconds=True),
            },
        )
    return {
        "ok": True,
        "fleet_id": fid,
        "worker_name": w,
        "suspended": True,
        "conversation_id": cid,
        "reason": eff_reason,
    }


def revive_worker_impl(
    driver: Any,
    fleet_id: str,
    worker_name: str,
    *,
    send_turn_fn: Callable[..., Dict[str, Any]],
    message: str = "",
    model: str = "",
    effort: str = "",
    seq: int = 0,
) -> Dict[str, Any]:
    """Revive a stopped/suspended worker via `agy --resume <cid>` or deliver directly if alive."""
    fid, w = str(fleet_id or "").strip(), str(worker_name or "").strip()
    if not fid or not w:
        return {"ok": False, "fleet_id": fid, "worker_name": w, "error": "fleet_id and worker_name are required."}

    mem = driver.board_db.get_member(fid, w)
    if mem is None:
        return {"ok": False, "fleet_id": fid, "worker_name": w, "error": f"Worker {w!r} not found in fleet {fid!r}."}
    if str(mem.get("state") or "").strip().lower() == "killed":
        return {"ok": False, "fleet_id": fid, "worker_name": w, "error": f"Worker {w!r} is killed and cannot be revived."}

    persisted_model = str(mem.get("requested_model") or mem.get("model") or "").strip()
    req_model = str(model or "").strip()
    eff_model = req_model or persisted_model
    eff_effort = str(effort or "").strip()
    eff_msg = str(message or "")
    model_changed = bool(req_model and req_model != persisted_model)

    existing = driver.registry.get(fid, w)
    if existing is not None and existing.is_alive() and not model_changed:
        cid_live = str(existing.remote_conversation_id or mem.get("conversation_id") or "").strip()
        if eff_msg.strip():
            turn_res = send_turn_fn(
                existing,
                eff_msg,
                board_db=driver.board_db,
                dispatch_seq=int(seq) if seq else None,
            )
            if not turn_res.get("ok"):
                return {
                    "ok": False,
                    "fleet_id": fid,
                    "worker_name": w,
                    "revived": False,
                    "already_running": True,
                    "error": str(turn_res.get("error") or "Failed delivering turn to running worker."),
                }
        return {
            "ok": True,
            "fleet_id": fid,
            "worker_name": w,
            "revived": False,
            "already_running": True,
            "resumed_cid": cid_live,
            "model": eff_model,
            "effective_effort": eff_effort,
            "handle": existing.to_summary(),
        }

    cid = str(
        mem.get("conversation_id")
        or (existing.remote_conversation_id if existing is not None else "")
        or ""
    ).strip()
    if existing is not None and existing.is_alive():
        driver.stop_worker(fid, w)

    node_alias = str(mem.get("node_alias") or ("local" if mem.get("local") else "") or "local").strip()
    workspace_path = str(mem.get("workspace_path") or "").strip()
    branch_name = str(mem.get("branch_name") or "").strip()
    role = str(mem.get("role") or "worker").strip().lower() or "worker"
    meta = mem.get("metadata") if isinstance(mem.get("metadata"), Mapping) else {}
    nested_swarm = bool(meta.get("nested_swarm", False))

    try:
        handle = driver.spawn_headless_stream_worker(
            fid,
            w,
            node_alias,
            brief=eff_msg,
            workspace_path=workspace_path,
            branch_name=branch_name,
            model=eff_model,
            effort=eff_effort,
            nested_swarm=nested_swarm,
            role=role,
            resume_cid=cid,
            dispatch_seq=int(seq) if seq else None,
        )
    except (RuntimeError, OSError, ValueError) as exc:
        return {"ok": False, "fleet_id": fid, "worker_name": w, "revived": False, "error": str(exc)}

    if cid and not handle.remote_conversation_id:
        handle.remote_conversation_id = cid

    rev_note = (f"Revived via --resume ({cid[:8]})" if cid else "Revived fresh session") if not eff_msg.strip() else None
    rev_meta: Dict[str, Any] = {
        "suspended": False,
        "revived_at": utc_now_iso(strip_microseconds=True),
        "cursor_halted_at": "",
        "cursor_halted_read_seq": -1,
        "steps_at_last_read": int(mem.get("steps") or 0),
        "tokens_at_last_read": int(mem.get("tokens_used") or 0),
    }
    if eff_effort:
        rev_meta["effective_effort"] = eff_effort
    rev_req_model = str(model or "").strip() or None
    driver.board_db.update_member_activity(
        fid,
        w,
        state=None if eff_msg.strip() else "starting",
        activity=rev_note,
        requested_model=rev_req_model,
        conversation_id=cid or None,
        metadata_patch=rev_meta,
    )
    return {
        "ok": True,
        "fleet_id": fid,
        "worker_name": w,
        "revived": True,
        "resumed_cid": cid,
        "model": eff_model,
        "effective_effort": eff_effort,
        "handle": handle.to_summary(),
    }


def deliver_followup_impl(
    driver: Any,
    fleet_id: str,
    worker_name: str,
    text: str,
    *,
    send_turn_fn: Callable[..., Dict[str, Any]],
    seq: Optional[int] = None,
    _from_relay: bool = False,
) -> Dict[str, Any]:
    """Deliver a follow-up turn, transparently auto-reviving stopped/waiting headless_stream workers."""
    handle = driver.registry.get(fleet_id, worker_name)
    if handle is None or handle.transport != "headless_stream" or not handle.is_alive():
        mem = driver.board_db.get_member(fleet_id, worker_name)
        if (
            mem is not None
            and str(mem.get("transport") or "").strip().lower() == "headless_stream"
            and str(mem.get("state") or "").strip().lower() in {"stopped", "waiting"}
        ):
            if seq is not None and driver.peer_relay is not None and not _from_relay:
                if not driver.peer_relay.mark_delivered(fleet_id, worker_name, int(seq)):
                    return {"ok": True, "deduplicated": True, "fleet_id": fleet_id, "worker_name": worker_name}
            return driver.revive_worker(fleet_id, worker_name, message=text, seq=int(seq or 0))
        return {"ok": False, "reason": "not_running"}

    if seq is not None and driver.peer_relay is not None and not _from_relay:
        if not driver.peer_relay.mark_delivered(fleet_id, worker_name, int(seq)):
            return {"ok": True, "deduplicated": True, "fleet_id": fleet_id, "worker_name": worker_name}
    return send_turn_fn(handle, text, board_db=driver.board_db, dispatch_seq=seq)


def resolve_model_switch_targets(
    members: Sequence[Mapping[str, Any]],
    target: str,
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Resolve single worker, sharded prefix (`<name>-1..N`), or `all` (excluding killed/coordinator)."""
    needle = str(target or "").strip()
    if not needle:
        return [], "worker_name must not be empty."

    low_needle = needle.lower()
    if low_needle == "all":
        selected = [
            dict(m)
            for m in members
            if str(m.get("state") or "").strip().lower() != "killed"
            and str(m.get("role") or "").strip().lower() != "coordinator"
            and str(m.get("name") or "").strip().lower() != "coordinator"
        ]
        if not selected:
            return [], "No active/revivable non-coordinator workers found."
        return selected, None

    exact = next((dict(m) for m in members if str(m.get("name") or "").strip().lower() == low_needle), None)
    if exact is not None:
        if str(exact.get("state") or "").strip().lower() == "killed":
            return [], f"Worker {exact.get('name')!r} is killed and cannot switch model."
        return [exact], None

    shard_re = re.compile(rf"^{re.escape(low_needle)}-(\d+)$", re.IGNORECASE)
    sharded: List[Tuple[int, str, Dict[str, Any]]] = []
    for m in members:
        m_name = str(m.get("name") or "").strip()
        if str(m.get("state") or "").strip().lower() == "killed":
            continue
        if str(m.get("role") or "").strip().lower() == "coordinator":
            continue
        match = shard_re.match(m_name)
        if match:
            sharded.append((int(match.group(1)), m_name, dict(m)))
    if sharded:
        sharded.sort(key=lambda item: (item[0], item[1]))
        return [item[2] for item in sharded], None

    return [], f"No active/revivable workers matched {needle!r}."


def _build_revive_message(board_db: Any, fid: str, w: str, prev_meta: Mapping[str, Any], cid: str, switch_msg: str) -> str:
    if cid:
        return switch_msg
    orig = str(prev_meta.get("brief") or "").strip()
    if not orig:
        wl = w.lower()
        for bm in reversed(board_db.read_messages(fid, limit=50)):
            if bm.get("kind") == "brief" and (f"@{wl}" in str(bm.get("text") or "").lower() or wl in {str(t).lower() for t in (bm.get("wake_targets") or ())}):
                orig = str(bm.get("text") or "").strip()
                break
    return f"{switch_msg}\n\n{orig}" if orig else switch_msg


def switch_worker_model_impl(
    driver: Any,
    fleet_id: str,
    worker_name: str,
    model: str,
    *,
    effort: str = "",
    reason: str = "",
    force: bool = False,
    revive: bool = True,
    usage_runner: Optional[UsageRunner] = None,
    policy: Optional[AgyisPolicy] = None,
) -> Dict[str, Any]:
    """Switch model for one worker, a shard group, or `all`, enforcing D8 dual-pool quota gate."""
    fid = str(fleet_id or "").strip()
    new_model = str(model or "").strip()
    eff_effort = str(effort or "").strip()
    eff_reason = str(reason or "").strip()
    if not fid:
        return {"ok": False, "fleet_id": fid, "model": new_model, "error": "fleet_id must not be empty.", "switched": []}
    if not new_model:
        return {"ok": False, "fleet_id": fid, "model": new_model, "error": "model must not be empty.", "switched": []}

    eff_runner = usage_runner if usage_runner is not None else getattr(driver, "_usage_runner", None)
    eff_policy = policy if policy is not None else getattr(driver, "_policy", None)
    quota_res = evaluate_quota_gate(
        policy=eff_policy,
        requested_effort=eff_effort or None,
        model=new_model,
        force=force,
        runner=eff_runner,
    )
    quota_dict = quota_res.to_dict()
    effective_effort = str(quota_res.recommended_effort or eff_effort or "").strip()
    if quota_res.decision == "block" and not force:
        return {"ok": False, "fleet_id": fid, "model": new_model, "effort": eff_effort, "effective_effort": effective_effort, "blocked": True, "gate": "quota_d8", "error": quota_res.reason or f"Quota hard-floor blocked switch to model {new_model!r}.", "switched": [], "quota": quota_dict}
    targets, err = resolve_model_switch_targets(driver.board_db.list_members(fid, include_killed=True), worker_name)
    if err is not None:
        return {"ok": False, "fleet_id": fid, "model": new_model, "effort": eff_effort, "error": err, "switched": [], "quota": quota_dict}

    switch_msg = (
        f"[FLEET-MODEL-SWITCH] Switched to model `{new_model}` "
        f"({eff_reason or 'operator request'}). Continue your assigned task."
    )
    switched: List[Dict[str, Any]] = []
    all_ok = True
    for mem in targets:
        w = str(mem["name"])
        prev_model = str(mem.get("model") or "")
        prev_state = str(mem.get("state") or "").strip().lower()
        transport = str(mem.get("transport") or "headless_stream").strip().lower()
        existing = driver.registry.get(fid, w)
        was_running = bool(existing is not None and existing.is_alive())
        cid = str((existing.remote_conversation_id if existing is not None else "") or mem.get("conversation_id") or "").strip()

        if existing is not None:
            driver.stop_worker(fid, w)

        switch_meta: Dict[str, Any] = {
            "model_switched_from": prev_model,
            "model_switched_to": new_model,
            "model_switch_reason": eff_reason or "operator request",
            "model_switched_at": utc_now_iso(strip_microseconds=True),
        }
        if effective_effort:
            switch_meta["effective_effort"] = effective_effort
        driver.board_db.update_member_activity(
            fid,
            w,
            requested_model=new_model,
            state="stopped",
            conversation_id=cid or None,
            activity=f"Model switched to {new_model}" + (f" ({eff_reason})" if eff_reason else ""),
            metadata_patch=switch_meta,
        )

        prev_meta = mem.get("metadata") if isinstance(mem.get("metadata"), Mapping) else {}
        turn0_stopped = prev_state == "stopped" and not cid and not prev_meta.get("suspended") and not prev_meta.get("killed")
        should_revive = bool(revive) and transport == "headless_stream" and (
            was_running or prev_state in {"starting", "working", "waiting", "stalled"} or bool(cid) or turn0_stopped
        )
        rev_res: Optional[Dict[str, Any]] = None
        if should_revive:
            revive_msg = _build_revive_message(driver.board_db, fid, w, prev_meta, cid, switch_msg)
            rev_res = driver.revive_worker(fid, w, model=new_model, effort=effective_effort, message=revive_msg)

        item_ok = bool(rev_res.get("ok", True)) if rev_res is not None else True
        if not item_ok:
            all_ok = False
        entry: Dict[str, Any] = {
            "worker_name": w,
            "previous_model": prev_model,
            "model": new_model,
            "effort": eff_effort,
            "effective_effort": effective_effort,
            "conversation_id": cid,
            "revived": bool(rev_res.get("revived")) if rev_res is not None else False,
            "ok": item_ok,
        }
        if rev_res is not None and not item_ok:
            entry["error"] = str(rev_res.get("error") or "")
        switched.append(entry)

    return {
        "ok": all_ok,
        "fleet_id": fid,
        "model": new_model,
        "effort": eff_effort,
        "effective_effort": effective_effort,
        "switched": switched,
        "quota": quota_dict,
    }


def suspend_idle_workers_impl(
    driver: Any,
    fleet_id: str,
    *,
    idle_seconds: float = DEFAULT_IDLE_SUSPEND_SECONDS,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Suspend non-exempt `waiting` worker handles idle longer than `idle_seconds`."""
    fid = str(fleet_id or "").strip()
    threshold = max(0.0, float(idle_seconds))
    eff_now = float(now) if now is not None else time.time()
    suspended: List[str] = []
    skipped: List[Dict[str, Any]] = []
    results: List[Dict[str, Any]] = []

    for handle in list(driver.registry.list_handles(fid)):
        w = handle.worker_name
        role = str(getattr(handle, "role", "worker") or "worker").strip().lower()
        state = str(getattr(handle, "state", "") or "").strip().lower()
        if role in EXEMPT_IDLE_ROLES or is_exempt_worker(role, w):
            skipped.append({"worker_name": w, "reason": "exempt_role"})
            continue
        if getattr(handle, "transport", "") != "headless_stream" or not handle.is_alive():
            skipped.append({"worker_name": w, "reason": "not_running"})
            continue
        if state != "waiting":
            skipped.append({"worker_name": w, "reason": f"state:{state or 'unknown'}"})
            continue

        mem = driver.board_db.get_member(fid, w)
        last_ts = _resolve_handle_activity_epoch(handle, mem)
        if last_ts is None:
            skipped.append({"worker_name": w, "reason": "no_timestamp"})
            continue
        idle_for = eff_now - last_ts
        if idle_for < threshold:
            skipped.append({"worker_name": w, "reason": "recently_active", "idle_seconds": round(idle_for, 3)})
            continue

        res = driver.suspend_worker(fid, w, reason="idle_timeout")
        results.append(res)
        if res.get("ok") and res.get("suspended"):
            suspended.append(w)

    return {
        "ok": True,
        "fleet_id": fid,
        "idle_seconds": threshold,
        "suspended": suspended,
        "suspended_count": len(suspended),
        "skipped": skipped,
        "results": results,
    }


def parse_control_directive(
    msg: Mapping[str, Any],
    worker_name: str,
    *,
    members: Any = None,
    channels: Any = None,
) -> Optional[Dict[str, Any]]:
    """Parse `[control:kill]`, `[control:suspend]`, or `[control:model]` targeting `worker_name`."""
    text = str(msg.get("text") or "").strip()
    if not text:
        return None
    match = _CONTROL_DIRECTIVE_RE.search(text)
    if match is None:
        return None

    w_low = str(worker_name or "").strip().lower()
    if not w_low:
        return None
    targets = resolve_wake_targets(msg, members or [{"name": worker_name, "role": "worker", "state": "waiting"}], channels)
    if w_low not in {t.lower() for t in targets}:
        return None

    action = match.group(1).lower()
    inline_arg = str(match.group(2) or "").strip()
    reason_match = _PAREN_REASON_RE.search(text)
    reason = reason_match.group(1).strip() if reason_match else ""
    body = text[: reason_match.start()].strip() if reason_match else text
    body = _CONTROL_DIRECTIVE_RE.sub("", body).strip()
    force = bool(_FORCE_FLAG_RE.search(body))
    body = _FORCE_FLAG_RE.sub("", body).strip()

    effort_match = _KV_EFFORT_RE.search(body)
    effort = effort_match.group(1).strip() if effort_match else ""
    if effort_match:
        body = (body[: effort_match.start()] + " " + body[effort_match.end() :]).strip()

    model = inline_arg if action == "model" else ""
    model_kv = _KV_MODEL_RE.search(body)
    if action == "model" and model_kv:
        model = model_kv.group(1).strip()
    elif action == "model" and not model:
        stripped_mentions = _MENTION_TOKEN_RE.sub("", body).strip()
        if stripped_mentions:
            for tok in stripped_mentions.split():
                cleaned = tok.strip("`\"'")
                if cleaned in {"->", "=>", ":"}:
                    continue
                if cleaned.startswith(":"):
                    cleaned = cleaned.lstrip(":").strip()
                if cleaned:
                    model = cleaned
                    break

    return {"action": action, "model": model, "effort": effort, "reason": reason, "force": force}


def wait_for_supervisor_tick(
    db_path: Optional[Union[str, Path]],
    stop_ev: threading.Event,
    last_sentinel: Optional[Tuple[int, int, str]],
    *,
    fallback_interval_s: float = SUPERVISOR_FALLBACK_INTERVAL_S,
    sentinel_poll_s: float = SUPERVISOR_SENTINEL_POLL_S,
    proc: Any = None,
    clock: Optional[Callable[[], float]] = None,
) -> Tuple[Optional[Tuple[int, int, str]], str]:
    """Wait via cheap `board_wake.seq` sentinel checks with bounded fallback (no 50Hz SQLite poll)."""
    now_fn = clock or time.monotonic
    eff_fallback = max(0.01, float(fallback_interval_s))
    step = max(0.005, min(float(sentinel_poll_s), eff_fallback))
    deadline = now_fn() + eff_fallback

    while not stop_ev.is_set():
        if proc is not None and hasattr(proc, "poll") and proc.poll() is not None:
            return last_sentinel, "proc_exit"
        cur_sentinel = read_wake_sentinel(db_path)
        if cur_sentinel is not None and cur_sentinel != last_sentinel:
            return cur_sentinel, "sentinel"
        remaining = deadline - now_fn()
        if remaining <= 0:
            return cur_sentinel, "fallback"
        if stop_ev.wait(min(step, remaining)):
            return cur_sentinel, "stop"
    return last_sentinel, "stop"


def run_supervisor_loop(
    driver: Any,
    db: Any,
    fid: str,
    w_name: str,
    handle: Any,
    stop_ev: threading.Event,
    *,
    send_turn_fn: Callable[..., Dict[str, Any]],
    fallback_interval_s: float = SUPERVISOR_FALLBACK_INTERVAL_S,
    sentinel_poll_s: float = SUPERVISOR_SENTINEL_POLL_S,
    clock: Optional[Callable[[], float]] = None,
) -> Any:
    """Event-driven supervisor loop honoring wake sentinel, control directives, and auto-resume."""
    db_path = getattr(db, "db_path", None)
    last_seq = max((int(m.get("seq") or 0) for m in db.read_messages(fid, limit=1)), default=0)
    last_sentinel = read_wake_sentinel(db_path)

    while not stop_ev.is_set() and not (handle.proc is not None and hasattr(handle.proc, "poll") and handle.proc.poll() is not None):
        mem, fl = db.get_member(fid, w_name), db.get_fleet(fid)
        if (mem and mem.get("state") == "killed") or (fl and fl.get("status") == "done"):
            driver.stop_worker(fid, w_name)
            break

        should_exit = False
        if new_msgs := db.read_messages(fid, since=last_seq, limit=20):
            members, channels = db.list_members(fid), db.list_channels(fid, include_archived=True)
            for msg in new_msgs:
                last_seq = max(last_seq, int(msg.get("seq") or 0))
                directive = parse_control_directive(msg, w_name, members=members, channels=channels)
                if directive is not None:
                    action = directive["action"]
                    if action == "kill":
                        driver.stop_worker(fid, w_name)
                        should_exit = True
                        break
                    if action == "suspend":
                        driver.suspend_worker(fid, w_name, reason=directive["reason"] or "control_suspend")
                        should_exit = True
                        break
                    if action == "model" and directive["model"]:
                        sw = driver.switch_worker_model(
                            fid,
                            w_name,
                            directive["model"],
                            effort=directive["effort"],
                            reason=directive["reason"] or "control_model",
                            force=bool(directive["force"]),
                        )
                        if sw.get("ok"):
                            new_handle = driver.registry.get(fid, w_name)
                            if new_handle is not None:
                                handle = new_handle
                    continue
                if w_name in resolve_wake_targets(msg, members, channels) and handle.is_alive():
                    send_turn_fn(
                        handle,
                        f"[FLEET-BOARD #{msg['seq']} {msg['agent']} #{msg['channel']}] {msg['text']}",
                        board_db=db,
                        dispatch_seq=int(msg.get("seq") or 0),
                    )
        if should_exit:
            break

        driver.check_auto_resume(fid)
        eff_fallback = fallback_interval_s
        if (
            getattr(handle, "waiting_since_mono", None) is not None
            and not getattr(handle, "auto_resume_escalated", False)
            and getattr(driver.auto_resume, "max_auto_nudges", 0) > 0
        ):
            eff_fallback = min(fallback_interval_s, max(0.02, float(getattr(driver.auto_resume, "cooldown_s", fallback_interval_s))))

        last_sentinel, reason = wait_for_supervisor_tick(
            db_path,
            stop_ev,
            last_sentinel,
            fallback_interval_s=eff_fallback,
            sentinel_poll_s=sentinel_poll_s,
            proc=handle.proc,
            clock=clock,
        )
        if reason in {"stop", "proc_exit"}:
            break

    return handle


class _FleetBoardReviveMixin:
    """Zero-RAM suspend/revive, model switching, and idle sweep mixin for `FleetBoardDriver`."""

    def suspend_worker(self, fleet_id: str, worker_name: str, *, reason: str = "idle_suspend") -> Dict[str, Any]:
        """Stop a live worker to free OS/SSH/MCP RAM while preserving conversation_id and worktree."""
        return suspend_worker_impl(self, fleet_id, worker_name, reason=reason)

    def revive_worker(
        self,
        fleet_id: str,
        worker_name: str,
        *,
        message: str = "",
        model: str = "",
        effort: str = "",
        seq: int = 0,
    ) -> Dict[str, Any]:
        """Revive a stopped/suspended worker via `agy --resume <cid>` or deliver directly if alive."""
        return revive_worker_impl(
            self,
            fleet_id,
            worker_name,
            send_turn_fn=self._send_turn_fn,  # type: ignore[attr-defined]
            message=message,
            model=model,
            effort=effort,
            seq=seq,
        )

    def switch_worker_model(
        self,
        fleet_id: str,
        worker_name: str,
        model: str,
        *,
        effort: str = "",
        reason: str = "",
        force: bool = False,
        revive: bool = True,
        usage_runner: Optional[UsageRunner] = None,
        policy: Optional[AgyisPolicy] = None,
    ) -> Dict[str, Any]:
        """Switch model for a worker, shard prefix, or `all` with D8 dual-pool quota enforcement."""
        return switch_worker_model_impl(
            self,
            fleet_id,
            worker_name,
            model,
            effort=effort,
            reason=reason,
            force=force,
            revive=revive,
            usage_runner=usage_runner,
            policy=policy,
        )

    def suspend_idle_workers(
        self,
        fleet_id: str,
        *,
        idle_seconds: float = DEFAULT_IDLE_SUSPEND_SECONDS,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Sweep waiting non-exempt worker handles idle beyond `idle_seconds` and suspend them."""
        return suspend_idle_workers_impl(self, fleet_id, idle_seconds=idle_seconds, now=now)


__all__ = [
    "AGYIS_FLEET_WORKER_SETTINGS_ENV",
    "DEFAULT_IDLE_SUSPEND_SECONDS",
    "EXEMPT_IDLE_ROLES",
    "SUPERVISOR_FALLBACK_INTERVAL_S",
    "SUPERVISOR_SENTINEL_POLL_S",
    "_FleetBoardReviveMixin",
    "deliver_followup_impl",
    "parse_control_directive",
    "read_wake_sentinel",
    "resolve_model_switch_targets",
    "resolve_worker_settings_json",
    "revive_worker_impl",
    "run_supervisor_loop",
    "suspend_idle_workers_impl",
    "suspend_worker_impl",
    "switch_worker_model_impl",
    "wait_for_supervisor_tick",
]
