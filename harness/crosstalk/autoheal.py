# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Watchtower v2 — D6-Guarded Autonomous /crosstalk Auto-Heal Dispatcher.

Enforces allowlist-only P0 (`health`/`env`), mandatory D6 dry-run preflight,
cooldown/daily-cap ledger (`dispatch_ledger.json`), circuit breaker
(`dispatch_policy.json`, default `armed=False`), and zero polling (PSL-INV-004).
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any, Callable

from harness.crosstalk.crosstalk import handoff_conversation
from harness.utils.state import atomic_write_json as _state_atomic_write_json
from harness.watchtower.scanners import resolve_watchtower_state_dir

ALLOWED_KINDS = frozenset({"health", "env"})
POLICY_FILENAME = "dispatch_policy.json"
LEDGER_FILENAME = "dispatch_ledger.json"

DEFAULT_POLICY: dict[str, Any] = {
    "armed": False,
    "paused": False,
    "cooldown_s": 7200,
    "max_daily_per_id": 3,
    "max_hops": 2,
    "model": "flash",
}

HandoffRunner = Callable[..., dict[str, Any]]

_ERROR_STATUSES = frozenset({"blocked", "error", "rpc_error", "not_found", "ambiguous", "sandbox_blocked"})


def _local_tz() -> datetime.tzinfo:
    return datetime.datetime.now().astimezone().tzinfo or datetime.timezone.utc


def _fmt_local(ts: float, fmt: str) -> str:
    return datetime.datetime.fromtimestamp(ts, tz=_local_tz()).strftime(fmt)


def resolve_policy_path(state_dir: str | Path | None = None) -> Path:
    return resolve_watchtower_state_dir(state_dir) / POLICY_FILENAME


def resolve_ledger_path(state_dir: str | Path | None = None) -> Path:
    return resolve_watchtower_state_dir(state_dir) / LEDGER_FILENAME


def atomic_write_json(path: str | Path, data: dict[str, Any]) -> None:
    """Atomically persist a JSON dictionary with 2-space indentation."""
    _state_atomic_write_json(Path(path), data, indent=2, ensure_ascii=False, trailing_newline=True)


def load_policy(path: str | Path | None = None, *, state_dir: str | Path | None = None) -> dict[str, Any]:
    """Load auto-heal policy, defaulting to ``armed=False`` (dry_run)."""
    target = Path(path) if path is not None else resolve_policy_path(state_dir)
    policy = dict(DEFAULT_POLICY)
    if target.is_file():
        try:
            raw = json.loads(target.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw, dict):
                policy.update(raw)
        except (OSError, ValueError):
            pass
    return policy


def save_policy(policy: dict[str, Any], path: str | Path | None = None, *, state_dir: str | Path | None = None) -> Path:
    """Atomically save normalized policy dictionary and return its path."""
    target = Path(path) if path is not None else resolve_policy_path(state_dir)
    atomic_write_json(target, {**DEFAULT_POLICY, **policy})
    return target


def update_policy(
    *,
    arm: bool = False,
    disarm: bool = False,
    pause: bool = False,
    resume: bool = False,
    state_dir: str | Path | None = None,
    path: str | Path | None = None,
) -> dict[str, Any]:
    """Apply circuit-breaker policy flag transitions and persist atomically."""
    target = Path(path) if path is not None else resolve_policy_path(state_dir)
    policy = load_policy(target)
    if arm:
        policy["armed"] = True
        policy["paused"] = False
    if disarm:
        policy["armed"] = False
    if pause:
        policy["paused"] = True
    if resume:
        policy["paused"] = False
    save_policy(policy, target)
    return policy


def load_ledger(path: str | Path | None = None, *, state_dir: str | Path | None = None) -> dict[str, Any]:
    """Load dispatch ledger from disk, returning a fresh structure if missing or invalid."""
    target = Path(path) if path is not None else resolve_ledger_path(state_dir)
    if target.is_file():
        try:
            raw = json.loads(target.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw, dict) and isinstance(raw.get("records"), dict):
                return raw
        except (OSError, ValueError):
            pass
    return {"updated_ts": 0, "records": {}}


def is_eligible_item(item: dict[str, Any]) -> bool:
    """Strict allowlist boundary: ONLY health/env P0s explicitly marked remediation-eligible."""
    if not isinstance(item, dict) or item.get("tier") != "p0" or item.get("kind") not in ALLOWED_KINDS:
        return False
    if not str(item.get("id") or "").strip():
        return False
    rem = item.get("remediation")
    if not isinstance(rem, dict) or rem.get("eligible") is not True:
        return False
    return all(str(rem.get(k) or "").strip() for k in ("target_project", "title", "task"))


def evaluate_gate(
    item: dict[str, Any],
    ledger: dict[str, Any],
    policy: dict[str, Any],
    now_ts: float,
) -> tuple[bool, str]:
    """Check allowlist, circuit breaker, cooldown, and local-day dispatch cap."""
    if not is_eligible_item(item):
        return False, "NOT_ELIGIBLE"
    if policy.get("paused"):
        return False, "PAUSED"

    iid = str(item.get("id") or "")
    records = ledger.get("records") if isinstance(ledger.get("records"), dict) else {}
    rec = records.get(iid)
    if not isinstance(rec, dict):
        return True, "READY"

    if rec.get("status") == "DISPATCHED":
        last_ts = float(rec.get("dispatched_ts") or 0)
        cooldown_s = int(policy.get("cooldown_s", DEFAULT_POLICY["cooldown_s"]))
        elapsed = now_ts - last_ts
        if elapsed < cooldown_s:
            rem_m = max(0, int((cooldown_s - elapsed) // 60))
            return False, f"COOLDOWN({rem_m}m)"

    today = _fmt_local(now_ts, "%Y-%m-%d")
    daily_cnt = int(rec.get("daily_count") or 0) if rec.get("daily_date") == today else 0
    max_daily = int(policy.get("max_daily_per_id", DEFAULT_POLICY["max_daily_per_id"]))
    if daily_cnt >= max_daily:
        return False, f"DAILY_CAP({daily_cnt}/{max_daily})"
    return True, "READY"


def reconcile_resolved(active_p0_ids: set[str], ledger: dict[str, Any], now_ts: float) -> list[str]:
    """Auto-mark previously DISPATCHED entries as RESOLVED and prune cleared DRY_RUN ghosts once P0 clears."""
    resolved_now: list[str] = []
    prune_ids: list[str] = []
    local_str = _fmt_local(now_ts, "%Y-%m-%d %H:%M %z")
    records = ledger.get("records") if isinstance(ledger.get("records"), dict) else {}
    for iid, rec in records.items():
        if not isinstance(rec, dict) or iid in active_p0_ids:
            continue
        status = rec.get("status")
        if status == "DISPATCHED":
            rec["status"] = "RESOLVED"
            rec["resolved_ts"] = int(now_ts)
            rec["resolved_local"] = local_str
            resolved_now.append(iid)
        elif status == "DRY_RUN":
            if int(rec.get("daily_count") or 0) > 0:
                rec["status"] = "RESOLVED"
                rec["resolved_ts"] = int(now_ts)
                rec["resolved_local"] = local_str
            else:
                prune_ids.append(iid)
    for iid in prune_ids:
        records.pop(iid, None)
    return resolved_now


def build_handoff_kwargs(item: dict[str, Any], policy: dict[str, Any], *, send: bool) -> dict[str, Any]:
    """Build direct keyword arguments for ``handoff_conversation``."""
    rem = item["remediation"]
    summary = str(rem.get("summary") or item.get("sub") or item.get("title") or "").strip()[:300]
    task = str(rem["task"]).strip()[:700]
    brief = f"## Summary\n{summary}\n\n## Task\n{task}" if summary else task
    return {
        "target": str(rem["target_project"]).strip(), "brief": brief, "intent": "handoff",
        "title": str(rem["title"]).strip()[:96],
        "role_hint": str(rem.get("role") or "investigator").strip() or "investigator",
        "max_hops": int(policy.get("max_hops", DEFAULT_POLICY["max_hops"])),
        "model": str(policy.get("model") or DEFAULT_POLICY["model"]).strip() or "flash",
        "tags": ["watchtower-autoheal", "env-health", "p0"], "strict": True, "dry_run": not send,
    }


def default_handoff_runner(item: dict[str, Any], policy: dict[str, Any], *, send: bool) -> dict[str, Any]:
    """Invoke ``handoff_conversation`` directly in Python without any shell wrapper."""
    return handoff_conversation(**build_handoff_kwargs(item, policy, send=send))


def extract_preflight_summary(
    resp: dict[str, Any],
    *,
    expected_status: str | None = None,
) -> dict[str, Any]:
    """Inspect a handoff response for all D6 block, sandbox, and error signals."""
    if not isinstance(resp, dict):
        resp = {"success": False, "status": "error", "error": "Invalid handoff response"}
    red = resp.get("redaction") if isinstance(resp.get("redaction"), dict) else {}
    target = resp.get("target") if isinstance(resp.get("target"), dict) else {}
    blocked_cats = list(red.get("blocked_categories") or [])
    status = str(resp.get("status") or "").strip().lower()
    is_blocked = bool(
        resp.get("blocked")
        or resp.get("sandbox_blocked")
        or red.get("has_blocked_refs")
        or red.get("dirtyroom_detected")
        or blocked_cats
        or status == "blocked"
    )
    has_error = bool(resp.get("error")) or (status in _ERROR_STATUSES)
    status_ok = (status == expected_status) if expected_status is not None else (status in ("dry_run", "dispatched"))
    target_ok = (
        (not target)
        or (
            target.get("success", True) is not False
            and target.get("status") in ("resolved", "ok", None)
        )
    )
    return {
        "ok": bool(resp.get("success", False)) and not is_blocked and not has_error and target_ok and status_ok,
        "blocked": is_blocked,
        "sandbox_blocked": bool(resp.get("sandbox_blocked")),
        "blocked_categories": blocked_cats,
        "dirtyroom_detected": bool(red.get("dirtyroom_detected")),
        "has_blocked_refs": bool(red.get("has_blocked_refs")),
        "secrets_redacted": int(red.get("secrets_redacted") or 0),
        "paths_anonymized": int(red.get("paths_anonymized") or 0),
        "hop": resp.get("hop"),
        "max_hops": resp.get("max_hops"),
        "target_project": str(target.get("name") or resp.get("target_project") or ""),
        "visibility_crossing": str(resp.get("visibility_crossing") or ""),
        "conversation_id": str(resp.get("conversation_id") or ""),
        "status": status,
        "error": str(resp.get("error") or ""),
    }


def _process_eligible_item(
    item: dict[str, Any],
    *,
    ledger: dict[str, Any],
    policy: dict[str, Any],
    now_ts: float,
    want_send: bool,
    runner: HandoffRunner,
) -> dict[str, Any]:
    """Evaluate gate, execute mandatory D6 preflight, and optionally send once."""
    iid = str(item.get("id") or "")
    ok_gate, reason = evaluate_gate(item, ledger, policy, now_ts)
    if not ok_gate:
        return {"id": iid, "action": "SKIPPED", "reason": reason}

    resp_dry = runner(item, policy, send=False)
    pre = extract_preflight_summary(resp_dry, expected_status="dry_run")
    if not pre["ok"] or pre["status"] != "dry_run":
        return {"id": iid, "action": "BLOCKED_D6", "preflight": pre}

    local_str, today = _fmt_local(now_ts, "%H:%M %z"), _fmt_local(now_ts, "%Y-%m-%d")
    records = ledger["records"]
    prev_rec = records.get(iid) if isinstance(records.get(iid), dict) else {}

    if not want_send:
        if prev_rec.get("status") != "DISPATCHED":
            records[iid] = {
                "id": iid, "title": item["remediation"]["title"],
                "target_project": item["remediation"]["target_project"],
                "status": "DRY_RUN", "preflight": pre,
                "dispatched_local": local_str, "dispatched_ts": int(now_ts),
                "daily_date": prev_rec.get("daily_date", today),
                "daily_count": int(prev_rec.get("daily_count") or 0),
            }
        return {"id": iid, "action": "DRY_RUN_OK", "preflight": pre}

    resp_send = runner(item, policy, send=True)
    sent = extract_preflight_summary(resp_send, expected_status="dispatched")
    cid = sent["conversation_id"]
    if not sent["ok"] or sent["status"] != "dispatched" or not cid:
        return {"id": iid, "action": "SEND_FAILED", "preflight": sent, "response": resp_send}

    prev_cnt = int(prev_rec.get("daily_count") or 0) if prev_rec.get("daily_date") == today else 0
    records[iid] = {
        "id": iid, "title": item["remediation"]["title"],
        "target_project": item["remediation"]["target_project"],
        "status": "DISPATCHED", "conversation_id": cid,
        "dispatched_local": local_str, "dispatched_ts": int(now_ts),
        "daily_date": today, "daily_count": prev_cnt + 1, "preflight": pre,
    }
    return {"id": iid, "action": "DISPATCHED", "conversation_id": cid, "preflight": pre}


def run_dispatch_cycle(
    state: dict[str, Any],
    mode: str = "dry_run",
    *,
    state_dir: str | Path | None = None,
    runner: HandoffRunner | None = None,
    now_ts: float | None = None,
    item_id: str | None = None,
) -> dict[str, Any]:
    """Evaluate Watchtower state, reconcile resolved P0s, run D6 preflight, and dispatch."""
    eff_now = float(now_ts) if now_ts is not None else datetime.datetime.now(datetime.timezone.utc).timestamp()
    eff_runner = runner or default_handoff_runner
    policy_path = resolve_policy_path(state_dir)
    ledger_path = resolve_ledger_path(state_dir)

    policy = load_policy(policy_path)
    ledger = load_ledger(ledger_path)

    items = state.get("items", []) if isinstance(state, dict) and isinstance(state.get("items"), list) else []
    active_p0_ids = {str(i.get("id")) for i in items if isinstance(i, dict) and i.get("tier") == "p0" and i.get("id")}
    resolved = reconcile_resolved(active_p0_ids, ledger, eff_now)

    paused = bool(policy.get("paused"))
    want_send = (mode == "send") or (mode == "auto" and bool(policy.get("armed")) and not paused)
    eff_mode = "paused" if paused else ("armed" if want_send else "dry_run")

    if item_id is not None:
        matched = next(
            (it for it in items if isinstance(it, dict) and str(it.get("id") or "") == item_id),
            None,
        )
        if matched is None or not is_eligible_item(matched):
            if resolved:
                ledger["updated_ts"] = int(eff_now)
                atomic_write_json(ledger_path, ledger)
            return {
                "ok": False,
                "error": f"Item '{item_id}' is not eligible for D6 auto-heal (health/env P0 allowlist only).",
                "mode": eff_mode,
                "resolved": resolved,
                "results": [],
                "ledger_path": str(ledger_path),
                "policy_path": str(policy_path),
            }
        target_items = [matched]
    else:
        target_items = [it for it in items if is_eligible_item(it)]

    results: list[dict[str, Any]] = [
        _process_eligible_item(
            item,
            ledger=ledger,
            policy=policy,
            now_ts=eff_now,
            want_send=want_send,
            runner=eff_runner,
        )
        for item in target_items
    ]

    ledger["updated_ts"] = int(eff_now)
    atomic_write_json(ledger_path, ledger)
    if not policy_path.is_file():
        save_policy(policy, policy_path)

    return {
        "ok": True,
        "mode": eff_mode,
        "resolved": resolved,
        "results": results,
        "ledger_path": str(ledger_path),
        "policy_path": str(policy_path),
    }


def format_autoheal_report(out: dict[str, Any]) -> str:
    """Format a concise human-readable report from ``run_dispatch_cycle`` output."""
    resolved = out.get("resolved") or []
    results = out.get("results") or []
    lines = [
        f"CROSSTALK-AUTOHEAL mode={out.get('mode', 'dry_run')} "
        f"resolved={len(resolved)} processed={len(results)}"
    ]
    if out.get("ok") is False and out.get("error"):
        lines.append(f"  - ERROR: {out['error']}")
    for iid in resolved:
        lines.append(f"  - RESOLVED: {iid}")
    for entry in results:
        action = str(entry.get("action") or "UNKNOWN")
        iid = str(entry.get("id") or "")
        if action == "DISPATCHED":
            lines.append(f"  - DISPATCHED {iid} -> conversation://{entry.get('conversation_id', '')}")
        elif action == "DRY_RUN_OK":
            pre = entry.get("preflight") or {}
            lines.append(
                f"  - DRY_RUN_OK {iid} -> project={pre.get('target_project', '')} "
                f"hop={pre.get('hop')}/{pre.get('max_hops')} "
                f"redacted={pre.get('secrets_redacted', 0)} "
                f"paths={pre.get('paths_anonymized', 0)} "
                f"blocked={pre.get('blocked_categories', [])}"
            )
        elif action == "BLOCKED_D6":
            pre = entry.get("preflight") or {}
            lines.append(
                f"  - BLOCKED_D6 {iid} (dirtyroom={pre.get('dirtyroom_detected', False)} "
                f"categories={pre.get('blocked_categories', [])} error={pre.get('error', '')})"
            )
        else:
            lines.append(f"  - {action} {iid} ({entry.get('reason', '')})")
    return "\n".join(lines)


__all__ = [
    "ALLOWED_KINDS", "DEFAULT_POLICY", "LEDGER_FILENAME", "POLICY_FILENAME",
    "atomic_write_json", "build_handoff_kwargs", "default_handoff_runner",
    "evaluate_gate", "extract_preflight_summary", "format_autoheal_report",
    "is_eligible_item", "load_ledger", "load_policy", "reconcile_resolved",
    "resolve_ledger_path", "resolve_policy_path", "run_dispatch_cycle",
    "save_policy", "update_policy",
]
