# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Deterministic Fleet Board hydration, alert derivation, harvest deduplication, and ledger rendering.

Extracted from `harness/fleet/board_db.py` with strictly acyclic imports
(depends only on stdlib + `harness.fleet.board_mentions`, ZERO imports from `board_db`).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from harness.fleet.board_mentions import MAIN_CHANNEL, parse_post, resolve_wake_targets
from harness.fleet.model_aliases import compare_requested_vs_effective
from harness.fleet.monitor_watchdog import evaluate_monitor_cursor

MAX_LEDGER_BYTES = 16_000
MAX_LEDGER_INSPECT_BYTES = 4096
MAX_ALERTS = 50


def _safe_json_loads(raw: Any, fallback: Any) -> Any:
    if isinstance(raw, str) and raw.strip():
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return fallback
    return fallback


def _hydrate_channel(row: Any) -> Dict[str, Any]:
    data = dict(row)
    data["archived"] = bool(data.get("archived", 0))
    return data


def _hydrate_member(row: Any) -> Dict[str, Any]:
    data = dict(row)
    data["local"] = bool(data.get("local", 0))
    for key in ("steps", "tokens_used", "last_read_seq", "last_post_seq"):
        data[key] = int(data.get(key) or 0)
    channels = _safe_json_loads(data.get("channels_json"), [])
    data["channels"] = channels if isinstance(channels, list) else []
    meta = _safe_json_loads(data.get("metadata_json"), {})
    data["metadata"] = meta if isinstance(meta, dict) else {}
    raw_model = str(data.get("model") or "").strip()
    req_model = str(data.get("requested_model") or "").strip()
    eff_model = str(data.get("effective_model") or "").strip()
    data["requested_model"] = req_model
    data["effective_model"] = eff_model
    data["model"] = eff_model or req_model or raw_model
    cmp_res = compare_requested_vs_effective(req_model, eff_model)
    data["model_mismatch"] = bool(cmp_res["mismatch"])
    data["model_mismatch_reason"] = str(cmp_res["reason"])
    return data


def _hydrate_message(row: Any) -> Dict[str, Any]:
    data = dict(row)
    data["seq"] = int(data.get("seq") or 0)
    raw_kind = data.get("kind")
    parsed = _safe_json_loads(data.get("mentions_json"), None)
    if not isinstance(parsed, dict):
        parsed = parse_post(str(data.get("text") or ""), kind=str(raw_kind) if raw_kind is not None else None)
    for k in ("mentions", "channel_mentions", "tags", "screenshots", "seq_refs", "peer_targets"):
        data[k] = list(parsed.get(k) or [])
    for k in ("broadcast", "is_done", "is_stall", "direct_peer"):
        data[k] = bool(parsed.get(k, False))
    if "is_blocker" in parsed:
        data["is_blocker"] = bool(parsed["is_blocker"])
    else:
        fb = parse_post(str(data.get("text") or ""), kind=str(raw_kind) if raw_kind is not None else None)
        data["is_blocker"] = bool(fb["is_blocker"]) or str(raw_kind or "").strip().lower() == "blocker"
        if data["is_blocker"] and "blocker" not in data["tags"]:
            data["tags"].append("blocker")
    raw_delivered = data.get("delivered_at") or parsed.get("delivered_at") or ""
    data["delivered_at"] = str(raw_delivered).strip() or None
    raw_latency = data.get("relay_latency_ms") if data.get("relay_latency_ms") is not None else parsed.get("relay_latency_ms")
    if raw_latency is None or isinstance(raw_latency, bool):
        data["relay_latency_ms"] = None
    else:
        try:
            data["relay_latency_ms"] = float(raw_latency)
        except (TypeError, ValueError):
            data["relay_latency_ms"] = None
    return data


def _resolve_direct_peer_targets(
    sender: str,
    eff_kind: str,
    parsed: Dict[str, Any],
    wake_targets: Sequence[str],
    members: Sequence[Dict[str, Any]],
    channels: Sequence[Dict[str, Any]] = (),
) -> List[str]:
    """Identify non-coordinator peer recipients for direct peer-to-peer observability."""
    low_sender = sender.strip().lower()
    if not low_sender or low_sender == "coordinator" or eff_kind == "brief":
        return []
    if parsed.get("broadcast"):
        non_bc = {
            "agent": sender,
            "kind": eff_kind,
            "mentions": parsed.get("mentions") or (),
            "channel_mentions": parsed.get("channel_mentions") or (),
            "broadcast": False,
        }
        eff_wakes = resolve_wake_targets(non_bc, members, channels)
    else:
        eff_wakes = wake_targets
    peers: List[str] = []
    seen: Set[str] = set()
    for target in eff_wakes:
        clean = str(target).strip()
        if (low_t := clean.lower()) and low_t not in {"coordinator", low_sender} and low_t not in seen:
            seen.add(low_t)
            peers.append(clean)
    killed = {
        str(m.get("name") or "").strip().lower()
        for m in members
        if str(m.get("state") or "").strip().lower() == "killed"
    }
    for tok in parsed.get("mentions") or ():
        if not (low_m := str(tok).strip().lower()) or low_m in {"coordinator", low_sender} or low_m in seen:
            continue
        if any(k == low_m or k.startswith(f"{low_m}-") for k in killed) or any(
            p == low_m or p.startswith(f"{low_m}-") for p in seen
        ):
            continue
        seen.add(low_m)
        peers.append(low_m)
    return peers


def _read_regular_file_head(path_raw: Any, *, max_bytes: int = MAX_LEDGER_INSPECT_BYTES) -> str:
    """Safely read up to `max_bytes` (<=4 KiB) from a regular non-symlink file."""
    raw = str(path_raw or "").strip()
    if not raw or "\x00" in raw:
        return ""
    cap = max(1, min(int(max_bytes), MAX_LEDGER_INSPECT_BYTES))
    target = Path(raw)
    if ".." in target.parts or ".." in raw.replace("\\", "/").split("/"):
        return ""
    try:
        lst = os.lstat(target)
    except OSError:
        return ""
    if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode):
        return ""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(target, flags)
    except OSError:
        return ""
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            os.close(fd)
            return ""
    except OSError:
        try:
            os.close(fd)
        except OSError:
            pass
        return ""
    try:
        with os.fdopen(fd, "rb") as fh:
            return fh.read(cap).decode("utf-8", errors="replace")
    except OSError:
        return ""


def _parse_ledger_fail_row(line: str) -> Optional[str]:
    """Parse a single Gate 2 markdown table row in linear O(N) time (zero regex backtracking)."""
    stripped = line.strip()
    if not stripped.startswith("|"):
        return None
    cells = [c.strip() for c in stripped.strip("|").split("|")]
    if len(cells) < 4:
        return None
    gate = cells[0].strip("`").strip()
    status = cells[1].strip("`").strip().upper()
    if status != "FAIL" or not gate or gate.lower() == "gate" or set(gate) <= {":", "-", " "}:
        return None
    rc = cells[2].strip("`").strip()
    detail = " ".join(cells[3].strip("`").strip().split())
    has_detail = bool(detail) and detail.lower() not in {"failed", "fail", "-"}
    if rc and rc != "-":
        return f"{gate} exit {rc}: {detail}" if has_detail else f"{gate} exit {rc}"
    return f"{gate}: {detail}" if has_detail else f"{gate} failed"


def _parse_ledger_summary_line(head: str) -> str:
    """Extract `- **Gate 2 Summary**: ...` header line in linear O(N) time."""
    prefix = "- **gate 2 summary**:"
    for line in head.splitlines():
        stripped = line.strip()
        if stripped.lower().startswith(prefix):
            val = stripped[len(prefix) :].strip().strip("`").strip()
            if val:
                return " ".join(val.split())
    return ""


def extract_harvest_fail_reason(ledger_path: Any) -> str:
    """Extract failing Gate 2 gate name, exit code, and detail from a harvest ledger."""
    head = _read_regular_file_head(ledger_path, max_bytes=MAX_LEDGER_INSPECT_BYTES)
    if not head:
        return ""
    parts: List[str] = []
    for line in head.splitlines():
        entry = _parse_ledger_fail_row(line)
        if entry:
            parts.append(entry)
            if len(parts) >= 2:
                break
    reason = "; ".join(parts) or _parse_ledger_summary_line(head)
    return (reason[:159].rstrip() + "…") if len(reason) > 160 else reason


def deduplicate_harvests(harvests: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Keep only the latest harvest attempt per worker_name, ordered newest-first."""
    by_worker: Dict[str, Tuple[int, str, int, Dict[str, Any]]] = {}
    for idx, raw in enumerate(harvests):
        if not isinstance(raw, Mapping):
            continue
        worker_key = str(raw.get("worker_name") or "").strip().lower()
        key = worker_key or str(raw.get("branch_name") or "").strip().lower() or f"#{idx}"
        rank_id = int(raw.get("id") or 0)
        rank_ts = str(raw.get("updated_at") or raw.get("created_at") or "")
        cur = by_worker.get(key)
        if cur is None or (rank_id, rank_ts) > (cur[0], cur[1]):
            by_worker[key] = (rank_id, rank_ts, idx, dict(raw))
    ranked = sorted(by_worker.values(), key=lambda item: (-item[0], item[2]))
    return [item[3] for item in ranked]


def _member_matches_token(member_lower: str, token_lower: str) -> bool:
    if member_lower == token_lower:
        return True
    prefix = f"{token_lower}-"
    return member_lower.startswith(prefix) and member_lower[len(prefix) :].isdigit()


def _msg_has_tag(msg: Mapping[str, Any], tag_kind: str, flag_key: str) -> bool:
    kind = str(msg.get("kind") or "").strip().lower()
    if kind == "brief":
        return False
    if kind == tag_kind:
        return True
    if flag_key in msg:
        return bool(msg[flag_key])
    return bool(parse_post(str(msg.get("text") or ""), kind=kind or None)[flag_key])


def _resolve_stall_targets(
    msg: Mapping[str, Any],
    roster_names: Sequence[str],
    low_sender: str,
) -> List[str]:
    """Resolve mentioned target(s) on a [stall] message for auto-resolution checks."""
    raw_mentions = msg.get("mentions")
    if isinstance(raw_mentions, (list, tuple)) and raw_mentions:
        tokens = [str(t).strip().lower() for t in raw_mentions if str(t).strip()]
    else:
        tokens = list(parse_post(str(msg.get("text") or ""), kind=str(msg.get("kind") or "") or None)["mentions"])

    targets: List[str] = []
    seen: Set[str] = set()
    for tok in tokens:
        if not tok or tok in {"all", low_sender}:
            continue
        matched = [r for r in roster_names if r != low_sender and _member_matches_token(r, tok)]
        for name in matched or [tok]:
            if name not in seen:
                seen.add(name)
                targets.append(name)

    if not targets and bool(msg.get("broadcast", False)):
        for r in roster_names:
            if r != low_sender and r not in seen:
                seen.add(r)
                targets.append(r)
    if not targets and low_sender:
        targets.append(low_sender)
    return targets


def _index_alert_context(
    members: Sequence[Dict[str, Any]],
    messages: Sequence[Dict[str, Any]],
) -> Tuple[List[str], Dict[str, str], Dict[str, int], Dict[str, int]]:
    roster_names: List[str] = []
    member_state: Dict[str, str] = {}
    latest_post_seq: Dict[str, int] = {}
    latest_done_seq: Dict[str, int] = {}
    for m in members:
        low_name = str(m.get("name") or "").strip().lower()
        if not low_name:
            continue
        roster_names.append(low_name)
        member_state[low_name] = str(m.get("state") or "").strip().lower()
        latest_post_seq[low_name] = max(latest_post_seq.get(low_name, 0), int(m.get("last_post_seq") or 0))
    for msg in messages:
        seq = int(msg.get("seq") or 0)
        low_agent = str(msg.get("agent") or "").strip().lower()
        if low_agent and seq > 0:
            latest_post_seq[low_agent] = max(latest_post_seq.get(low_agent, 0), seq)
            if _msg_has_tag(msg, "done", "is_done"):
                latest_done_seq[low_agent] = max(latest_done_seq.get(low_agent, 0), seq)
    return roster_names, member_state, latest_post_seq, latest_done_seq


def _collect_blocker_alerts(
    messages: Sequence[Dict[str, Any]],
    latest_done_seq: Mapping[str, int],
) -> List[Dict[str, Any]]:
    alerts: List[Dict[str, Any]] = []
    for msg in messages:
        if not _msg_has_tag(msg, "blocker", "is_blocker"):
            continue
        seq = int(msg.get("seq") or 0)
        author = str(msg.get("agent") or "").strip()
        if author and latest_done_seq.get(author.lower(), 0) > seq:
            continue
        entry: Dict[str, Any] = {
            "kind": "blocker_post",
            "severity": "error",
            "seq": seq,
            "member": author,
            "title": f"Blocker ({author or 'worker'})",
            "message": str(msg.get("text") or "")[:160],
        }
        if seq > 0:
            entry["id"] = f"blocker_post:{seq}"
        alerts.append(entry)
    return alerts


def _collect_harvest_alerts(harvests: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    alerts: List[Dict[str, Any]] = []
    for h in deduplicate_harvests(harvests)[:20]:
        if str(h.get("gate2_verdict") or "").upper() != "FAIL" and str(h.get("status") or "").lower() != "failed":
            continue
        worker = str(h.get("worker_name") or "")
        branch = str(h.get("branch_name") or "")
        reason = extract_harvest_fail_reason(h.get("ledger_path"))
        if reason:
            msg_text = f"Gate 2 failed for {worker} ({reason})"
        elif branch:
            msg_text = f"Gate 2 harvest failed for {worker} ({branch})"
        else:
            msg_text = f"Gate 2 harvest failed for {worker}"
        h_alert: Dict[str, Any] = {
            "kind": "harvest_fail",
            "severity": "error",
            "member": worker,
            "branch_name": branch,
            "message": msg_text,
        }
        if reason:
            h_alert["reason"] = reason
        alerts.append(h_alert)
    return alerts


def _collect_member_state_alerts(members: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    alerts: List[Dict[str, Any]] = []
    for m in members:
        st = str(m.get("state") or "").strip().lower()
        if st in {"stalled", "failed"}:
            alerts.append({
                "kind": "stall" if st == "stalled" else "member_error",
                "severity": "warning" if st == "stalled" else "error",
                "member": m["name"],
                "node_alias": m.get("node_alias", ""),
                "message": m.get("activity") or f"Member {m['name']} is {st}",
            })
    return alerts


def _collect_stall_alerts(
    messages: Sequence[Dict[str, Any]],
    roster_names: Sequence[str],
    member_state: Mapping[str, str],
    latest_post_seq: Mapping[str, int],
) -> List[Dict[str, Any]]:
    alerts: List[Dict[str, Any]] = []
    for msg in messages:
        if _msg_has_tag(msg, "blocker", "is_blocker") or not _msg_has_tag(msg, "stall", "is_stall"):
            continue
        stall_seq = int(msg.get("seq") or 0)
        low_sender = str(msg.get("agent") or "").strip().lower()
        targets = _resolve_stall_targets(msg, roster_names, low_sender)
        if targets and all(
            latest_post_seq.get(t, 0) > stall_seq or member_state.get(t, "") in {"done", "killed"}
            for t in targets
        ):
            continue
        alerts.append({
            "kind": "stall_post",
            "severity": "warning",
            "seq": stall_seq,
            "member": str(msg.get("agent") or ""),
            "message": str(msg.get("text") or "")[:160],
        })
    return alerts


def _collect_monitor_cursor_alerts(
    members: Sequence[Dict[str, Any]],
    head_seq: int,
) -> List[Dict[str, Any]]:
    alerts: List[Dict[str, Any]] = []
    for m in members:
        verdict = evaluate_monitor_cursor(m, head_seq=head_seq)
        sev = str(verdict.get("severity") or "ok")
        if sev in {"warn", "halt"}:
            alerts.append({
                "kind": "monitor_stale_cursor",
                "severity": "error" if sev == "halt" else "warning",
                "member": m["name"],
                "node_alias": m.get("node_alias", ""),
                "message": str(verdict.get("summary") or f"Monitor {m['name']} cursor is stale"),
            })
    return alerts


def _build_alerts(
    members: Sequence[Dict[str, Any]],
    messages: Sequence[Dict[str, Any]],
    harvests: Sequence[Dict[str, Any]],
    *,
    fleet: Optional[Mapping[str, Any]] = None,
    head_seq: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Derive deterministic zero-LLM alerts with stall auto-resolution, blockers, and harvest dedup."""
    fleet_done = str((fleet or {}).get("status") or "").strip().lower() in {"done", "archived"}
    eff_head_seq = (
        max(0, int(head_seq))
        if head_seq is not None
        else max((int(msg.get("seq") or 0) for msg in messages), default=0)
    )
    roster_names, member_state, latest_post_seq, latest_done_seq = _index_alert_context(members, messages)
    alerts: List[Dict[str, Any]] = []
    if not fleet_done:
        alerts.extend(_collect_blocker_alerts(messages, latest_done_seq))
    alerts.extend(_collect_harvest_alerts(harvests))
    alerts.extend(_collect_member_state_alerts(members))
    if not fleet_done:
        alerts.extend(_collect_monitor_cursor_alerts(members, eff_head_seq))
        alerts.extend(_collect_stall_alerts(messages, roster_names, member_state, latest_post_seq))
    return alerts[:MAX_ALERTS]


def format_status_table(
    fleet: Mapping[str, Any],
    members: Sequence[Mapping[str, Any]],
    *,
    head_seq: int,
    etag: str,
) -> Dict[str, Any]:
    """Format compact member roster status table matching read_board(status=True)."""
    fleet_id = str(fleet.get("fleet_id") or "")
    counts: Dict[str, int] = {}
    compact: List[Dict[str, Any]] = []
    md = [
        f"Fleet `{fleet_id}` ({fleet.get('title') or 'untitled'}) | status=`{fleet.get('status')}` | head=`#{head_seq}`",
        "| Member | Node | Role | State | Steps | Tokens | Last Post | Activity |",
        "| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :--- |",
    ]
    for m in members:
        st = str(m.get("state") or "waiting")
        counts[st] = counts.get(st, 0) + 1
        entry = {
            k: m.get(k)
            for k in (
                "name", "node_alias", "host_label", "role", "transport", "workspace_mode",
                "branch_name", "model", "requested_model", "effective_model", "model_mismatch",
                "local", "steps", "tokens_used", "last_read_seq",
                "last_post_seq", "last_seen", "activity",
            )
        }
        entry["state"] = st
        verdict = evaluate_monitor_cursor(m, head_seq=head_seq)
        cursor_lag = int(verdict.get("cursor_lag") or 0)
        cursor_stale = bool(verdict.get("is_monitor") and verdict.get("severity") in {"warn", "halt"})
        entry["cursor_lag"] = cursor_lag
        entry["cursor_stale"] = cursor_stale
        compact.append(entry)
        act_base = str(entry["activity"] or "-").replace("|", "/").replace("\n", " ")
        tags: List[str] = []
        if cursor_stale:
            tags.append(f"[STALE #{int(entry.get('last_read_seq') or 0)}/#{head_seq}]")
        if entry.get("model_mismatch"):
            tags.append(f"[model: {entry.get('requested_model') or '?'}→{entry.get('effective_model') or '?'}]")
        act = (f"{act_base} {' '.join(tags)}" if tags else act_base)[:80]
        node = entry["host_label"] or entry["node_alias"] or "-"
        md.append(
            f"| `{entry['name']}` | `{node}` | `{entry['role']}` | `{st}` "
            f"| `{entry['steps']}` | `{entry['tokens_used']}` | `#{entry['last_post_seq']}` | {act} |"
        )
    return {
        "fleet_id": fleet_id,
        "title": fleet.get("title", ""),
        "status": fleet.get("status", "active"),
        "head_seq": head_seq,
        "etag": etag,
        "counts": counts,
        "members": compact,
        "markdown": "\n".join(md),
    }


def _render_fleet_ledger(
    fleet: Dict[str, Any],
    plan: Optional[Dict[str, Any]],
    members: Sequence[Dict[str, Any]],
    messages: Sequence[Dict[str, Any]],
    harvests: Sequence[Dict[str, Any]],
    alerts: Sequence[Dict[str, Any]],
    head_seq: int,
) -> str:
    """Render concise Mobile-ready .agents/artifacts/fleet/FLEET_LEDGER.md (<16 KiB)."""
    lines: List[str] = [
        f"# Fleet Operator Ledger — `{fleet['fleet_id']}`", "",
        f"- **Title**: {fleet.get('title') or '(untitled)'}",
        f"- **Status**: `{fleet.get('status', 'active')}` | **Head Seq**: `#{head_seq}` | **Updated**: `{fleet.get('updated_at', '')}`",
    ]
    if fleet.get("coordinator_cid"):
        lines.append(f"- **Coordinator CID**: `{fleet['coordinator_cid']}`")
    if isinstance(plan, dict) and isinstance(plan.get("goal"), dict):
        g_title = str(plan["goal"].get("title") or "").strip()
        g_line = str(plan["goal"].get("line") or "").strip()
        if g_title or g_line:
            lines.extend(["", "## Goal", *(p for p in ("", f"**{g_title}**" if g_title else "", g_line) if p or p == "")])

    lines.extend([
        "", "## Fleet Roster", "",
        "| Member | Node | Role | Transport | State | Steps | Tokens | Branch | Activity |",
        "| :--- | :--- | :--- | :--- | :--- | :---: | :---: | :--- | :--- |",
    ])
    for m in members:
        act = str(m.get("activity") or "-").replace("|", "/").replace("\n", " ")[:60]
        br = str(m.get("branch_name") or "-").replace("|", "/")[:40]
        node = str(m.get("host_label") or m.get("node_alias") or "-").replace("|", "/")
        lines.append(
            f"| `{m['name']}` | `{node}` | `{m.get('role', 'worker')}` | `{m.get('transport', '')}` "
            f"| `{m.get('state', '')}` | `{m.get('steps', 0)}` | `{m.get('tokens_used', 0)}` | `{br}` | {act} |"
        )
    if not members:
        lines.append("| _(none)_ | - | - | - | - | 0 | 0 | - | - |")

    deduped_harvests = deduplicate_harvests(harvests)
    if deduped_harvests:
        lines.extend(["", "## Gate 2 Harvests", "", "| Worker | Branch | Status | Gate 2 | Ledger |", "| :--- | :--- | :--- | :---: | :--- |"])
        for h in deduped_harvests[:20]:
            lp = str(h.get("ledger_path") or "-").replace("|", "/")
            lines.append(
                f"| `{h.get('worker_name', '')}` | `{h.get('branch_name', '')}` | `{h.get('status', '')}` "
                f"| `{h.get('gate2_verdict', '') or '-'}` | `{lp}` |"
            )
    if alerts:
        lines.extend(["", "## Active Alerts", ""])
        for a in alerts[:10]:
            lines.append(f"- **[{a.get('severity', 'warning').upper()}]** `{a.get('kind', '')}`: {a.get('message', '')}")
    if messages:
        lines.extend(["", "## Recent Board Activity", ""])
        for msg in messages[-10:]:
            snippet = str(msg.get("text") or "").replace("\n", " ").strip()[:140]
            lines.append(f"- `#{msg['seq']}` **{msg['agent']}** (`#{msg.get('channel', MAIN_CHANNEL)}`): {snippet}")

    lines.append("")
    content = "\n".join(lines)
    encoded = content.encode("utf-8")
    if len(encoded) > MAX_LEDGER_BYTES:
        suffix = "\n\n_(truncated to 16 KiB)_\n"
        budget = max(0, MAX_LEDGER_BYTES - len(suffix.encode("utf-8")))
        content = encoded[:budget].decode("utf-8", errors="ignore").rstrip() + suffix
    return content


__all__ = [
    "MAX_ALERTS",
    "MAX_LEDGER_BYTES",
    "MAX_LEDGER_INSPECT_BYTES",
    "_build_alerts",
    "_hydrate_channel",
    "_hydrate_member",
    "_hydrate_message",
    "_render_fleet_ledger",
    "_resolve_direct_peer_targets",
    "_safe_json_loads",
    "deduplicate_harvests",
    "extract_harvest_fail_reason",
    "format_status_table",
]
