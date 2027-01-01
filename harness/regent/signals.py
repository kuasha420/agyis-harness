# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Pure deterministic signal classifier, false-stall disproof, autonomy resolver,
cadence state machine, and closed-loop ledger reconciler for Agyis Regent (ADR-037).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Mapping, Sequence

VALID_SIGNAL_KINDS: frozenset[str] = frozenset({"MACRO", "RUNWAY", "OPS", "CONVERGE"})
VALID_SIGNAL_SEVERITIES: frozenset[str] = frozenset({"MED", "HIGH", "CRITICAL"})
CADENCE_INTERVALS: dict[str, tuple[int, int]] = {
    "CRUISE": (420, 600),
    "WATCHFUL": (300, 360),
    "HOT": (180, 240),
    "CLOSEOUT": (120, 180),
    "RETIRED": (0, 0),
}
_SEVERITY_RANK: dict[str, int] = {"MED": 1, "HIGH": 2, "CRITICAL": 3}
_CHURN_TAG_RE = re.compile(r"\[(?:changes-requested|defect)\]", re.IGNORECASE)
_TARGET_WORKER_RE = re.compile(r"@([a-z0-9][a-z0-9_-]{0,31})", re.IGNORECASE)
_STALL_TAG_RE = re.compile(r"\[stall\]", re.IGNORECASE)
_SCOPE_PARK_RE = re.compile(
    r"\b(?:skipped|missing\s+pcap|parked|deferred\s+pending|unable\s+to\s+verify)\b",
    re.IGNORECASE,
)
_ACTIVE_PROC_CPU_THRESHOLD = 5.0
_SILENT_COORD_ESC_SECONDS = 600.0
_COORD_RED_ESC_PCT = 95.0
_COORD_AMBER_PCT = 70.0
_COORD_RED_PCT = 90.0
_QUOTA_WARN_PCT = 20.0
_QUOTA_CRIT_PCT = 10.0


@dataclass(frozen=True)
class RegentSignal:
    """Typed Regent governance signal emitted during deterministic tick evaluation."""

    code: str
    kind: str
    severity: str
    fingerprint: str
    summary: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize signal into a compact JSON-friendly dict."""
        return {
            "code": self.code,
            "kind": self.kind,
            "severity": self.severity,
            "fingerprint": self.fingerprint,
            "summary": self.summary,
            "evidence": dict(self.evidence),
        }


def _policy_get(policy: Any, name: str, default: Any) -> Any:
    if policy is None:
        return default
    if isinstance(policy, Mapping):
        return policy.get(name, default)
    return getattr(policy, name, default)


def resolve_effective_autonomy(
    state: Mapping[str, Any] | None,
    snapshot: Mapping[str, Any] | None,
    policy: Any = None,
) -> dict[str, Any]:
    """Resolve effective Regent autonomy using strict precedence:
    `disarmed > armed > auto(/goal) > advisory`.
    """
    st = state if isinstance(state, Mapping) else {}
    snap = snapshot if isinstance(snapshot, Mapping) else {}
    state_mode = str(st.get("autonomy_override") or st.get("autonomy") or "").strip().lower()
    policy_mode = str(_policy_get(policy, "default_autonomy", "advisory") or "advisory").strip().lower()
    infer_goal = bool(_policy_get(policy, "infer_goal_autonomy", True))
    goal_active = bool(snap.get("goal_mode_active"))

    if state_mode == "disarmed" or policy_mode == "disarmed":
        source = "state_disarmed" if state_mode == "disarmed" else "policy_disarmed"
        effective = "disarmed"
    elif state_mode == "armed" or policy_mode == "armed":
        source = "state_armed" if state_mode == "armed" else "policy_armed"
        effective = "armed"
    elif goal_active and infer_goal:
        effective = "armed"
        source = "auto_goal"
    else:
        effective = "advisory"
        source = "default_advisory"

    return {
        "effective": effective,
        "source": source,
        "goal_mode_active": goal_active,
        "infer_goal_autonomy": infer_goal,
    }


def _active_workspace_procs(proc_rows: Sequence[Mapping[str, Any]], workspace_root: str) -> list[dict[str, Any]]:
    ws_norm = str(workspace_root or "").strip().replace("\\", "/")
    ws_tail = ws_norm.rstrip("/").rsplit("/", 1)[-1] if ws_norm else ""
    active: list[dict[str, Any]] = []
    for row in proc_rows:
        try:
            cpu = float(row.get("pcpu", 0.0) or 0.0)
        except (TypeError, ValueError):
            cpu = 0.0
        if cpu <= _ACTIVE_PROC_CPU_THRESHOLD:
            continue
        args = str(row.get("args") or "")
        args_norm = args.replace("\\", "/")
        if ws_norm and (ws_norm in args_norm or (ws_tail and len(ws_tail) >= 4 and ws_tail in args_norm)):
            active.append({"pid": row.get("pid"), "pcpu": cpu, "args": args[:140]})
        elif not ws_norm and args:
            active.append({"pid": row.get("pid"), "pcpu": cpu, "args": args[:140]})
    return active


def _classify_runway_signals(
    snapshot: Mapping[str, Any],
    policy: Any,
    signals: list[RegentSignal],
) -> None:
    coord = snapshot.get("coord") if isinstance(snapshot.get("coord"), Mapping) else {}
    coord_pct = float(coord.get("pct", 0.0) or 0.0)
    if coord_pct >= _COORD_RED_PCT:
        signals.append(RegentSignal(
            code="COORD_CONTEXT_RED",
            kind="RUNWAY",
            severity="CRITICAL",
            fingerprint="coord:ctx:red",
            summary=f"Coordinator context fill at {coord_pct:.1f}% (>= {_COORD_RED_PCT:.0f}%).",
            evidence={"pct": coord_pct, "tokens": coord.get("tokens", 0), "window": coord.get("max_context_tokens", 0)},
        ))
    elif coord_pct >= _COORD_AMBER_PCT:
        signals.append(RegentSignal(
            code="COORD_CONTEXT_AMBER",
            kind="RUNWAY",
            severity="HIGH",
            fingerprint="coord:ctx:amber",
            summary=f"Coordinator context fill at {coord_pct:.1f}% (>= {_COORD_AMBER_PCT:.0f}%).",
            evidence={"pct": coord_pct, "tokens": coord.get("tokens", 0), "window": coord.get("max_context_tokens", 0)},
        ))

    worker_amber = float(_policy_get(policy, "worker_amber_pct", 65.0))
    worker_red = float(_policy_get(policy, "worker_red_pct", 85.0))
    for w in snapshot.get("hot_workers") or []:
        if not isinstance(w, Mapping):
            continue
        name = str(w.get("name") or w.get("conversation_id") or "worker")
        pct = float(w.get("pct", 0.0) or 0.0)
        if pct >= worker_red:
            signals.append(RegentSignal(
                code="WORKER_CONTEXT_RED",
                kind="RUNWAY",
                severity="CRITICAL",
                fingerprint=f"worker:{name}:ctx:red",
                summary=f"Worker `{name}` context fill at {pct:.1f}% (>= {worker_red:.0f}%).",
                evidence={"worker": name, "cid": w.get("conversation_id", ""), "pct": pct, "window": w.get("max_context_tokens", 0)},
            ))
        elif pct >= worker_amber:
            signals.append(RegentSignal(
                code="WORKER_CONTEXT_AMBER",
                kind="RUNWAY",
                severity="MED",
                fingerprint=f"worker:{name}:ctx:amber",
                summary=f"Worker `{name}` context fill at {pct:.1f}% (>= {worker_amber:.0f}%).",
                evidence={"worker": name, "cid": w.get("conversation_id", ""), "pct": pct, "window": w.get("max_context_tokens", 0)},
            ))

    self_ctx = snapshot.get("regent_ctx") if isinstance(snapshot.get("regent_ctx"), Mapping) else {}
    self_pct = float(self_ctx.get("pct", 0.0) or 0.0)
    self_limit = float(_policy_get(policy, "self_succession_ctx_pct", 70.0))
    if self_pct >= self_limit:
        signals.append(RegentSignal(
            code="REGENT_SELF_AMBER",
            kind="RUNWAY",
            severity="HIGH",
            fingerprint="regent:self:amber",
            summary=f"Regent self context fill at {self_pct:.1f}% (>= {self_limit:.0f}%) — self-succession advised.",
            evidence={"pct": self_pct, "tokens": self_ctx.get("tokens", 0), "window": self_ctx.get("max_context_tokens", 0)},
        ))


def _classify_stall_and_churn(
    snapshot: Mapping[str, Any],
    signals: list[RegentSignal],
    false_stalls: list[dict[str, Any]],
) -> None:
    ops = snapshot.get("ops") if isinstance(snapshot.get("ops"), Mapping) else {}
    proc_rows = ops.get("proc_rows") if isinstance(ops.get("proc_rows"), Sequence) else []
    ws_root = str(snapshot.get("workspace_root") or "")
    active_procs = _active_workspace_procs(proc_rows, ws_root)

    board_msgs = snapshot.get("board_delta") or []
    stall_msgs = list(snapshot.get("stall_posts") or [])
    if not stall_msgs:
        stall_msgs = [
            m for m in board_msgs
            if isinstance(m, Mapping) and _STALL_TAG_RE.search(str(m.get("text") or ""))
        ]

    if not bool(snapshot.get("goal_complete")) and stall_msgs:
        valid_stalls = [m for m in stall_msgs if isinstance(m, Mapping)]
        if valid_stalls:
            latest = max(valid_stalls, key=lambda m: int(m.get("seq", 0) or 0))
            seq = int(latest.get("seq", 0) or 0)
            text = str(latest.get("text") or "")[:180]
            m_target = _TARGET_WORKER_RE.search(text)
            mentioned = m_target.group(1).lower() if m_target else ""
            resolved = any(
                isinstance(m, Mapping)
                and int(m.get("seq", 0) or 0) > seq
                and str(m.get("agent") or "").strip().lower() in ("coordinator", mentioned)
                for m in board_msgs
            )
            if not resolved:
                if active_procs:
                    record = {"seq": seq, "text": text, "active_procs": active_procs[:3]}
                    false_stalls.append(record)
                    signals.append(RegentSignal(
                        code="FALSE_STALL_ACTIVE_PROC",
                        kind="OPS",
                        severity="MED",
                        fingerprint=f"stall:false:{seq}",
                        summary=f"Disproved stall post #{seq}: {len(active_procs)} live CPU process(es) > {_ACTIVE_PROC_CPU_THRESHOLD:.0f}%.",
                        evidence=record,
                    ))
                else:
                    signals.append(RegentSignal(
                        code="TRUE_STALL",
                        kind="OPS",
                        severity="HIGH",
                        fingerprint=f"stall:true:{seq}",
                        summary=f"Stall post #{seq} has no live workspace CPU process > {_ACTIVE_PROC_CPU_THRESHOLD:.0f}%.",
                        evidence={"seq": seq, "text": text},
                    ))

    # Detect FIX_LOOP_CHURN (>= 3 consecutive [changes-requested]/[defect] posts on same worker/stream).
    streaks: dict[str, int] = {}
    max_streaks: dict[str, int] = {}
    for msg in board_msgs:
        if not isinstance(msg, Mapping):
            continue
        text = str(msg.get("text") or "")
        m_target = _TARGET_WORKER_RE.search(text)
        stream = m_target.group(1).lower() if m_target else str(msg.get("agent") or "board").lower()
        if _CHURN_TAG_RE.search(text):
            streaks[stream] = streaks.get(stream, 0) + 1
            max_streaks[stream] = max(max_streaks.get(stream, 0), streaks[stream])
        else:
            streaks[stream] = 0

    for stream, count in max_streaks.items():
        if count >= 3:
            signals.append(RegentSignal(
                code="FIX_LOOP_CHURN",
                kind="MACRO",
                severity="HIGH",
                fingerprint=f"churn:{stream}",
                summary=f"Fix-loop churn detected on `{stream}`: {count} consecutive defect/changes-requested posts.",
                evidence={"stream": stream, "consecutive_count": count},
            ))

    has_open_defect = any(
        isinstance(m, Mapping) and _CHURN_TAG_RE.search(str(m.get("text") or ""))
        for m in board_msgs
    ) or not bool(snapshot.get("goal_complete"))
    if has_open_defect:
        for msg in board_msgs:
            if not isinstance(msg, Mapping):
                continue
            text = str(msg.get("text") or "")
            m_park = _SCOPE_PARK_RE.search(text)
            if m_park:
                seq = msg.get("seq", 0)
                signals.append(RegentSignal(
                    code="SCOPE_PARK_DETECTED",
                    kind="MACRO",
                    severity="HIGH",
                    fingerprint=f"macro:scope_park:{seq}",
                    summary=f"Premature scope park marker `{m_park.group(0)}` in board post #{seq}.",
                    evidence={"seq": seq, "marker": m_park.group(0), "agent": msg.get("agent", ""), "text": text[:160]},
                ))
                break


def _classify_fleet_signals(
    snapshot: Mapping[str, Any],
    signals: list[RegentSignal],
) -> None:
    fleet = snapshot.get("fleet") if isinstance(snapshot.get("fleet"), Mapping) else {}
    for node in fleet.get("nodes_offline") or []:
        if not isinstance(node, Mapping):
            continue
        alias = str(node.get("alias") or node.get("host") or "node")
        signals.append(RegentSignal(
            code="FLEET_NODE_UNREACHABLE",
            kind="OPS",
            severity="HIGH",
            fingerprint=f"fleet:node:{alias}",
            summary=f"Fleet SSH node `{alias}` is unreachable.",
            evidence=dict(node),
        ))
    for tp in fleet.get("third_party_ttl") or []:
        if not isinstance(tp, Mapping):
            continue
        rem = tp.get("remaining_s")
        if isinstance(rem, (int, float)) and not isinstance(rem, bool) and rem <= 60:
            sid = str(tp.get("session_id") or "3p")
            signals.append(RegentSignal(
                code="FLEET_3P_TTL_EXPIRING",
                kind="OPS",
                severity="MED",
                fingerprint=f"fleet:3p_ttl:{sid}",
                summary=f"3P session `{sid}` cache TTL expiring in {float(rem):.0f}s (<= 60s).",
                evidence={"session_id": sid, "remaining_s": float(rem)},
            ))

    stale_mons = list(snapshot.get("stale_monitors") or [])
    if not stale_mons and isinstance(fleet.get("monitor_cursor_verdicts"), list):
        stale_mons = list(fleet["monitor_cursor_verdicts"])
    for mon in stale_mons:
        if not isinstance(mon, Mapping):
            continue
        m_name = str(mon.get("name") or "monitor")
        sev = "CRITICAL" if str(mon.get("severity") or "").lower() == "halt" else "HIGH"
        signals.append(RegentSignal(
            code="STALE_MONITOR_CURSOR",
            kind="OPS",
            severity=sev,
            fingerprint=f"fleet:monitor:{m_name}",
            summary=str(mon.get("summary") or f"Stale monitor cursor on `{m_name}`."),
            evidence=dict(mon),
        ))


def _classify_ops_and_converge(
    snapshot: Mapping[str, Any],
    signals: list[RegentSignal],
) -> None:
    custom = snapshot.get("custom_probes") if isinstance(snapshot.get("custom_probes"), Mapping) else {}
    for proc in custom.get("process_watchlist") or []:
        if not isinstance(proc, Mapping):
            continue
        orphans = proc.get("orphan_pids") or proc.get("orphans") or []
        excess = bool(proc.get("over_limit") or proc.get("excess"))
        if orphans or excess or proc.get("alert"):
            name = str(proc.get("name") or "watch")
            signals.append(RegentSignal(
                code="ORPHAN_PROCESS_LEAK",
                kind="OPS",
                severity="HIGH",
                fingerprint=f"ops:orphan:{name}",
                summary=f"Process watch `{name}` reported {len(orphans)} orphan(s) (over_limit={excess}).",
                evidence={"name": name, "orphan_pids": list(orphans)[:5], "count": proc.get("count", 0), "over_limit": excess},
            ))

    for metric in custom.get("json_metrics") or []:
        if isinstance(metric, Mapping) and metric.get("warn"):
            name = str(metric.get("name") or "metric")
            pct = float(metric.get("pct", 0.0) or 0.0)
            signals.append(RegentSignal(
                code="BUDGET_WARN",
                kind="OPS",
                severity="CRITICAL" if pct >= 95.0 else "HIGH",
                fingerprint=f"ops:budget:{name}",
                summary=f"Budget probe `{name}` at {pct:.1f}% ({metric.get('value')}/{metric.get('cap')}).",
                evidence=dict(metric),
            ))

    _classify_fleet_signals(snapshot, signals)

    quota = snapshot.get("quota") if isinstance(snapshot.get("quota"), Mapping) else {}
    rem_pct = quota.get("remaining_pct")
    if isinstance(rem_pct, (int, float)) and rem_pct < _QUOTA_WARN_PCT:
        signals.append(RegentSignal(
            code="QUOTA_PRESSURE",
            kind="OPS",
            severity="CRITICAL" if rem_pct < _QUOTA_CRIT_PCT else "HIGH",
            fingerprint="ops:quota:low",
            summary=f"Quota remaining at {float(rem_pct):.1f}% (< {_QUOTA_WARN_PCT:.0f}%).",
            evidence={"remaining_pct": float(rem_pct), "cached": bool(quota.get("cached"))},
        ))

    successor = str(snapshot.get("successor_cid") or "").strip()
    if successor:
        signals.append(RegentSignal(
            code="TARGET_SUCCEEDED_LINEAGE",
            kind="CONVERGE",
            severity="MED",
            fingerprint=f"converge:successor:{successor[:12]}",
            summary=f"Target handed off via crosstalk to successor `{successor[:12]}`.",
            evidence={"successor_cid": successor},
        ))

    if snapshot.get("goal_complete"):
        ops = snapshot.get("ops") if isinstance(snapshot.get("ops"), Mapping) else {}
        git_info = ops.get("git") if isinstance(ops.get("git"), Mapping) else {}
        dirty = int(git_info.get("dirty_count", 0) or 0)
        has_orphans = any(s.code == "ORPHAN_PROCESS_LEAK" for s in signals)
        if dirty > 0 or has_orphans:
            signals.append(RegentSignal(
                code="CLOSEOUT_HYGIENE_DIRTY",
                kind="CONVERGE",
                severity="MED",
                fingerprint="converge:closeout:dirty",
                summary=f"Goal complete, but closeout hygiene is dirty (dirty_files={dirty}, orphans={has_orphans}).",
                evidence={"dirty_count": dirty, "has_orphans": has_orphans},
            ))
        else:
            signals.append(RegentSignal(
                code="GOAL_COMPLETE_CLEAN",
                kind="CONVERGE",
                severity="MED",
                fingerprint="converge:goal:clean",
                summary="Goal complete with clean git tree and zero orphan processes.",
                evidence={"dirty_count": 0, "has_orphans": False},
            ))


def _reconcile_ledger(
    ledger: Mapping[str, Any] | None,
    active_fps: set[str],
    snapshot: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], int]:
    entries = (ledger or {}).get("entries") if isinstance(ledger, Mapping) else []
    if not isinstance(entries, Sequence):
        return [], 0
    coord = snapshot.get("coord") if isinstance(snapshot.get("coord"), Mapping) else {}
    coord_last_ts = float(coord.get("last_ts", 0.0) or 0.0)
    last_coord_seq = int(snapshot.get("last_coord_seq", 0) or 0)
    updates: list[dict[str, Any]] = []
    max_high_ignored = 0

    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        status = str(entry.get("status") or "").upper()
        if status not in ("SENT", "ACKNOWLEDGED"):
            if status == "IGNORED" and str(entry.get("severity") or "").upper() in ("HIGH", "CRITICAL"):
                max_high_ignored = max(max_high_ignored, int(entry.get("ignored_ticks", 1) or 1))
            continue
        fp = str(entry.get("fingerprint") or "")
        sev = str(entry.get("severity") or "MED").upper()
        ignored_ticks = int(entry.get("ignored_ticks", 0) or 0)
        sent_ts = float(entry.get("sent_ts", 0.0) or 0.0)
        sent_seq = int(entry.get("sent_board_seq", 0) or 0)

        if fp and fp not in active_fps:
            new_status = "RESOLVED"
        elif (sent_ts > 0 and coord_last_ts > sent_ts) or (sent_seq > 0 and last_coord_seq > sent_seq):
            new_status = "ACKNOWLEDGED"
        else:
            ignored_ticks += 1
            new_status = "IGNORED"

        if new_status == "IGNORED" and sev in ("HIGH", "CRITICAL"):
            max_high_ignored = max(max_high_ignored, ignored_ticks)
        updates.append({
            "steer_id": entry.get("steer_id", ""),
            "fingerprint": fp,
            "old_status": status,
            "new_status": new_status,
            "ignored_ticks": ignored_ticks,
            "severity": sev,
        })
    return updates, max_high_ignored


def _select_cadence(
    signals: Sequence[RegentSignal],
    snapshot: Mapping[str, Any],
    policy: Any,
) -> tuple[str, int]:
    min_iv = max(30, int(_policy_get(policy, "min_interval_seconds", 180)))
    max_iv = max(min_iv, int(_policy_get(policy, "max_interval_seconds", 600)))
    codes = {s.code for s in signals}

    if "TARGET_SUCCEEDED_LINEAGE" in codes or "GOAL_COMPLETE_CLEAN" in codes:
        return "RETIRED", 0
    if snapshot.get("goal_complete") or "CLOSEOUT_HYGIENE_DIRTY" in codes:
        lo, hi = CADENCE_INTERVALS["CLOSEOUT"]
        return "CLOSEOUT", max(60, min(max_iv, max(lo, min(min_iv, hi))))
    if any(s.severity == "CRITICAL" for s in signals) or "FIX_LOOP_CHURN" in codes:
        lo, _ = CADENCE_INTERVALS["HOT"]
        return "HOT", max(min_iv, min(max_iv, lo))
    if any(s.severity == "HIGH" for s in signals) or "WORKER_CONTEXT_AMBER" in codes or "COORD_CONTEXT_AMBER" in codes:
        lo, _ = CADENCE_INTERVALS["WATCHFUL"]
        return "WATCHFUL", max(min_iv, min(max_iv, lo))
    return "CRUISE", max_iv


def evaluate_regent_signals(
    snapshot: Mapping[str, Any],
    state: Mapping[str, Any] | None = None,
    ledger: Mapping[str, Any] | None = None,
    policy: Any = None,
) -> dict[str, Any]:
    """Classify Regent signals, disprove false stalls, resolve autonomy & cadence,
    reconcile ledger entries, and determine Tier B escalation eligibility.
    """
    signals: list[RegentSignal] = []
    false_stalls: list[dict[str, Any]] = []
    _classify_runway_signals(snapshot, policy, signals)
    _classify_stall_and_churn(snapshot, signals, false_stalls)
    _classify_ops_and_converge(snapshot, signals)

    signals.sort(key=lambda s: (-_SEVERITY_RANK.get(s.severity, 0), s.code, s.fingerprint))
    deduped: list[RegentSignal] = []
    seen_keys: set[tuple[str, str]] = set()
    for sig in signals:
        key = (sig.code, sig.fingerprint)
        if key not in seen_keys:
            seen_keys.add(key)
            deduped.append(sig)
    signals = deduped
    active_fps = {s.fingerprint for s in signals if s.fingerprint}
    updates, max_high_ignored = _reconcile_ledger(ledger, active_fps, snapshot)
    cadence_state, suggested_interval = _select_cadence(signals, snapshot, policy)
    autonomy = resolve_effective_autonomy(state, snapshot, policy)

    coord = snapshot.get("coord") if isinstance(snapshot.get("coord"), Mapping) else {}
    coord_pct = float(coord.get("pct", 0.0) or 0.0)
    coord_silent_s = float(coord.get("silent_seconds", 0.0) or 0.0)
    backoff_limit = max(1, int(_policy_get(policy, "ignored_backoff_limit", 2)))
    allow_tier_b = bool(_policy_get(policy, "allow_tier_b_escalation", True))
    escalation_eligible = bool(
        allow_tier_b
        and (
            max_high_ignored >= backoff_limit
            or coord_pct >= _COORD_RED_ESC_PCT
            or (coord_silent_s > _SILENT_COORD_ESC_SECONDS and coord_pct > 0.0)
        )
    )

    return {
        "signals": [s.to_dict() for s in signals],
        "cadence_state": cadence_state,
        "suggested_interval_s": suggested_interval,
        "false_stalls_disproved": false_stalls,
        "reconciled_ledger_updates": updates,
        "escalation_eligible": escalation_eligible,
        "autonomy": autonomy,
    }


__all__ = [
    "CADENCE_INTERVALS",
    "RegentSignal",
    "VALID_SIGNAL_KINDS",
    "VALID_SIGNAL_SEVERITIES",
    "evaluate_regent_signals",
    "resolve_effective_autonomy",
]
