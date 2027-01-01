# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""D6-guarded [REGENT-V1] coordinator-first steering, Tier B escalation,
cooldown/cap gating, and control state transitions for Agyis Regent (ADR-037).
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import time
from typing import Any, Callable, Mapping, Sequence

from harness.crosstalk.crosstalk import steer_conversation
from harness.fleet.board_client import (
    discover_active_broker,
    remote_board_post,
    resolve_remote_board_env,
)
from harness.regent.signals import (
    VALID_SIGNAL_KINDS,
    VALID_SIGNAL_SEVERITIES,
    evaluate_regent_signals,
    resolve_effective_autonomy,
)
from harness.regent.state import (
    append_ledger_entry,
    load_regent_ledger,
    load_regent_state,
    save_regent_state,
    update_ledger_metrics,
)
from harness.telemetry.redaction import sanitize_crosstalk_payload
from harness.utils.context import get_active_conversation_id

VALID_STEER_TIERS: frozenset[str] = frozenset({"coordinator", "direct_worker", "fleet_board"})
VALID_CONTROL_ACTIONS: frozenset[str] = frozenset({"arm", "disarm", "pause", "resume", "retire"})
_TIER_ENVELOPE_LABELS: dict[str, str] = {
    "direct_worker": "ESCALATION_WORKER",
    "fleet_board": "ESCALATION_FLEET",
}
_ACTIVE_PROC_CPU_THRESHOLD = 5.0
_SILENT_COORD_ESC_SECONDS = 600.0
_COORD_RED_ESC_PCT = 95.0


def _policy_val(policy: Any, name: str, default: Any) -> Any:
    if policy is None:
        return default
    if isinstance(policy, Mapping):
        return policy.get(name, default)
    return getattr(policy, name, default)


def _norm_kind_sev(kind: str, severity: str) -> tuple[str, str]:
    eff_kind = str(kind or "OPS").strip().upper()
    eff_sev = str(severity or "MED").strip().upper()
    if eff_kind not in VALID_SIGNAL_KINDS:
        raise ValueError(f"Invalid Regent steer kind: {kind!r}")
    if eff_sev not in VALID_SIGNAL_SEVERITIES:
        raise ValueError(f"Invalid Regent steer severity: {severity!r}")
    return eff_kind, eff_sev


def _default_fingerprint(kind: str, target_cid: str, message: str) -> str:
    digest = hashlib.sha256(f"{kind}:{target_cid}:{message}".encode("utf-8")).hexdigest()[:10]
    return f"{kind.lower()}:{target_cid[:8]}:{digest}"


def format_regent_v1_envelope(
    kind: str,
    severity: str,
    steer_id: str,
    target_cid: str,
    snapshot_summary: str,
    message: str,
    *,
    tier: str = "coordinator",
) -> str:
    """Format a canonical [REGENT-V1] steering envelope with optional Tier B tag."""
    eff_kind, eff_sev = _norm_kind_sev(kind, severity)
    eff_tier = str(tier or "coordinator").strip().lower()
    if eff_tier not in VALID_STEER_TIERS:
        raise ValueError(f"Invalid Regent steer tier: {tier!r}")
    tier_tag = f" tier={_TIER_ENVELOPE_LABELS[eff_tier]}" if eff_tier in _TIER_ENVELOPE_LABELS else ""
    header = f"[REGENT-V1 kind={eff_kind} severity={eff_sev} id={steer_id}{tier_tag}]"
    lines = [header, f"target={target_cid}"]
    summary = str(snapshot_summary or "").strip()
    if summary:
        lines.append(f"snapshot={summary[:280]}")
    body = str(message or "").strip()
    if body:
        lines.append(body)
    return "\n".join(lines)


def _has_active_workspace_proc(snapshot: Mapping[str, Any]) -> bool:
    ops = snapshot.get("ops") if isinstance(snapshot.get("ops"), Mapping) else {}
    rows = ops.get("proc_rows") if isinstance(ops.get("proc_rows"), Sequence) else []
    ws_root = str(snapshot.get("workspace_root") or "").strip()
    ws_tail = ws_root.rstrip("/").rsplit("/", 1)[-1] if ws_root else ""
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        try:
            cpu = float(row.get("pcpu", 0.0) or 0.0)
        except (TypeError, ValueError):
            cpu = 0.0
        if cpu <= _ACTIVE_PROC_CPU_THRESHOLD:
            continue
        args = str(row.get("args") or "")
        if not ws_root or ws_root in args or (ws_tail and len(ws_tail) >= 4 and ws_tail in args):
            return True
    return False


def _is_tier_b_eligible(
    snapshot: Mapping[str, Any],
    ledger: Mapping[str, Any],
    policy: Any,
) -> bool:
    if snapshot.get("escalation_eligible") is True:
        return True
    backoff_limit = max(1, int(_policy_val(policy, "ignored_backoff_limit", 2)))
    entries = ledger.get("entries") if isinstance(ledger.get("entries"), Sequence) else []
    consecutive_high_ignored = 0
    for entry in reversed(entries):
        if not isinstance(entry, Mapping):
            continue
        if str(entry.get("tier") or "coordinator").lower() != "coordinator":
            continue
        if str(entry.get("status") or "").upper() == "IGNORED" and str(entry.get("severity") or "").upper() in ("HIGH", "CRITICAL"):
            consecutive_high_ignored += 1
        else:
            break
    if consecutive_high_ignored >= backoff_limit:
        return True
    coord = snapshot.get("coord") if isinstance(snapshot.get("coord"), Mapping) else {}
    coord_pct = float(coord.get("pct", 0.0) or 0.0)
    if coord_pct >= _COORD_RED_ESC_PCT:
        return True
    silent_s = float(coord.get("silent_seconds", 0.0) or 0.0)
    if silent_s > _SILENT_COORD_ESC_SECONDS and not _has_active_workspace_proc(snapshot):
        return True
    return False


def _scan_ledger_limits(
    entries: Sequence[Any],
    *,
    kind: str,
    fingerprint: str,
    now_ts: float,
    cooldown_s: float,
) -> dict[str, Any]:
    hour_ago = now_ts - 3600.0
    sent_hour = 0
    sent_session = 0
    cooldown_hit = False
    consecutive_ignored = 0
    counting_ignored = True

    for entry in reversed(entries):
        if not isinstance(entry, Mapping):
            continue
        status = str(entry.get("status") or "").upper()
        sent_ts = float(entry.get("sent_ts", 0.0) or 0.0)
        e_kind = str(entry.get("kind") or "").upper()
        e_fp = str(entry.get("fingerprint") or "")
        if status in ("SENT", "ACKNOWLEDGED", "RESOLVED", "IGNORED"):
            sent_session += 1
            if sent_ts >= hour_ago:
                sent_hour += 1
            if e_kind == kind and e_fp == fingerprint and sent_ts > 0 and (now_ts - sent_ts) < cooldown_s:
                cooldown_hit = True
        if counting_ignored and e_kind == kind:
            if status == "IGNORED":
                consecutive_ignored += 1
            else:
                counting_ignored = False

    return {
        "sent_last_hour": sent_hour,
        "sent_session": sent_session,
        "cooldown_hit": cooldown_hit,
        "consecutive_ignored": consecutive_ignored,
    }


def evaluate_steer_gates(
    target_cid: str,
    *,
    kind: str,
    severity: str,
    fingerprint: str,
    state: Mapping[str, Any] | None = None,
    ledger: Mapping[str, Any] | None = None,
    snapshot: Mapping[str, Any] | None = None,
    policy: Any = None,
    tier: str = "coordinator",
    force: bool = False,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Evaluate autonomy, pause, cooldown, caps, backoff, mid-turn, and Tier B gates."""
    eff_kind, eff_sev = _norm_kind_sev(kind, severity)
    eff_tier = str(tier or "coordinator").strip().lower()
    if eff_tier not in VALID_STEER_TIERS:
        raise ValueError(f"Invalid Regent steer tier: {tier!r}")
    st = state if isinstance(state, Mapping) else {}
    lg = ledger if isinstance(ledger, Mapping) else {}
    snap = snapshot if isinstance(snapshot, Mapping) else {}
    ts = float(now_ts if now_ts is not None else time.time())

    autonomy = resolve_effective_autonomy(st, snap, policy)
    if bool(st.get("paused")) or str(st.get("autonomy_override") or "").strip().lower() == "paused":
        return {"allowed": False, "reason": "BLOCKED_PAUSED", "autonomy": autonomy, "dry_run_only": False, "escalation_eligible": False, "stats": {}}
    if autonomy["effective"] == "disarmed":
        return {"allowed": False, "reason": "BLOCKED_DISARMED", "autonomy": autonomy, "dry_run_only": False, "escalation_eligible": False, "stats": {}}

    esc_ok = _is_tier_b_eligible(snap, lg, policy)
    if eff_tier in ("direct_worker", "fleet_board"):
        if not bool(_policy_val(policy, "allow_tier_b_escalation", True)):
            return {"allowed": False, "reason": "BLOCKED_TIER_B_DISABLED", "autonomy": autonomy, "dry_run_only": False, "escalation_eligible": False, "stats": {}}
        if not esc_ok:
            return {"allowed": False, "reason": "BLOCKED_TIER_B_PRECONDITION", "autonomy": autonomy, "dry_run_only": False, "escalation_eligible": False, "stats": {}}

    cooldown_s = float(_policy_val(policy, "steer_cooldown_seconds", 900))
    max_hour = int(_policy_val(policy, "max_steers_per_hour", 4))
    max_session = int(_policy_val(policy, "max_steers_per_session", 12))
    backoff_limit = max(1, int(_policy_val(policy, "ignored_backoff_limit", 2)))
    entries = lg.get("entries") if isinstance(lg.get("entries"), Sequence) else []
    stats = _scan_ledger_limits(entries, kind=eff_kind, fingerprint=fingerprint, now_ts=ts, cooldown_s=cooldown_s)

    if stats["cooldown_hit"]:
        return {"allowed": False, "reason": "BLOCKED_COOLDOWN", "autonomy": autonomy, "dry_run_only": False, "escalation_eligible": esc_ok, "stats": stats}
    if stats["sent_last_hour"] >= max_hour:
        return {"allowed": False, "reason": "BLOCKED_HOURLY_CAP", "autonomy": autonomy, "dry_run_only": False, "escalation_eligible": esc_ok, "stats": stats}
    if stats["sent_session"] >= max_session:
        return {"allowed": False, "reason": "BLOCKED_SESSION_CAP", "autonomy": autonomy, "dry_run_only": False, "escalation_eligible": esc_ok, "stats": stats}
    if eff_tier == "coordinator" and stats["consecutive_ignored"] >= backoff_limit:
        return {"allowed": False, "reason": "BLOCKED_IGNORED_BACKOFF", "autonomy": autonomy, "dry_run_only": False, "escalation_eligible": esc_ok, "stats": stats}

    coord = snap.get("coord") if isinstance(snap.get("coord"), Mapping) else {}
    run_state = str(snap.get("target_run_state") or coord.get("run_state") or "").strip().upper()
    if eff_sev == "MED" and run_state == "RUN_STATE_RUNNING" and not force:
        return {"allowed": False, "reason": "DEFERRED_MID_TURN", "autonomy": autonomy, "dry_run_only": False, "escalation_eligible": esc_ok, "stats": stats}

    if autonomy["effective"] == "advisory":
        return {"allowed": False, "reason": "ADVISORY_ONLY", "autonomy": autonomy, "dry_run_only": True, "escalation_eligible": esc_ok, "stats": stats}
    return {"allowed": True, "reason": "ALLOWED", "autonomy": autonomy, "dry_run_only": False, "escalation_eligible": esc_ok, "stats": stats}


def _send_tier_payload(
    dest_cid: str,
    envelope: str,
    *,
    tier: str,
    fleet_id: str | None,
    source_ws: Path | str | None,
    steer_runner: Callable[..., Any] | None,
    fleet_poster: Callable[..., Any] | None,
) -> dict[str, Any]:
    if tier == "fleet_board":
        if fleet_poster is not None:
            res = fleet_poster(fleet_id=fleet_id or "", text=envelope)
            return dict(res) if isinstance(res, Mapping) else {"ok": bool(res), "transport": "fleet_poster"}
        env_board = resolve_remote_board_env()
        if env_board:
            return remote_board_post(
                str(env_board["board_url"]),
                str(env_board["token"]),
                text=envelope,
                fleet_id=str(fleet_id or env_board.get("fleet_id") or ""),
                agent="regent",
                kind="control",
            )
        broker = discover_active_broker(include_operator_token=True)
        board_url = str((broker or {}).get("url") or "").strip()
        token = str((broker or {}).get("operator_token") or "").strip()
        if board_url and token:
            return remote_board_post(
                board_url,
                token,
                text=envelope,
                fleet_id=str(fleet_id or (broker or {}).get("fleet_id") or ""),
                agent="regent",
                kind="control",
            )
        if fleet_id:
            try:
                from harness.fleet.board_db import FleetBoardDB, resolve_board_db_path

                db_path = resolve_board_db_path()
                if db_path.is_file():
                    db = FleetBoardDB(db_path)
                    msg = db.post_message(str(fleet_id), "regent", envelope, kind="control")
                    return {"ok": True, "success": True, "transport": "board_db", "message": msg}
            except Exception as exc:  # noqa: BLE001 — fail-open
                return {"ok": False, "success": False, "status": "error", "error": str(exc)}
        return {"ok": False, "success": False, "status": "error", "error": "No active Fleet Board broker discovered."}
    if steer_runner is not None:
        res = steer_runner(dest_cid, envelope)
        return dict(res) if isinstance(res, Mapping) else {"success": bool(res), "transport": "steer_runner"}
    return steer_conversation(
        dest_cid,
        envelope,
        title="Regent Governance Steer",
        source_ws=source_ws,
        intent="steer",
        dry_run=False,
    )


def dispatch_regent_steer(
    target_cid: str,
    *,
    kind: str,
    severity: str,
    message: str,
    fingerprint: str | None = None,
    tier: str = "coordinator",
    worker_cid: str | None = None,
    fleet_id: str | None = None,
    dry_run: bool = True,
    force: bool = False,
    state_dir: Path | None = None,
    policy: Any = None,
    snapshot: Mapping[str, Any] | None = None,
    source_ws: Path | str | None = None,
    steer_runner: Callable[..., Any] | None = None,
    fleet_poster: Callable[..., Any] | None = None,
    metadata_fetcher: Callable[[str], Mapping[str, Any]] | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Sanitize, gate, format, and dispatch a [REGENT-V1] steer with ledger recording."""
    t_cid = str(target_cid or "").strip()
    eff_kind, eff_sev = _norm_kind_sev(kind, severity)
    eff_tier = str(tier or "coordinator").strip().lower()
    if eff_tier not in VALID_STEER_TIERS:
        raise ValueError(f"Invalid Regent steer tier: {tier!r}")
    dest_cid = str(worker_cid or t_cid).strip() if eff_tier == "direct_worker" else t_cid
    caller_cid = str(get_active_conversation_id() or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not t_cid or (
        eff_tier in ("coordinator", "direct_worker")
        and caller_cid
        and caller_cid == dest_cid
    ):
        return {"success": False, "status": "blocked", "reason": "BLOCKED_SELF_TARGET", "target_cid": t_cid}

    ws_path = Path(source_ws).resolve() if source_ws is not None else None
    sanitized_msg, redaction = sanitize_crosstalk_payload(str(message or ""), source_ws=ws_path)
    if redaction.get("dirtyroom_detected"):
        return {"success": False, "status": "blocked", "reason": "BLOCKED_DIRTYROOM", "redaction": redaction, "target_cid": t_cid}

    ts = float(now_ts if now_ts is not None else time.time())
    state = load_regent_state(t_cid, state_dir=state_dir)
    ledger = load_regent_ledger(t_cid, state_dir=state_dir)
    snap: dict[str, Any] = dict(snapshot or {})
    if metadata_fetcher is not None and not snap.get("target_run_state"):
        meta = metadata_fetcher(dest_cid)
        if isinstance(meta, Mapping) and meta.get("run_state"):
            snap["target_run_state"] = str(meta["run_state"])
    if snap and "escalation_eligible" not in snap:
        snap["escalation_eligible"] = evaluate_regent_signals(snap, state, ledger, policy).get("escalation_eligible", False)

    fp = str(fingerprint or _default_fingerprint(eff_kind, dest_cid, sanitized_msg))
    gate = evaluate_steer_gates(
        t_cid, kind=eff_kind, severity=eff_sev, fingerprint=fp,
        state=state, ledger=ledger, snapshot=snap, policy=policy,
        tier=eff_tier, force=force, now_ts=ts,
    )
    steer_id = f"rs-{hashlib.sha256(f'{t_cid}:{fp}:{int(ts)}'.encode('utf-8')).hexdigest()[:8]}"
    summary = str(snap.get("cadence_state") or "")
    envelope = format_regent_v1_envelope(eff_kind, eff_sev, steer_id, dest_cid, summary, sanitized_msg, tier=eff_tier)

    if dry_run or gate["reason"] == "ADVISORY_ONLY":
        return {
            "success": True, "status": "dry_run", "dry_run": True,
            "reason": gate["reason"], "steer_id": steer_id, "tier": eff_tier,
            "fingerprint": fp, "envelope": envelope, "gate": gate, "redaction": redaction,
        }
    if not gate["allowed"]:
        return {
            "success": False, "status": "blocked", "dry_run": False,
            "reason": gate["reason"], "steer_id": steer_id, "tier": eff_tier,
            "fingerprint": fp, "gate": gate, "redaction": redaction,
        }

    send_res = _send_tier_payload(
        dest_cid, envelope, tier=eff_tier, fleet_id=fleet_id,
        source_ws=ws_path, steer_runner=steer_runner, fleet_poster=fleet_poster,
    )
    ok = bool(send_res.get("success") or send_res.get("ok"))
    if ok:
        append_ledger_entry(
            t_cid,
            {
                "steer_id": steer_id, "kind": eff_kind, "severity": eff_sev,
                "tier": eff_tier, "dest_cid": dest_cid, "fingerprint": fp,
                "status": "SENT", "sent_ts": ts, "ignored_ticks": 0,
                "sent_board_seq": int(snap.get("board_head_seq", 0) or 0),
                "message_preview": sanitized_msg[:200],
            },
            state_dir=state_dir,
        )
    return {
        "success": ok, "status": "sent" if ok else "error", "dry_run": False,
        "reason": "SENT" if ok else str(send_res.get("error") or "SEND_FAILED"),
        "steer_id": steer_id, "tier": eff_tier, "fingerprint": fp,
        "envelope": envelope, "gate": gate, "redaction": redaction, "transport": send_res,
    }


def set_regent_control(
    target_cid: str,
    action: str,
    *,
    note: str = "",
    state_dir: Path | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Apply an explicit operator control action to a Regent watch state atomically."""
    t_cid = str(target_cid or "").strip()
    act = str(action or "").strip().lower()
    if not t_cid:
        raise ValueError("target_cid must not be empty")
    if act not in VALID_CONTROL_ACTIONS:
        raise ValueError(f"Invalid control action: {action!r}; expected one of {sorted(VALID_CONTROL_ACTIONS)}")

    ts = float(now_ts if now_ts is not None else time.time())
    state = load_regent_state(t_cid, state_dir=state_dir)
    if act == "arm":
        state["autonomy_override"] = "armed"
        state["paused"] = False
    elif act == "disarm":
        state["autonomy_override"] = "disarmed"
    elif act == "pause":
        state["paused"] = True
    elif act == "resume":
        state["paused"] = False
    elif act == "retire":
        state["retired"] = True
        state["autonomy_override"] = "disarmed"
        state["paused"] = True
        state["retired_at"] = ts
        update_ledger_metrics(t_cid, retired=True, state_dir=state_dir)

    if note:
        state["control_note"] = str(note)[:240]
    state["last_control_action"] = act
    state["last_control_ts"] = ts
    save_regent_state(t_cid, state, state_dir=state_dir)
    return {"target_cid": t_cid, "action": act, "state": state}


__all__ = [
    "VALID_CONTROL_ACTIONS",
    "VALID_STEER_TIERS",
    "dispatch_regent_steer",
    "evaluate_steer_gates",
    "format_regent_v1_envelope",
    "set_regent_control",
]
