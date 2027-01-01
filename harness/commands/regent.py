# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""CLI handler for `agyis regent` (ADR-037, subcommand #35)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List

from harness.policy.loader import load_policy
from harness.regent.escalation import build_strategist_prompt, should_escalate_to_strategist
from harness.regent.launcher import attach_hot_btw, launch_cold_sovereign
from harness.regent.probe import format_compact_probe, run_regent_probe
from harness.regent.state import list_regent_watches, load_regent_ledger, load_regent_state
from harness.regent.steer import dispatch_regent_steer, set_regent_control
from harness.regent.succession import execute_regent_succession, follow_target_lineage
from harness.runtime.feature_flags import is_feature_enabled


def _emit(payload: Dict[str, Any], *, as_json: bool, text: str) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, default=str))
    else:
        print(text)


def _check_feature_flag(args: argparse.Namespace, as_json: bool) -> int | None:
    if getattr(args, "force", False) or is_feature_enabled("regent_governor"):
        return None
    msg = "Feature flag 'regent_governor' is disabled. Enable with: agyis flags enable regent_governor"
    _emit(
        {
            "ok": False,
            "error": "feature_flag_disabled",
            "flag": "regent_governor",
            "message": msg,
            "hint": "agyis flags enable regent_governor",
        },
        as_json=as_json,
        text=msg,
    )
    return 2


def _autonomy_from_args(args: argparse.Namespace) -> str:
    return "armed" if getattr(args, "arm", False) else "advisory"


def _summarize_ab_roi(rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    buckets: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        mode = str(row.get("mode") or "unknown")
        b = buckets.setdefault(
            mode,
            {
                "watches": 0,
                "ticks_total": 0,
                "ticks_silent": 0,
                "steers_sent": 0,
                "steers_acked": 0,
                "steers_resolved": 0,
                "steers_ignored": 0,
                "input_tokens": 0,
                "cache_read_tokens": 0,
                "output_tokens": 0,
            },
        )
        m = row.get("metrics") if isinstance(row.get("metrics"), dict) else {}
        b["watches"] += 1
        b["ticks_total"] += int(m.get("ticks_total", 0) or 0)
        b["ticks_silent"] += int(m.get("ticks_silent", 0) or 0)
        b["steers_sent"] += int(m.get("steers_sent", 0) or 0)
        b["steers_acked"] += int(m.get("steers_acked", 0) or 0)
        b["steers_resolved"] += int(m.get("steers_resolved", 0) or 0)
        b["steers_ignored"] += int(m.get("steers_ignored", 0) or 0)
        b["input_tokens"] += int(m.get("regent_input_tokens", 0) or 0)
        b["cache_read_tokens"] += int(m.get("regent_cache_read_tokens", 0) or 0)
        b["output_tokens"] += int(m.get("regent_output_tokens", 0) or 0)
    return buckets


def _format_status_table(rows: List[Dict[str, Any]], ab_roi: Dict[str, Dict[str, Any]]) -> str:
    if not rows:
        return "No active Regent watches."
    lines = ["TARGET           MODE            AUTONOMY  TICKS  SILENT  STEERS  TOKENS"]
    for row in rows:
        m = row.get("metrics") if isinstance(row.get("metrics"), dict) else {}
        tok = int(m.get("regent_input_tokens", 0) or 0) + int(m.get("regent_cache_read_tokens", 0) or 0)
        lines.append(
            f"{str(row.get('target_cid', ''))[:16]:16} "
            f"{str(row.get('mode') or 'unknown'):15} "
            f"{str(row.get('autonomy_override') or 'advisory'):9} "
            f"{int(m.get('ticks_total', 0) or 0):5d}  "
            f"{int(m.get('ticks_silent', 0) or 0):6d}  "
            f"{int(m.get('steers_sent', 0) or 0):6d}  "
            f"{tok:6d}"
        )
    if ab_roi:
        lines.append("")
        lines.append("A/B ROI BY MODE:")
        for mode, stats in sorted(ab_roi.items()):
            tot = stats["ticks_total"]
            silent_pct = (100.0 * stats["ticks_silent"] / tot) if tot else 0.0
            lines.append(
                f"  {mode:15} watches={stats['watches']} ticks={tot} "
                f"silent={silent_pct:.1f}% steers={stats['steers_sent']} "
                f"resolved={stats['steers_resolved']} tok={stats['input_tokens'] + stats['cache_read_tokens']}"
            )
    return "\n".join(lines)


def _format_retire_summary(target_cid: str, state: Dict[str, Any], ledger: Dict[str, Any]) -> str:
    m = ledger.get("metrics") if isinstance(ledger.get("metrics"), dict) else {}
    return "\n".join([
        f"# Regent Summary: `{target_cid}`",
        "",
        f"- **Mode**: `{state.get('mode') or m.get('mode') or 'unknown'}`",
        f"- **Autonomy**: `{state.get('autonomy_override') or 'advisory'}`",
        f"- **Ticks**: `{int(m.get('ticks_total', 0) or 0)}` (silent: `{int(m.get('ticks_silent', 0) or 0)}`)",
        f"- **Steers**: sent=`{int(m.get('steers_sent', 0) or 0)}`, acked=`{int(m.get('steers_acked', 0) or 0)}`, "
        f"resolved=`{int(m.get('steers_resolved', 0) or 0)}`, ignored=`{int(m.get('steers_ignored', 0) or 0)}`",
        f"- **False Stalls Disproved**: `{int(m.get('false_stalls_disproved', 0) or 0)}`",
        f"- **Self-Successions**: `{int(m.get('self_successions', 0) or 0)}`",
        f"- **Retired At**: `{m.get('retired_at') or state.get('retired_at') or ''}`",
        "",
    ])


def _handle_probe(args: argparse.Namespace, as_json: bool) -> int:
    ws_root = args.workspace or Path.cwd()
    policy = load_policy(workspace_root=ws_root).regent
    snap = run_regent_probe(
        args.target_cid,
        workspace_root=ws_root,
        brain_dir=args.brain_dir,
        state_dir=args.state_dir,
        policy=policy,
        advance_cursor=not bool(args.no_advance),
    )
    if as_json:
        print(json.dumps(snap, indent=2, default=str))
    elif args.compact:
        print(format_compact_probe(snap))
    else:
        print(format_compact_probe(snap))
    return 0


def _handle_attach(args: argparse.Namespace, as_json: bool) -> int:
    try:
        res = attach_hot_btw(
            target_cid=args.target_cid,
            autonomy=_autonomy_from_args(args),
            workspace_root=args.workspace,
            brain_dir=args.brain_dir,
            state_dir=args.state_dir,
        )
    except ValueError as exc:
        _emit({"ok": False, "error": str(exc)}, as_json=as_json, text=f"Error: {exc}")
        return 1
    _emit(
        res,
        as_json=as_json,
        text=f"Attached Hot /btw Regent to {res['pill']} (autonomy={res['autonomy_override']}).",
    )
    return 0


def _handle_watch(args: argparse.Namespace, as_json: bool) -> int:
    dry_run = not bool(args.send)
    res = launch_cold_sovereign(
        args.target_cid,
        workspace_root=args.workspace or Path.cwd(),
        brain_dir=args.brain_dir,
        state_dir=args.state_dir,
        model=args.model,
        autonomy=_autonomy_from_args(args),
        dry_run=dry_run,
    )
    mode_lbl = "DRY-RUN preview" if dry_run else f"launched {res.get('regent_cid') or 'unknown'}"
    _emit(
        res,
        as_json=as_json,
        text=f"Cold Sovereign Regent ({mode_lbl}) for {res.get('pill')} model={res.get('model_canonical')}.",
    )
    return 0 if res.get("ok") else 1


def _handle_steer(args: argparse.Namespace, as_json: bool) -> int:
    dry_run = not bool(args.send)
    ws_root = args.workspace or Path.cwd()
    policy = load_policy(workspace_root=ws_root).regent
    res = dispatch_regent_steer(
        args.target_cid,
        kind=args.kind,
        severity=args.severity,
        message=args.message,
        tier=args.tier,
        worker_cid=args.worker_cid,
        fleet_id=args.fleet_id,
        dry_run=dry_run,
        force=bool(args.force),
        policy=policy,
        source_ws=ws_root,
        state_dir=args.state_dir,
    )
    is_ok = bool(res.get("ok") or res.get("success"))
    status = str(res.get("status") or ("ok" if is_ok else "blocked"))
    _emit(
        {"ok": is_ok, **res},
        as_json=as_json,
        text=f"Regent steer [{args.kind}/{args.severity}] target={args.target_cid} status={status} dry_run={dry_run}",
    )
    return 0 if is_ok else 1


def _handle_status(args: argparse.Namespace, as_json: bool) -> int:
    rows: List[Dict[str, Any]] = []
    if args.target_cid:
        st = load_regent_state(args.target_cid, state_dir=args.state_dir)
        led = load_regent_ledger(args.target_cid, state_dir=args.state_dir)
        if st or led.get("entries") or (led.get("metrics") or {}).get("ticks_total"):
            rows.append({
                "target_cid": args.target_cid,
                "mode": st.get("mode") or (led.get("metrics") or {}).get("mode"),
                "autonomy_override": st.get("autonomy_override") or "advisory",
                "state": st,
                "metrics": led.get("metrics") or {},
            })
    else:
        for watch in list_regent_watches(state_dir=args.state_dir, include_retired=bool(args.all)):
            cid = str(watch.get("target_cid") or "")
            st = watch.get("state") if isinstance(watch.get("state"), dict) else {}
            metrics = watch.get("metrics") if isinstance(watch.get("metrics"), dict) else {}
            rows.append({
                "target_cid": cid,
                "mode": st.get("mode") or metrics.get("mode"),
                "autonomy_override": st.get("autonomy_override") or "advisory",
                "state": st,
                "metrics": metrics,
            })
    ab_roi = _summarize_ab_roi(rows)
    payload = {"ok": True, "watches": rows, "ab_roi": ab_roi}
    _emit(payload, as_json=as_json, text=_format_status_table(rows, ab_roi))
    return 0


def _handle_control(args: argparse.Namespace, as_json: bool) -> int:
    action = str(args.regent_action)
    raw = set_regent_control(
        args.target_cid,
        action,
        note=str(getattr(args, "note", "") or ""),
        state_dir=args.state_dir,
    )
    res: Dict[str, Any] = {"ok": True, **raw}
    if action == "retire" and getattr(args, "write_summary", None) is not None:
        out_path = Path(args.write_summary)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        st = load_regent_state(args.target_cid, state_dir=args.state_dir)
        led = load_regent_ledger(args.target_cid, state_dir=args.state_dir)
        out_path.write_text(_format_retire_summary(args.target_cid, st, led), encoding="utf-8")
        res["summary_path"] = str(out_path)
    _emit(
        res,
        as_json=as_json,
        text=f"Regent control '{action}' applied to {args.target_cid}.",
    )
    return 0


def _handle_succeed(args: argparse.Namespace, as_json: bool) -> int:
    dry_run = not bool(args.send)
    res = execute_regent_succession(
        args.target_cid,
        workspace_root=args.workspace or Path.cwd(),
        brain_dir=args.brain_dir,
        state_dir=args.state_dir,
        dry_run=dry_run,
    )
    is_ok = bool(res.get("ok", res.get("success", True)))
    _emit(
        {"ok": is_ok, **res},
        as_json=as_json,
        text=f"Regent succession ({'DRY-RUN' if dry_run else 'SENT'}) for {args.target_cid}.",
    )
    return 0 if is_ok else 1


def _handle_follow(args: argparse.Namespace, as_json: bool) -> int:
    res = follow_target_lineage(
        args.target_cid,
        workspace_root=args.workspace or Path.cwd(),
        state_dir=args.state_dir,
        apply=bool(args.apply),
    )
    is_ok = bool(res.get("ok", res.get("success", True)))
    succ = res.get("effective_target_cid") if res.get("followed") else "none"
    _emit(
        {"ok": is_ok, **res},
        as_json=as_json,
        text=f"Regent lineage follow target={args.target_cid} successor={succ} apply={bool(args.apply)}.",
    )
    return 0 if is_ok else 1


def _handle_escalate(args: argparse.Namespace, as_json: bool) -> int:
    ws_root = args.workspace or Path.cwd()
    policy = load_policy(workspace_root=ws_root).regent
    snap = run_regent_probe(
        args.target_cid,
        workspace_root=ws_root,
        brain_dir=args.brain_dir,
        state_dir=args.state_dir,
        policy=policy,
        advance_cursor=False,
    )
    state = load_regent_state(args.target_cid, state_dir=args.state_dir)
    signals = snap.get("signals") if isinstance(snap.get("signals"), list) else []
    decision = should_escalate_to_strategist(signals, state, policy)
    prompt_spec = build_strategist_prompt(
        args.target_cid,
        snap,
        signals,
        workspace_root=ws_root,
        brain_dir=args.brain_dir,
        policy=policy,
    )
    payload: Dict[str, Any] = {
        "ok": True,
        "target_cid": args.target_cid,
        "decision": decision,
        "strategist": prompt_spec,
    }
    text = (
        f"Strategist escalation={decision.get('escalate')} model={decision.get('model')} "
        f"reason={decision.get('reason')}\n\n{prompt_spec.get('prompt', '')}"
    )
    _emit(payload, as_json=as_json, text=text)
    return 0


def cmd_regent(args: argparse.Namespace) -> int:
    """Dispatch `agyis regent <action>` subcommands."""
    as_json = bool(getattr(args, "json", False))
    gate_rc = _check_feature_flag(args, as_json)
    if gate_rc is not None:
        return gate_rc

    action = getattr(args, "regent_action", None)
    handlers = {
        "probe": _handle_probe,
        "attach": _handle_attach,
        "watch": _handle_watch,
        "steer": _handle_steer,
        "status": _handle_status,
        "arm": _handle_control,
        "disarm": _handle_control,
        "pause": _handle_control,
        "resume": _handle_control,
        "retire": _handle_control,
        "succeed": _handle_succeed,
        "follow": _handle_follow,
        "escalate": _handle_escalate,
    }
    handler = handlers.get(action)
    if handler is None:
        msg = "Specify a regent action: probe, attach, watch, steer, status, arm, disarm, pause, resume, retire, succeed, follow, escalate."
        _emit({"ok": False, "error": "missing_action", "message": msg}, as_json=as_json, text=msg)
        return 2
    return handler(args, as_json)


__all__ = ["cmd_regent"]
